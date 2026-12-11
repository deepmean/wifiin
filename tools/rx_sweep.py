#!/usr/bin/env python3
"""Sweep 2.4 GHz channels and report what the PHY actually hears on each.

Purpose: tell "the receiver is deaf" apart from "the receiver is tuned to the
wrong frequency".  For every channel we set RF 0x18 the way the vendor does
(_PHY_SwChnl8188E + rtl8188e_PHY_RF6052SetBandwidth), read the counter block
REG_RXERR_RPT (0x0664) and look for any received buffer that carries a real
802.11 address (broadcast or a unicast BSSID pattern) instead of noise.

usage: rx_sweep.py [--seconds 2] [--channels 1,2,3,4,5,6,7,8,9,10,11,12,13]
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
import rf_rw

RF_CHNLBW = 0x18
REG_BB_LSSI = 0x0840
REG_RXERR_RPT = 0x0664
REG_RFMOD = 0x800
B_CCK_EN = 0x1000000
B_OFDM_EN = 0x2000000
BCAST = b"\xff" * 6

STAGES_PRE_FW = ["poweron", "psnap", "queues"]
STAGES_POST_FW = ["mac", "bb", "rf", "channel", "bbturnon", "bookkeep", "rxset",
                  "misc02", "papply", "cal", "rfpath"]

COUNTERS = ((0, "OFDM"), (4, "CCK"), (8, "HT"), (1, "OFDMfa"), (5, "CCKfa"))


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


def bringup(channel):
    py = sys.executable
    t = str(tables_dir())
    fw = str(HERE.parent / "firmware" / "rtl8188eufw.bin")
    for st in STAGES_PRE_FW:
        subprocess.run([py, str(HERE / "phy_stage.py"), st, t, str(channel)],
                       capture_output=True, text=True)
    r = subprocess.run([py, str(HERE / "fw_download.py"), fw],
                       capture_output=True, text=True)
    print("  firmware: %s" % ("ok" if "FW ready" in r.stdout else "FAIL"))
    for st in STAGES_POST_FW:
        subprocess.run([py, str(HERE / "phy_stage.py"), st, t, str(channel)],
                       capture_output=True, text=True)


def set_channel(dev, ch):
    """Vendor order: channel into RF_CHNLBW[9:0], then 20 MHz BW bits."""
    old = rf_rw.rf_read(dev, RF_CHNLBW)
    v1 = ((old & 0xFFFFFC00) | (ch & 0x3FF)) & 0xFFFFF
    rf_rw.rf_write(dev, RF_CHNLBW, v1)
    v2 = (v1 & 0xFFFFF3FF) | 0xC00
    rf_rw.rf_write(dev, RF_CHNLBW, v2)
    rf_rw.rf_write(dev, RF_CHNLBW, v2 | 0x8000)      # LCK pulse
    time.sleep(0.02)
    rf_rw.rf_write(dev, RF_CHNLBW, v2)
    time.sleep(0.12)
    return rf_rw.rf_read(dev, RF_CHNLBW)


def measure(dev, seconds):
    out = {}
    for t, name in COUNTERS:
        wr(dev, REG_RXERR_RPT, 4, (t << 28) | (1 << 27))
        time.sleep(0.03)
        a = rd(dev, REG_RXERR_RPT, 4) & 0xFFFFF
        time.sleep(seconds)
        b = rd(dev, REG_RXERR_RPT, 4) & 0xFFFFF
        out[name] = b - a
    bufs = frames = 0
    t0 = time.time()
    while time.time() - t0 < seconds:
        data, _ = bulk_in(dev, 32768, 0x81, 200)
        if not data:
            continue
        bufs += 1
        if BCAST in data:
            frames += 1
    out["buf"] = bufs
    out["bcast"] = frames
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=2)
    ap.add_argument("--channels", default="1,2,3,4,5,6,7,8,9,10,11,12,13")
    a = ap.parse_args()
    chans = [int(x) for x in a.channels.split(",") if x.strip()]

    print("[1] bring-up chain")
    bringup(chans[0])

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    try:
        v = rd(dev, REG_RFMOD, 4)
        if not (v & B_CCK_EN and v & B_OFDM_EN):
            wr(dev, REG_RFMOD, 4, v | B_CCK_EN | B_OFDM_EN)
            v = rd(dev, REG_RFMOD, 4)
        print("[2] rFPGA0_RFMOD=0x%08X bCCKEn=%d bOFDMEn=%d"
              % (v, (v >> 24) & 1, (v >> 25) & 1))
        print("[3] sweep %d s/channel" % a.seconds)
        print("  %-4s %-8s %6s %6s %6s %6s %6s %5s %5s"
              % ("ch", "rf0x18", "OFDM", "CCK", "HT", "OFDMfa", "CCKfa",
                 "buf", "bcast"))
        best = None
        for ch in chans:
            got = set_channel(dev, ch)
            m = measure(dev, a.seconds)
            print("  %-4d 0x%05X %6d %6d %6d %6d %6d %5d %5d"
                  % (ch, got, m["OFDM"], m["CCK"], m["HT"], m["OFDMfa"],
                     m["CCKfa"], m["buf"], m["bcast"]))
            score = m["bcast"] * 100 + m["OFDM"] * 10 + m["HT"] * 10
            if best is None or score > best[0]:
                best = (score, ch, m)
        print("[4] best: ch %d %s" % (best[1], best[2]))
    finally:
        close_dev(dev)
    return 0


if __name__ == "__main__":
    sys.exit(main())
