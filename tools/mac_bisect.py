#!/usr/bin/env python3
"""逐条写 MAC 表并在每条之后做健康检查，定位把芯片写挂的寄存器。

用法: mac_bisect.py <tables_dir>
流程: poweron -> REG_CR -> 逐条写 mac_reg.bin -> 每条后读 SYS_CFG
"""
import struct
import sys
import time
from pathlib import Path

from winusb_probe import open_device, control, DEVICE_PATH

REG_SYS_CFG = 0x00F0
REG_CR = 0x0100


def rd32(dev, reg, timeout_ms=1500):
    raw, err = control(dev, 0xC0, reg, 4, timeout_ms=timeout_ms)
    if raw is None:
        return None, err
    return int.from_bytes(raw, "little"), 0


def wr32(dev, reg, val, timeout_ms=1500):
    _, err = control(dev, 0x40, reg, 4, val.to_bytes(4, "little"), timeout_ms=timeout_ms)
    return err


def wr16(dev, reg, val):
    _, err = control(dev, 0x40, reg, 2, val.to_bytes(2, "little"))
    return err


def main():
    tdir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tables")
    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    v, e = rd32(dev, REG_SYS_CFG)
    print("[i] baseline SYS_CFG=%s err=%s" % (("0x%08X" % v) if v is not None else None, e))

    # poweron (20B 记录)
    p = (tdir / "poweron.bin").read_bytes()
    for i in range(len(p) // 20):
        base, off, msk, val, cmd = struct.unpack_from("<5I", p, i * 20)
        if cmd != 0x01:
            continue
        reg = base + off
        cur, e = rd32(dev, reg)
        if cur is None:
            print("[x] poweron read 0x%04X err=%s" % (reg, e)); return 3
        wr32(dev, reg, (cur & ~msk) | (val & msk))

    wr16(dev, REG_CR, 0x0000)
    time.sleep(0.01)
    cr, _ = rd32(dev, REG_CR)
    wr16(dev, REG_CR, ((cr or 0) & 0xFFFF) | 0x033F)
    time.sleep(0.01)
    print("[i] REG_CR set")
    print("[i] SYS_CFG=%s" % ("0x%08X" % rd32(dev, REG_SYS_CFG)[0]))

    mac = (tdir / "mac_reg.bin").read_bytes()
    n = len(mac) // 8
    for i in range(n):
        a, val = struct.unpack_from("<2I", mac, i * 8)
        we = wr32(dev, a, val)
        if we:
            print("[!] #%d  写 0x%03X <= 0x%08X 失败 err=%s  <== 可疑点" % (i + 1, a, val, we))
            return 4
        h, he = rd32(dev, REG_SYS_CFG)
        if h is None:
            print("[!] #%d  写 0x%03X <= 0x%08X 之后芯片失去响应 err=%s  <== 元凶" % (i + 1, a, val, he))
            return 5
        if i % 10 == 0:
            print("  [%2d/%d] 0x%03X ok  SYS_CFG=0x%08X" % (i + 1, n, a, h), flush=True)

    print("[+] 全部 %d 条写入完成，芯片仍然健康" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main())