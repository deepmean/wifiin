#!/usr/bin/env python3
"""A/B test the vendor's _BBTurnOnBlock() -- the one init write that decides
whether the CCK/OFDM PHY blocks are even powered.

Vendor source:
  ref/rtl8188eus/hal/rtl8188e/usb/usb_halinit.c:1038-1049
      /* Set CCK and OFDM Block "ON" */
      _BBTurnOnBlock(Adapter): phy_set_bb_reg(rFPGA0_RFMOD, bCCKEn, 1);
                               phy_set_bb_reg(rFPGA0_RFMOD, bOFDMEn, 1);
  called from rtl8188eu_hal_init() at usb_halinit.c:1543, i.e. AFTER the BB
  tables and the channel switch.

  ref/rtl8188eus/include/Hal8188EPhyReg.h:502-503
      bCCKEn  = 0x1000000   (rFPGA0_RFMOD = 0x800)
      bOFDMEn = 0x2000000

tables/bb_phy.bin writes 0x800 = 0x80040000, which has BOTH bits clear, and our
chain (poweron..rfpath) never turns them on -- so the CCK and OFDM engines stay
off and the PHY cannot detect a preamble or radiate.

Measurement is PHY-level (REG_RXERR_RPT 0x0664), independent of RCR/DMA.

usage: bbturnon_test.py [--seconds 2] [--channel 1]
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

REG_RFMOD = 0x800
B_CCK_EN = 0x1000000
B_OFDM_EN = 0x2000000
REG_RXERR_RPT = 0x0664

STAGES_PRE_FW = ["poweron", "psnap", "queues"]
STAGES_POST_FW = ["mac", "bb", "rf", "channel", "bookkeep", "rxset",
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


def measure(dev, seconds):
    out = {}
    for t, name in COUNTERS:
        wr(dev, REG_RXERR_RPT, 4, (t << 28) | (1 << 27))
        time.sleep(0.05)
        a = rd(dev, REG_RXERR_RPT, 4) & 0xFFFFF
        time.sleep(seconds)
        b = rd(dev, REG_RXERR_RPT, 4) & 0xFFFFF
        out[name] = b - a
    pk = 0
    t0 = time.time()
    while time.time() - t0 < seconds:
        data, _ = bulk_in(dev, 4096, 0x81, 200)
        if data:
            pk += 1
    out["bulk_in"] = pk
    return out


def show(tag, m):
    print("  %-18s %s" % (tag, "  ".join("%s %+d" % (k, v) for k, v in m.items())))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=2)
    ap.add_argument("--channel", type=int, default=1)
    a = ap.parse_args()

    print("[1] bring-up chain (doctor stages)")
    bringup(a.channel)

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2
    try:
        v = rd(dev, REG_RFMOD, 4)
        print("[2] rFPGA0_RFMOD(0x800) = 0x%08X  bCCKEn=%d bOFDMEn=%d bRFMOD=%d"
              % (v, (v >> 24) & 1, (v >> 25) & 1, v & 1))

        print("[3] baseline")
        show("baseline", measure(dev, a.seconds))

        print("[4] _BBTurnOnBlock: 0x800 |= bCCKEn|bOFDMEn")
        wr(dev, REG_RFMOD, 4, v | B_CCK_EN | B_OFDM_EN)
        v2 = rd(dev, REG_RFMOD, 4)
        print("    rFPGA0_RFMOD = 0x%08X  bCCKEn=%d bOFDMEn=%d"
              % (v2, (v2 >> 24) & 1, (v2 >> 25) & 1))
        show("bb block on", measure(dev, a.seconds))

        print("[5] control: restore the table value")
        wr(dev, REG_RFMOD, 4, v)
        show("bb block off", measure(dev, a.seconds))

        print("[6] turn it on again and keep it on")
        wr(dev, REG_RFMOD, 4, v | B_CCK_EN | B_OFDM_EN)
        show("bb block on #2", measure(dev, a.seconds))
    finally:
        close_dev(dev)
    print("[done]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
