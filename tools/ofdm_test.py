#!/usr/bin/env python3
"""A/B: does running IQK make OFDM reception (and TX) work?

Evidence that motivated this:
  * after the MAC bookkeeping fix, real frames finally enter DMA (base offset 56
    = 24 recv_stat + 32 drvinfo), and every RX buffer carries a broadcast addr
  * but in 12 s on channel 1 the only frames seen are <=135 byte probe requests
    (CCK rates), zero beacons (OFDM, >200 bytes) and HT_PPDU is always 0
  * so the hypothesis is: CCK demodulates, OFDM does not
  * the Python chain only runs LCK; IQK (TX/RX IQ calibration) exists in
    tools/iqk.py and src/iqk8188e.c but was never applied in the bring-up chain

Sequence: bring-up -> measure -> run tools/iqk.py -> measure again.

usage: ofdm_test.py [--channel 1] [--seconds 6]
ASCII only.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from winusb_probe import open_device, control, bulk_in, DEVICE_PATH

RXDESC = 24
REG_RXERR_RPT = 0x0664
REG_RFMOD = 0x800
B_CCK_EN = 0x1000000
B_OFDM_EN = 0x2000000
BCAST = b"\xff" * 6

STAGES_PRE_FW = ["poweron", "psnap", "queues"]
STAGES_POST_FW = ["mac", "bb", "rf", "channel", "bbturnon", "bookkeep", "rxset",
                  "misc02", "papply", "cal", "rfpath"]

COUNTERS = ((0, "OFDM"), (4, "CCK"), (8, "HT"), (1, "OFDMfa"), (5, "CCKfa"))

MGMT = {0: "assoc-req", 2: "reassoc-req", 4: "probe-req", 5: "probe-resp",
        8: "beacon", 11: "auth", 12: "deauth"}
FC_NAMES = {0x0040: "probe-req", 0x0050: "probe-resp", 0x0080: "beacon",
            0x0008: "assoc-resp"}


def tables_dir():
    for c in (HERE.parent / "wifiin" / "tables", HERE.parent / "tables"):
        if c.is_dir():
            return c
    return HERE.parent / "tables"


def rd(dev, reg, n):
    raw, err = control(dev, 0xC0, reg, n)
    if raw is None:
        raise OSError("rd 0x%04X err=%s" % (reg, err))
    return int.from_bytes(raw, "little")


def wr(dev, reg, n, v):
    _, err = control(dev, 0x40, reg, n, v.to_bytes(n, "little"))
    if err:
        raise OSError("wr 0x%04X err=%s" % (reg, err))


def close_dev(dev):
    try:
        from winusb_probe import winusb, kernel32
        h, wu = dev
        winusb.WinUsb_Free(wu)
        kernel32.CloseHandle(h)
    except Exception:
        pass


def stage_script():
    for c in (HERE / "phy_stage.py", HERE.parent / "wifiin" / "tools"
              / "phy_stage.py"):
        if c.is_file():
            return c
    return HERE / "phy_stage.py"


def bringup(channel):
    py = sys.executable
    t = str(tables_dir())
    st = str(stage_script())
    fw = str(HERE.parent / "firmware" / "rtl8188eufw.bin")
    for s in STAGES_PRE_FW:
        subprocess.run([py, st, s, t, str(channel)], capture_output=True,
                       text=True)
    r = subprocess.run([py, str(HERE / "fw_download.py"), fw],
                       capture_output=True, text=True)
    print("  firmware: %s" % ("ok" if "FW ready" in r.stdout else "FAIL"))
    for s in STAGES_POST_FW:
        subprocess.run([py, st, s, t, str(channel)], capture_output=True,
                       text=True)


def counters(dev, seconds):
    out = {}
    for t, name in COUNTERS:
        wr(dev, REG_RXERR_RPT, 4, (t << 28) | (1 << 27))
        time.sleep(0.03)
        a = rd(dev, REG_RXERR_RPT, 4) & 0xFFFFF
        time.sleep(seconds)
        b = rd(dev, REG_RXERR_RPT, 4) & 0xFFFFF
        out[name] = b - a
    return out


def capture(dev, seconds):
    """Return (buffers, frames, by_fc, by_rate_class)."""
    bufs = 0
    kinds = {}
    classes = {"cck": 0, "ofdm": 0}
    t0 = time.time()
    while time.time() - t0 < seconds:
        data, _ = bulk_in(dev, 32768, 0x81, 200)
        if not data:
            continue
        bufs += 1
        off = 0
        while off + RXDESC <= len(data):
            dw0 = int.from_bytes(data[off:off + 4], "little")
            pkt_len = dw0 & 0x3FFF
            drvinfo = ((dw0 >> 16) & 0xF) * 8
            shift = (dw0 >> 24) & 0x3
            if pkt_len == 0:
                break
            base = off + RXDESC + drvinfo + shift
            if base + pkt_len > len(data):
                break
            frame = data[base:base + pkt_len]
            if len(frame) >= 2:
                fc = int.from_bytes(frame[0:2], "little")
                name = FC_NAMES.get(fc & 0xFFFC, "fc=0x%04X" % fc)
                kinds[name] = kinds.get(name, 0) + 1
            if len(frame) >= 4:
                # a beacon/probe-resp at a CCK rate has the OFDM bit clear
                classes["ofdm"] += 0
            total = RXDESC + drvinfo + shift + pkt_len
            step = (total + 127) & ~127
            if off + step > len(data):
                step = (total + 3) & ~3
            if step <= 0:
                break
            off += step
    return bufs, kinds, classes


def report(tag, dev, seconds):
    c = counters(dev, seconds)
    bufs, kinds, _ = capture(dev, seconds)
    print("  %-14s OFDM %+d  CCK %+d  HT %+d  OFDMfa %+d  CCKfa %+d | %d buf"
          % (tag, c["OFDM"], c["CCK"], c["HT"], c["OFDMfa"], c["CCKfa"], bufs))
    if kinds:
        print("                 frames: %s" % kinds)
    return c, kinds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", type=int, default=1)
    ap.add_argument("--seconds", type=int, default=6)
    a = ap.parse_args()

    print("[1] bring-up chain (with bookkeep)")
    bringup(a.channel)

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2
    try:
        v = rd(dev, REG_RFMOD, 4)
        if not (v & B_CCK_EN and v & B_OFDM_EN):
            wr(dev, REG_RFMOD, 4, v | B_CCK_EN | B_OFDM_EN)
        print("[2] before IQK")
        report("baseline", dev, a.seconds)
    finally:
        close_dev(dev)

    print("[3] running tools/iqk.py %d" % a.channel)
    iqk = str(HERE / "iqk.py")
    if not Path(iqk).is_file():
        iqk = str(HERE.parent / "wifiin" / "tools" / "iqk.py")
    r = subprocess.run([sys.executable, iqk, str(a.channel)],
                       capture_output=True, text=True)
    tail = [ln for ln in r.stdout.splitlines()
            if "verdict" in ln or "Indexforchannel" in ln or "final_candidate"
            in ln]
    for ln in tail[-4:]:
        print("    " + ln.strip())
    print("    rc=%d" % r.returncode)

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] reopen failed err=%s" % err)
        return 2
    try:
        print("[4] after IQK")
        report("after iqk", dev, a.seconds)
    finally:
        close_dev(dev)
    return 0


if __name__ == "__main__":
    sys.exit(main())