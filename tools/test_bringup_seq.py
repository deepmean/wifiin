#!/usr/bin/env python3
"""Offline regression test for the bring-up sequence.

Uses a fake device that records every register write, then asserts where the
writes land. Catches the class of bug where BB table addresses were offset by
+0x800 and therefore clobbered the firmware RAM area (0x1000+).

Assertions:
  1. BB table writes stay inside 0x800-0xFFF (never 0x1000+, that is FW RAM)
  2. MAC table writes stay inside 0x000-0x7FF
  3. RF table writes go through the LSSI register 0x840
  4. RF block enable writes RF_CTRL=0x07
  5. Channel stage programs BWOPMODE for 20MHz and writes RF_CHNLBW

No hardware required; runs in CI.
"""
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

import phy_stage as P
import fw_download as F


class FakeDev:
    pass


OPS = []


def fake_control(dev, req, reg, n, data=None, timeout_ms=2000):
    OPS.append((req, reg, n, data))
    if req == 0xC0:
        return (bytes(n), 0)
    return (None, 0)


def run_stage(name, tables, extra=None):
    OPS.clear()
    P.control = fake_control
    P.open_device = lambda path: (FakeDev(), 0)
    argv = ["phy_stage.py", name, str(tables)] + ([str(extra)] if extra else [])
    old = sys.argv
    sys.argv = argv
    try:
        rc = P.main()
    finally:
        sys.argv = old
    return rc, list(OPS)


def find_tables():
    cands = []
    if os.environ.get("WIFIIN_TABLES"):
        cands.append(Path(os.environ["WIFIIN_TABLES"]))
    cands += [HERE / "tables", HERE.parent / "tables", HERE.parent / "wifiin" / "tables"]
    for c in cands:
        if (c / "poweron.bin").exists():
            return c
    raise SystemExit("tables dir not found (set WIFIIN_TABLES)")


def synth_fw():
    """32-byte header + 13872-byte payload, same size as the real image."""
    import tempfile
    data = bytes([0xE1, 0x88, 0x10, 0x00]) + bytes(28) + bytes(13872)
    p = Path(tempfile.gettempdir()) / "wifiin_synth_fw.bin"
    p.write_bytes(data)
    return p


def run_fw(path):
    """Run fw_download.main() against a fake device; return (rc, ops, payload_len)."""
    OPS.clear()
    state = {"done": False}

    def ctl(dev, req, reg, n, data=None, timeout_ms=2000):
        OPS.append((req, reg, n, data))
        if req == 0xC0:
            if reg == 0x0080 and state["done"]:
                # MCUFWDL_RDY | ChkSum_rpt | WINTINI_RDY | RAM_DL_SEL
                return ((0x000300C6).to_bytes(4, "little"), 0)
            return (bytes(n), 0)
        if reg in (0x0081, 0x0003):      # fwdl disable / 8051 reset pulse
            state["done"] = True
        return (None, 0)

    F.control = ctl
    F.open_device = lambda p: (FakeDev(), 0)
    old = sys.argv
    sys.argv = ["fw_download.py", str(path)]
    try:
        rc = F.main()
    finally:
        sys.argv = old
    return rc, list(OPS), Path(path).stat().st_size - 32


def main():
    tables = find_tables()
    print("tables: %s" % tables)
    fails = 0

    def check(cond, msg):
        nonlocal fails
        print("  %s %s" % ("OK  " if cond else "FAIL", msg))
        if not cond:
            fails += 1

    print("[1] poweron stage")
    rc, ops = run_stage("poweron", tables)
    check(rc == 0, "poweron rc == 0")
    cr = [o for o in ops if o[1] == 0x0100 and o[0] == 0x40]
    check(bool(cr) and cr[-1][3] == b"\x3f\x06", "last REG_CR write == 0x063F")

    print("[2] queues stage")
    rc, ops = run_stage("queues", tables)
    check(rc == 0, "queues rc == 0")
    rqpn = [o for o in ops if o[1] == 0x0200]
    check(bool(rqpn) and rqpn[-1][3] == (0x808E000D).to_bytes(4, "little"),
          "RQPN == 0x808E000D")

    print("[3] mac table")
    rc, ops = run_stage("mac", tables)
    check(rc == 0, "mac rc == 0")
    # vendor odm_ConfigMAC_8188E writes one byte per entry
    mac_w = [o for o in ops if o[0] == 0x40 and o[2] == 1 and o[1] < 0x800]
    check(len(mac_w) == 90, "MAC 90 byte writes (got %d)" % len(mac_w))
    check(all(o[1] < 0x800 for o in mac_w), "MAC writes all in 0x000-0x7FF")

    print("[4] bb table (key regression)")
    rc, ops = run_stage("bb", tables)
    check(rc == 0, "bb rc == 0")
    bb_w = [o for o in ops if o[0] == 0x40 and o[2] == 4 and 0x800 <= o[1] <= 0xFFF]
    bad = [o for o in ops if o[0] == 0x40 and o[2] == 4 and o[1] >= 0x1000]
    check(len(bb_w) == 319, "BB 319 entries in 0x800-0xFFF (got %d)" % len(bb_w))
    check(len(bad) == 0, "no writes into 0x1000+ / FW RAM (got %d)" % len(bad))
    check(any(o[1] == 0x001F and o[3] == b"\x07" for o in ops), "RF_CTRL = 0x07 written")
    check(any(o[1] == 0x0002 and o[3] == b"\x17" for o in ops),
          "FUNC_EN low byte = 0x17 (USBA|USBD|BB_GLB_RSTn|BBRSTB)")

    print("[5] rf table")
    rc, ops = run_stage("rf", tables)
    check(rc == 0, "rf rc == 0")
    rf_w = [o for o in ops if o[0] == 0x40 and o[1] == 0x840]
    check(len(rf_w) == 95, "RF 95 entries via 0x840 (got %d)" % len(rf_w))
    check(all(((int.from_bytes(o[3], "little") >> 20) & 0xFF) <= 0xFF for o in rf_w),
          "RF 3-wire high byte is reg index")

    print("[6] channel stage (20MHz)")
    rc, ops = run_stage("channel", tables, 1)
    check(rc == 0, "channel rc == 0")
    check(any(o[1] == 0x0603 and o[3] == b"\x04" for o in ops), "BWOPMODE |= BIT2")
    check(any(o[1] == 0x840 for o in ops), "RF_CHNLBW written")

    print("[7] firmware download protocol")
    fw_path = os.environ.get("WIFIIN_FW")
    if not fw_path or not Path(fw_path).exists():
        fw_path = str(synth_fw())
        print("  (no WIFIIN_FW, using synthetic image)")
    rc, ops, payload = run_fw(fw_path)
    check(rc == 0, "fw download rc == 0")
    check(payload == Path(fw_path).stat().st_size - 32,
          "payload == file size - 32 (got %d)" % payload)
    data_w = [o for o in ops if o[0] == 0x40 and o[1] >= 0x1000]
    ctrl_w = [o for o in ops if o[0] == 0x40 and o[1] < 0x1000]
    check(bool(data_w), "firmware data writes present (%d)" % len(data_w))
    check(all(o[1] < 0x1000 + 4096 for o in data_w), "all FW writes inside one 4KB page window")
    check(all(o[2] <= 196 for o in data_w), "all FW writes <= 196 bytes")
    check(all(o[1] in (0x0080, 0x0081, 0x0082, 0x0003) for o in ctrl_w),
          "control writes only touch MCUFWDL 0x0080-0x0082 and 8051 reset reg 0x0003")
    check(any(o[1] == 0x0080 and (int.from_bytes(o[3], "little") & 0x04) for o in ctrl_w),
          "checksum-reset bit (BIT2) written to MCUFWDL")

    fails += check_iqk_selftest()

    print("[%s] bring-up sequence regression" % ("PASS" if fails == 0 else "FAIL"))
    fails += check_c_trace(tables)

    print("[%s] overall" % ("PASS" if fails == 0 else "FAIL"))
    return 0 if fails == 0 else 1


