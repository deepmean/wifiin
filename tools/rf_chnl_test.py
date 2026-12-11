#!/usr/bin/env python3
"""A/B test the RF channel register (RF 0x18 = RF_CHNLBW) value.

Why: the vendor never writes RF 0x18 as a bare channel number.

  ref/rtl8188eus/hal/rtl8188e/usb/usb_halinit.c:1539
      RfRegChnlVal[0] = phy_query_rf_reg(RF_CHNLBW, bRFRegOffsetMask);
  ref/rtl8188eus/hal/rtl8188e/rtl8188e_phycfg.c:1758-1763  (_PHY_SwChnl8188E)
      RfRegChnlVal = (RfRegChnlVal & 0xfffffc00) | channel;
      phy_set_rf_reg(RF_CHNLBW, bRFRegOffsetMask, RfRegChnlVal);
  ref/rtl8188eus/hal/rtl8188e/rtl8188e_rf6052.c:143-146  (bandwidth 20 MHz)
      RfRegChnlVal = (RfRegChnlVal & 0xfffff3ff) | BIT(10) | BIT(11);

tables/rf_radioa.bin leaves RF 0x18 = 0xf407, so the vendor ends up at
0xfc01 for channel 1, while our chain writes 0x00001 (upper bits wiped ->
wrong LO / band select).  Measure which value actually receives.

usage: rf_chnl_test.py [--seconds 3] [--channel 1]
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

REG_BB_LSSI = 0x0840          # (rf_addr << 20) | data
RF_CHNLBW = 0x18
MASK20 = 0xFFFFF
REG_RXERR_RPT = 0x0664
BCAST = b"\xff" * 6
BSSID = bytes.fromhex("504f3b0b6d0e")

STAGES_PRE_FW = ["poweron", "psnap", "queues"]
STAGES_POST_FW = ["mac", "bb", "rf", "channel", "bbturnon", "bookkeep", "rxset",
                  "misc02", "papply", "cal", "rfpath"]

COUNTERS = ((0, "OFDM_PPDU"), (4, "CCK_PPDU"), (8, "HT_PPDU"),
            (1, "OFDM_FA"), (5, "CCK_FA"))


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


def rf_rd(dev, addr):
    """3-wire read needs the 0x824 read-edge dance -- see rf_rw.py."""
    return rf_rw.rf_read(dev, addr)


def rf_wr(dev, addr, val):
    rf_rw.rf_write(dev, addr, val & MASK20)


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


def lck_pulse(dev, val):
    """halrf_8188e LCK: RF 0x18 |= BIT(15), wait, then restore."""
    rf_wr(dev, RF_CHNLBW, val | 0x8000)
    time.sleep(0.02)
    rf_wr(dev, RF_CHNLBW, val)
    time.sleep(0.12)


def measure(dev, seconds):
    out = {}
    for t, name in COUNTERS:
        wr(dev, REG_RXERR_RPT, 4, (t << 28) | (1 << 27))
        time.sleep(0.03)
        a = rd(dev, REG_RXERR_RPT, 4) & 0xFFFFF
        time.sleep(seconds)
        b = rd(dev, REG_RXERR_RPT, 4) & 0xFFFFF
        out[name] = b - a
    bufs = real = 0
    t0 = time.time()
    while time.time() - t0 < seconds:
        data, _ = bulk_in(dev, 32768, 0x81, 200)
        if not data:
            continue
        bufs += 1
        if BCAST in data or BSSID in data:
            real += 1
    out["bulk_in"] = bufs
    out["real"] = real
    return out


def show(tag, m):
    print("  %-22s %s" % (tag, "  ".join("%s %+d" % (k, v) for k, v in m.items())))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=3)
    ap.add_argument("--channel", type=int, default=1)
    a = ap.parse_args()
    ch = a.channel

    print("[1] bring-up chain (doctor stages)")
    bringup(ch)

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    try:
        cur = rf_rd(dev, RF_CHNLBW)
        print("[2] RF 0x18 after our chain = 0x%05X" % cur)
        vendor = (((cur & 0xFFFFFC00) | (ch & 0xFFF)) & 0xFFFFF3FF) | 0xC00
        print("    vendor would end at      = 0x%05X" % vendor)

        cands = [("ours 0x%05X" % cur, cur)]
        cands.append(("vendor 0x%05X" % vendor, vendor))
        cands.append(("preserve 0x%05X" % (((cur & 0xFFFFFC00) | ch) & MASK20),
                      ((cur & 0xFFFFFC00) | ch) & MASK20))
        cands.append(("table-ch0x%05X" % ((0x407 & 0xFFFFFC00) | ch),
                      ((0x407 & 0xFFFFFC00) | ch) & MASK20))

        for tag, val in cands:
            rf_wr(dev, RF_CHNLBW, val)
            lck_pulse(dev, val)
            got = rf_rd(dev, RF_CHNLBW)
            m = measure(dev, a.seconds)
            show("%s -> 0x%05X" % (tag, got), m)
    finally:
        close_dev(dev)
    print("[done]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
