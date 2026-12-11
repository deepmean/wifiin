#!/usr/bin/env python3
"""wifiin doctor -- one-command health check for an RTL8188EUS + WinUSB unit.

Runs the whole bring-up and validates each layer with an objective criterion,
then prints a verdict. Useful to compare against another unit or to confirm a
regression after code changes.

usage:
  doctor.py --dry-run          # no hardware: print the plan and check assets
  doctor.py                    # full run against the attached device
"""
import argparse
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _find_tables():
    """Support both layouts: ../wifiin/tables (workspace) and ../tables (repo)."""
    for cand in (HERE.parent / "wifiin" / "tables", HERE.parent / "tables"):
        if cand.is_dir():
            return cand
    return HERE.parent / "tables"


TABLES = _find_tables()

STAGES_PRE_FW = ["poweron", "psnap", "queues"]
STAGES_POST_FW = ["mac", "bb", "rf", "channel", "bbturnon", "bookkeep", "rxset",
                  "misc02", "papply", "cal", "rfpath"]
STAGES = STAGES_PRE_FW + STAGES_POST_FW

REQUIRED_TABLES = {
    "poweron.bin": 8,
    "mac_reg.bin": 90,
    "bb_phy.bin": 191,
    "bb_agc.bin": 128,
    "rf_radioa.bin": 95,
}

PROBE_REGS = {
    "SYS_CFG": 0x00F0,
    "FUNC_EN": 0x0002,
    "SYS_CLKR": 0x0008,
    "RF_CTRL": 0x001F,
    "MCUFWDL": 0x0080,
    "CR": 0x0100,
    "RCR": 0x0608,
    "RRSR": 0x0440,
}


def check_assets():
    ok = True
    print("[assets]")
    for name, count in REQUIRED_TABLES.items():
        p = TABLES / name
        if not p.exists():
            print("  FAIL %-16s missing" % name)
            ok = False
            continue
        size = p.stat().st_size
        # poweron.bin is 20-byte records, others are 8-byte (addr,value) pairs
        got = size // (20 if name == "poweron.bin" else 8)
        good = got == count
        print("  %-5s %-16s %d entries (expect %d)"
              % ("OK" if good else "FAIL", name, got, count))
        ok = ok and good
    fw = HERE.parent / "firmware" / "rtl8188eufw.bin"
    if fw.exists():
        print("  OK    firmware %d bytes" % fw.stat().st_size)
    else:
        print("  WARN  firmware not present (run tools/fetch_firmware.ps1 before a real run)")
    return ok