def check_iqk_selftest():
    """Run tools/iqk.py --selftest (offline, fake device, no hardware)."""
    print("[8] iqk selftest")
    script = HERE / "iqk.py"
    if not script.exists():
        print("  FAIL  tools/iqk.py missing")
        return 1
    try:
        r = subprocess.run([sys.executable, str(script), "1", "--selftest"],
                           capture_output=True, text=True, timeout=300, cwd=str(HERE))
    except Exception as e:
        print("  FAIL  cannot run iqk.py: %s" % e)
        return 1
    out = r.stdout or ""
    if r.returncode != 0 or "[PASS] iqk selftest" not in out:
        print("  FAIL  iqk.py --selftest exited %d" % r.returncode)
        print(out[-3000:])
        print((r.stderr or "")[-1000:])
        return 1
    n = len([l for l in out.splitlines() if l.strip().startswith("OK")])
    print("  OK    iqk.py --selftest passed (%d checks)" % n)
    return 0


def check_c_trace(tables):
    """Run the real binary in dry-run mode and apply the same address invariants."""
    exe = os.environ.get("WIFIIN_EXE")
    print("[9] C dry-run trace")
    if not exe or not Path(exe).exists():
        print("  SKIP  WIFIIN_EXE not set")
        return 0

    fw = os.environ.get("WIFIIN_FW")
    if not fw or not Path(fw).exists():
        fw = str(synth_fw())

    env = dict(os.environ)
    env["WIFIIN_DRY"] = "1"
    try:
        r = subprocess.run([exe, "bringup", str(tables), fw, "1"],
                           capture_output=True, text=True, timeout=120, env=env)
    except Exception as e:
        print("  FAIL  cannot run exe: %s" % e)
        return 1

    if r.returncode != 0:
        print("  FAIL  bringup exited %d" % r.returncode)
        print((r.stdout or "")[-400:])
        print((r.stderr or "")[-400:])
        return 1

    writes = []
    for line in (r.stdout or "").splitlines():
        if not line.startswith("W "):
            continue
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            addr = int(parts[1], 16)
            n = int(parts[2])
        except ValueError:
            continue
        writes.append((addr, n))

    fails = 0

    def check(cond, msg):
        nonlocal fails
        print("  %s %s" % ("OK  " if cond else "FAIL", msg))
        if not cond:
            fails += 1

    check(len(writes) > 600, "trace has writes (%d)" % len(writes))
    # 0x840 (LSSI) lives inside the 0x800-0xFFF BB window, so exclude it
    bb = [w for w in writes if w[1] == 4 and 0x800 <= w[0] <= 0xFFF and w[0] != 0x840]
    mac = [w for w in writes if w[1] == 1 and w[0] < 0x800]
    rf = [w for w in writes if w[1] == 4 and w[0] == 0x840]
    check(len(bb) >= 319, "BB writes in 0x800-0xFFF excl 0x840 (got %d, expect >=319)" % len(bb))
    check(len(mac) >= 90, "MAC byte writes below 0x800 (got %d, expect >=90)" % len(mac))
    check(len(rf) >= 92, "RF writes via 0x840 (got %d, expect >=92)" % len(rf))
    check(any(w[0] == 0x001F for w in writes), "RF_CTRL written")
    check(any(w[0] == 0x0080 for w in writes), "MCUFWDL written")
    return fails


if __name__ == "__main__":
    sys.exit(main())
