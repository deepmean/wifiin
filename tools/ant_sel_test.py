#!/usr/bin/env python3
"""A/B test the one RF-path write our bring-up chain is missing.

Vendor source (read-only, in ref/):
  ref/rtl8188eus/hal/rtl8188e/usb/usb_halinit.c:1085-1098   _InitAntenna_Selection
      if (AntDivCfg == 0) return;
      rtw_write32(REG_LEDCFG0, rtw_read32(REG_LEDCFG0) | BIT23);
      phy_set_bb_reg(rFPGA0_XAB_RFParameter, BIT13, 0x01);
  ref/rtl8188eus/hal/rtl8188e/rtl8188e_hal_init.c:3290-3310
      TRxAntDivType = EFUSE[EEPROM_RF_ANTENNA_OPT_88E]; if 0xFF -> CG_TRX_HW_ANTDIV
      if (TRxAntDivType == CG_TRX_HW_ANTDIV) AntDivCfg = 1;  /* 0xC1[3] ignored */

So on a card whose EFUSE is unburned (0xC1/0xC2 == 0xFF, which is what this unit
reports) the vendor driver *does* set REG_LEDCFG0 BIT23.  Our doctor chain
(poweron..rfpath) never writes it; phy_stage.py only does it in the `tail`
stage, which is not part of the chain.

Measurement is PHY-level (REG_RXERR_RPT 0x0664 PPDU counters), so it is
independent of RCR / RXFLTMAP / DMA aggregation.

usage: ant_sel_test.py [--seconds 2] [--channel 1]
ASCII only (PS 5.1 / ANSI safe).
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from winusb_probe import open_device, control, bulk_in, DEVICE_PATH

REG_LEDCFG0 = 0x004C
REG_RXERR_RPT = 0x0664
LEDCFG0_ANT_BIT = 1 << 23

STAGES_PRE_FW = ["poweron", "psnap", "queues"]
STAGES_POST_FW = ["mac", "bb", "rf", "channel", "bookkeep", "rxset",
                  "misc02", "papply", "cal", "rfpath"]

COUNTERS = ((0, "OFDM_PPDU"), (4, "CCK_PPDU"), (8, "HT_PPDU"))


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
    """Return {name: delta} of PHY PPDU counters plus bulk-IN packet count."""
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
    out["bulk_in_packets"] = pk
    return out


def show(tag, m):
    print("  %-22s OFDM %+d  CCK %+d  HT %+d  bulk_in %d"
          % (tag, m["OFDM_PPDU"], m["CCK_PPDU"], m["HT_PPDU"], m["bulk_in_packets"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=2)
    ap.add_argument("--channel", type=int, default=1)
    a = ap.parse_args()

    print("[1] bring-up chain (same stages as doctor.py)")
    bringup(a.channel)

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2
    try:
        base = rd(dev, REG_LEDCFG0, 4)
        print("[2] REG_LEDCFG0 = 0x%08X (BIT23=%d)" % (base, (base >> 23) & 1))

        print("[3] baseline (BIT23 as left by the chain)")
        show("baseline", measure(dev, a.seconds))

        print("[4] _InitAntenna_Selection: LEDCFG0 |= BIT23")
        wr(dev, REG_LEDCFG0, 4, base | LEDCFG0_ANT_BIT)
        now = rd(dev, REG_LEDCFG0, 4)
        print("    REG_LEDCFG0 = 0x%08X (BIT23=%d)" % (now, (now >> 23) & 1))
        show("BIT23=1", measure(dev, a.seconds))

        print("[5] control: back to the chain value")
        wr(dev, REG_LEDCFG0, 4, base)
        show("BIT23 restored", measure(dev, a.seconds))

        print("[6] BIT23=1 again + full `tail` stage (RDG/antenna/BCN)")
        wr(dev, REG_LEDCFG0, 4, base | LEDCFG0_ANT_BIT)
        close_dev(dev)
        dev = None
        subprocess.run([sys.executable, str(HERE / "phy_stage.py"), "tail",
                        str(tables_dir()), str(a.channel)],
                       capture_output=True, text=True)
        dev2, err = open_device(DEVICE_PATH)
        if dev2 is not None:
            show("BIT23=1 + tail", measure(dev2, a.seconds))
            close_dev(dev2)
        else:
            print("    reopen failed err=%s" % err)
    finally:
        if dev is not None:
            close_dev(dev)
    print("[done]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