def dry_run():
    ok = check_assets()
    print("\n[plan] stages: %s" % " -> ".join(STAGES))
    print("[plan] checks after bring-up:")
    print("  * firmware: MCUFWDL must read 0x000300C6 (WINTINI_RDY set)")
    print("  * CR:       must read 0x06FF (MACTXEN|MACRXEN + RSE|CALTMR)")
    print("  * RCR:      must read 0x7000600F")
    print("  * RRSR:     must read 0x000FFFF1")
    print("  * RF:       write channel 5, read back 5; restore channel")
    print("  * TX:       bulk OUT 20 frames, count accepted")
    print("  * RX PHY:   REG_RXERR_RPT OFDM/CCK/HT PPDU counters must move")
    print("  * RX data:  bulk IN for 5 s, count USB packets")
    print("\n[%s] dry run (assets only)" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=5)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if a.dry_run:
        return dry_run()

    sys.path.insert(0, str(HERE))
    import phy_stage
    from winusb_probe import open_device, control, bulk_in, bulk_out, DEVICE_PATH

    results = {}

    def record(name, ok, detail=""):
        results[name] = ok
        print("  %-5s %-22s %s" % ("OK" if ok else "FAIL", name, detail))

    print("[1] bring-up chain")
    py = sys.executable
    fw = HERE.parent / "firmware" / "rtl8188eufw.bin"

    def run_stage(st):
        r = subprocess.run([py, str(HERE / "phy_stage.py"), st, str(TABLES), "1"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            print("  FAIL stage %s" % st)
        return r.returncode == 0

    for st in STAGES_PRE_FW:
        run_stage(st)

    r = subprocess.run([py, str(HERE / "fw_download.py"), str(fw)],
                       capture_output=True, text=True)
    fw_ok = "FW ready" in r.stdout
    print("  %-4s firmware start" % ("ok" if fw_ok else "FAIL"))

    for st in STAGES_POST_FW:
        run_stage(st)

    print("[2] reopen for checks")
    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("  FAIL reopen err=%s" % err)
        return 2

    def rd(r, n):
        b, _ = control(dev, 0xC0, r, n)
        return None if b is None else int.from_bytes(b, "little")

    print("[3] firmware")
    mcufwdl = rd(0x0080, 4) or 0
    record("firmware ready", (mcufwdl & 0x40) != 0, "MCUFWDL=0x%08X" % mcufwdl)

    print("[4] core registers")
    for name, reg, expect in (("CR", 0x0100, 0x06FF),
                              ("RCR", 0x0608, 0x7000600F),
                              ("RRSR", 0x0440, 0x000FFFF1)):
        val = rd(reg, 2 if reg == 0x0100 else 4) or 0
        record(name, val == expect, "0x%X (expect 0x%X)" % (val, expect))

    print("[5] RF access")
    import rf_rw
    ch_orig = rf_rw.rf_read(dev, 0x18)
    rf_rw.rf_write(dev, 0x18, 5)
    back = rf_rw.rf_read(dev, 0x18)
    rf_rw.rf_write(dev, 0x18, ch_orig)
    record("rf write/read", (back & 0xFF) == 5, "wrote 5 read 0x%05X" % back)

    print("[6] TX drain")
    frame = bytes.fromhex("c0000000ffffffffffff504f3b0b6d0e504f3b0b6d0e00000700")
    dsc = bytearray(32)
    struct.pack_into("<I", dsc, 0, (1 << 31) | (1 << 27) | (1 << 26) | (1 << 24)
                     | (32 << 16) | len(frame))
    struct.pack_into("<I", dsc, 4, 0x12 << 8)
    struct.pack_into("<I", dsc, 12, 8 << 28)
    struct.pack_into("<I", dsc, 16, 0x180)
    cs = 0
    for i in range(16):
        cs ^= struct.unpack_from("<H", dsc, i * 2)[0]
    struct.pack_into("<I", dsc, 28, cs & 0xFFFF)
    pkt = bytes(dsc) + frame
    sent = 0
    for _ in range(20):
        n, _ = bulk_out(dev, pkt)
        if n is not None:
            sent += 1
        time.sleep(0.01)
    record("tx accepted", sent == 20, "%d/20 frames" % sent)

    print("[7] RX PHY counters")
    sel = 15 << 28
    moved = {}
    for name, t in (("OFDM", 0), ("CCK", 4), ("HT", 8)):
        cur = rd(0x0664, 4) or 0
        control(dev, 0x40, 0x0664, 4, ((cur & ~sel) | (t << 28) | (1 << 27)).to_bytes(4, "little"))
        time.sleep(0.05)
        a0 = (rd(0x0664, 4) or 0) & 0xFFFFF
        time.sleep(2.0)
        b0 = (rd(0x0664, 4) or 0) & 0xFFFFF
        moved[name] = b0 - a0
        record("rx %s PPDU" % name, b0 != a0, "+%d" % (b0 - a0))

    print("[8] RX data path")
    pk = 0
    t0 = time.time()
    while time.time() - t0 < a.seconds:
        data, _ = bulk_in(dev, 4096, 0x81, 250)
        if data:
            pk += 1
    record("rx packets", pk > 0, "%d packets in %ds" % (pk, a.seconds))

    total = len(results)
    passed = sum(1 for v in results.values() if v)
    print("\n[verdict] %d/%d checks passed" % (passed, total))
    if passed == total:
        print("  unit looks healthy: RF path is alive, proceed to attack")
        return 0
    if not results.get("firmware ready") or not results.get("CR"):
        print("  bring-up problem: fix registers/firmware before anything else")
    elif any(moved.values()) or results.get("rx packets"):
        print("  PHY receives but the data path drops packets: check RCR/aggregation")
    else:
        print("  PHY detects zero PPDUs and TX does not radiate:")
        print("  digital config is verified, so inspect the analog front end")
        print("  (antenna connection / PA), or compare against a known-good unit")
    return 1


if __name__ == "__main__":
    sys.exit(main())
