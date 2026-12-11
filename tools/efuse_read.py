#!/usr/bin/env python3
"""RTL8188E EFUSE byte read (vendor protocol from core/rtw_efuse.c).

  1. write8(0x0031, addr & 0xFF)              -- address low
  2. write8(0x0032, (addr>>8 & 0x03) | keep)  -- address high
  3. write8(0x0033, 0x72)                     -- read command
  4. poll  read8(0x0033) & 0x80
  5. data = read8(0x0030)

usage: efuse_read.py [start] [count]
       efuse_read.py mac      (dump 0x00-0x0F and guess the MAC)
"""
import sys
import time

from winusb_probe import open_device, control, DEVICE_PATH

EFUSE_CTRL = 0x0030
EFUSE_TEST = 0x0034
EFUSE_ACCESS = 0x00CF


def rd8(dev, r):
    b, e = control(dev, 0xC0, r, 1)
    if b is None:
        raise OSError("rd8 0x%04X err=%s" % (r, e))
    return b[0]


def wr8(dev, r, v):
    control(dev, 0x40, r, 1, bytes([v & 0xFF]))


def rd32(dev, r):
    b, e = control(dev, 0xC0, r, 4)
    if b is None:
        raise OSError("rd32 0x%04X err=%s" % (r, e))
    return int.from_bytes(b, "little")


def wr32(dev, r, v):
    control(dev, 0x40, r, 4, v.to_bytes(4, "little"))


def power_on(dev):
    """Hal_EfusePowerSwitch(true): release EFUSE access protection"""
    wr8(dev, EFUSE_ACCESS, 0x00)
    wr8(dev, EFUSE_ACCESS, 0x69)
    wr8(dev, EFUSE_ACCESS, 0x96)


def efuse_read_byte(dev, addr):
    wr8(dev, EFUSE_CTRL + 1, addr & 0xFF)
    wr8(dev, EFUSE_CTRL + 2, ((addr >> 8) & 0x03) | (rd8(dev, EFUSE_CTRL + 2) & 0xFC))
    wr8(dev, EFUSE_CTRL + 3, 0x72)
    for _ in range(200):
        if rd8(dev, EFUSE_CTRL + 3) & 0x80:
            return rd8(dev, EFUSE_CTRL)
        time.sleep(0.0005)
    return None


def main():
    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    power_on(dev)
    print("EFUSE_TEST=0x%08X" % rd32(dev, EFUSE_TEST))

    if len(sys.argv) > 1 and sys.argv[1] == "mac":
        b = []
        for i in range(6):
            b.append(efuse_read_byte(dev, i))
        if None in b:
            print("[x] read failed")
            return 3
        print("EFUSE[0..5] = " + " ".join("%02X" % x for x in b))
        print("MAC = %02X:%02X:%02X:%02X:%02X:%02X" % tuple(b))
        return 0

    start = int(sys.argv[1], 0) if len(sys.argv) > 1 else 0
    count = int(sys.argv[2], 0) if len(sys.argv) > 2 else 32
    vals = []
    for a in range(start, start + count):
        vals.append(efuse_read_byte(dev, a))
    for row in range(0, len(vals), 16):
        chunk = vals[row:row + 16]
        print("%04X: %s" % (start + row,
                            " ".join("--" if v is None else "%02X" % v for v in chunk)))
    return 0


if __name__ == "__main__":
    sys.exit(main())