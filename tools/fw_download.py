#!/usr/bin/env python3
"""在 Windows 上通过 WinUSB 给 RTL8188EUS 下载固件（镜像 wifiin/src/fwdl.c）"""
import sys
import time

from winusb_probe import open_device, control, DEVICE_PATH

REG_MCUFWDL = 0x0080
FW_START = 0x1000
CHKSUM_BIT = 1 << 2          # FWDL_ChkSum_rpt = BIT(2)，不是 BIT(6)
RAM_DL_SEL = 1 << 7          # BIT(7)
MCUFWDL_RDY = 1 << 1         # BIT(1)
WINTINI_RDY = 1 << 6         # BIT(6) —— 真正的"固件已初始化"标志
FW_HEADER = 32               # 镜像前 32 字节是厂商头，必须跳过
BLOCK = 196


def rd(dev, reg, n):
    raw, err = control(dev, 0xC0, reg, n)
    if raw is None:
        raise OSError("read 0x%04X/%d failed err=%s" % (reg, n, err))
    return int.from_bytes(raw, "little")


def wr(dev, reg, n, value):
    data = value.to_bytes(n, "little")
    _, err = control(dev, 0x40, reg, n, data)
    if err:
        raise OSError("write 0x%04X/%d failed err=%s" % (reg, n, err))


def set_page(dev, page):
    """页号写进 REG_MCUFWDL+2 的 bit[2:0]，保留高 5 位"""
    v = rd(dev, REG_MCUFWDL + 2, 1)
    wr(dev, REG_MCUFWDL + 2, 1, (v & 0xF8) | (page & 0x07))


def block_write(dev, data):
    """页内块写：地址始终从 FW_START 起算"""
    off = 0
    n = len(data)
    while off < n:
        cnt = min(BLOCK, n - off)
        wr(dev, FW_START + off, cnt, int.from_bytes(data[off:off + cnt], "little"))
        off += cnt


def main():
    if len(sys.argv) < 2:
        print("usage: fw_download.py <rtl8188eufw.bin>")
        return 1
    raw = open(sys.argv[1], "rb").read()
    print("[fw] image %d bytes, header=%s" % (len(raw), raw[:8].hex()))
    img = raw[FW_HEADER:]
    print("[fw] payload %d bytes (stripped %d-byte header)" % (len(img), FW_HEADER))

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    print("[fw] before: MCUFWDL=0x%08X" % rd(dev, REG_MCUFWDL, 4))

    mcu = rd(dev, REG_MCUFWDL, 1)
    if mcu & RAM_DL_SEL:
        wr(dev, REG_MCUFWDL, 1, 0x00)
    wr(dev, REG_MCUFWDL, 1, rd(dev, REG_MCUFWDL, 1) | CHKSUM_BIT)

    wr(dev, REG_MCUFWDL, 1, rd(dev, REG_MCUFWDL, 1) | 0x01)
    wr(dev, REG_MCUFWDL + 2, 1, rd(dev, REG_MCUFWDL + 2, 1) & 0xF7)

    pages, rem = divmod(len(img), 4096)
    for p in range(pages):
        set_page(dev, p)
        block_write(dev, img[p * 4096:(p + 1) * 4096])
        print("[fw] page %d written" % p)
    if rem:
        set_page(dev, pages)
        block_write(dev, img[pages * 4096:])
        print("[fw] tail page %d written (%d bytes)" % (pages, rem))

    wr(dev, REG_MCUFWDL, 1, rd(dev, REG_MCUFWDL, 1) & 0xFE)
    wr(dev, REG_MCUFWDL + 1, 1, 0x00)

    # ---- _FWFreeToGo 等价实现 ----
    ok = False
    for i in range(200):
        v = rd(dev, REG_MCUFWDL, 4)
        if v & CHKSUM_BIT:
            ok = True
            print("[fw] checksum OK after %d ms, MCUFWDL=0x%08X" % (i * 5, v))
            break
        time.sleep(0.005)
    if not ok:
        print("[fw] checksum timeout, MCUFWDL=0x%08X" % rd(dev, REG_MCUFWDL, 4))
        return 3

    v = rd(dev, REG_MCUFWDL, 4) | MCUFWDL_RDY
    v &= ~WINTINI_RDY
    wr(dev, REG_MCUFWDL, 4, v)

    import os
    if os.environ.get("WIFIIN_NO_MCU_START"):
        print("[fw] MCU start skipped (WIFIIN_NO_MCU_START)")
        return 0

    # _8051Reset88E: REG_SYS_FUNC_EN+1 的 BIT2 拉低再拉高
    t = rd(dev, 0x0003, 1)
    wr(dev, 0x0003, 1, t & ~0x04)
    wr(dev, 0x0003, 1, t | 0x04)

    for i in range(400):
        v = rd(dev, REG_MCUFWDL, 4)
        if v & WINTINI_RDY:
            print("[fw] FW ready (WINTINI_RDY) after %d ms, MCUFWDL=0x%08X" % (i * 5, v))
            return 0
        time.sleep(0.005)
    print("[fw] WINTINI_RDY timeout, MCUFWDL=0x%08X" % rd(dev, REG_MCUFWDL, 4))
    return 4


if __name__ == "__main__":
    sys.exit(main())
