#!/usr/bin/env python3
"""RF (RF6052) register read/write over LSSI on RTL8188E.

Read timing must follow phy_RFSerialRead exactly:
  1. write 0x824 with the read-edge bit CLEARED (from the current value)
  2. ~10us delay
  3. write 0x824 with (offset << 23) | read-edge SET
  4. ~110us delay
  5. read back 0x8B8 (PI mode, bit8 of 0x820 set) or 0x8A0

A single write (skipping step 1) returns a constant bogus value for every
register -- that was the earlier "RF readback is dead" false conclusion.

usage: rf_rw.py read 0x18
       rf_rw.py write 0x18 5
       rf_rw.py dump
"""
import sys
import time

from winusb_probe import open_device, control, DEVICE_PATH

BB_HSSI_PARA2 = 0x824
BB_HSSI_PARA1 = 0x820
BB_LSSI_READBACK_PI = 0x8B8
BB_LSSI_READBACK = 0x8A0
BB_LSSI_WRITE = 0x840
LSSI_READ_ADDR = 0x7F800000
LSSI_READ_EDGE = 0x80000000
LSSI_DATA_MASK = 0xFFFFF


def rd32(dev, r):
    b, e = control(dev, 0xC0, r, 4)
    if b is None:
        raise OSError("rd 0x%04X err=%s" % (r, e))
    return int.from_bytes(b, "little")


def wr32(dev, r, v):
    control(dev, 0x40, r, 4, v.to_bytes(4, "little"))


def rf_read(dev, reg):
    base = rd32(dev, BB_HSSI_PARA2)
    wr32(dev, BB_HSSI_PARA2, base & ~LSSI_READ_EDGE)
    time.sleep(0.0002)
    wr32(dev, BB_HSSI_PARA2,
         (base & ~LSSI_READ_ADDR) | ((reg & 0xFF) << 23) | LSSI_READ_EDGE)
    time.sleep(0.0003)
    back = BB_LSSI_READBACK_PI if (rd32(dev, BB_HSSI_PARA1) & 0x100) else BB_LSSI_READBACK
    return rd32(dev, back) & LSSI_DATA_MASK


def rf_write(dev, reg, val):
    wr32(dev, BB_LSSI_WRITE, ((reg & 0xFF) << 20) | (val & LSSI_DATA_MASK))


def main():
    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2
    cmd = sys.argv[1] if len(sys.argv) > 1 else "dump"
    if cmd == "read":
        print("RF[0x%02X] = 0x%05X" % (int(sys.argv[2], 0), rf_read(dev, int(sys.argv[2], 0))))
    elif cmd == "write":
        reg = int(sys.argv[2], 0)
        rf_write(dev, reg, int(sys.argv[3], 0))
        print("wrote RF[0x%02X] -> readback 0x%05X" % (reg, rf_read(dev, reg)))
    else:
        for r in (0x00, 0x01, 0x02, 0x05, 0x18, 0x1F):
            print("RF[0x%02X] = 0x%05X" % (r, rf_read(dev, r)))
    return 0


if __name__ == "__main__":
    sys.exit(main())