#!/usr/bin/env python3
"""
8188E 原生 bring-up：MAC/BB/AGC/RF 表回放 + 信道 + TX 使能 + 发信标。
用内部网卡扫描自检（同一台机器就能验证是否真的辐射）。

用法: phy_init.py <tables_dir> [channel]
"""
import struct
import sys
import time
from pathlib import Path

from winusb_probe import open_device, control, bulk_out, DEVICE_PATH

REG_TXPAUSE = 0x0522
REG_CR = 0x0100
RF_CHNLBW = 0x18
BB_LSSI = 0x840


def rd32(dev, reg):
    raw, err = control(dev, 0xC0, reg, 4)
    if raw is None:
        raise OSError("rd32 0x%04X err=%s" % (reg, err))
    return int.from_bytes(raw, "little")


def wr32(dev, reg, val):
    _, err = control(dev, 0x40, reg, 4, val.to_bytes(4, "little"))
    if err:
        raise OSError("wr32 0x%04X err=%s" % (reg, err))


def wr16(dev, reg, val):
    _, err = control(dev, 0x40, reg, 2, val.to_bytes(2, "little"))
    if err:
        raise OSError("wr16 0x%04X err=%s" % (reg, err))


def rd8(dev, reg):
    raw, err = control(dev, 0xC0, reg, 1)
    return int.from_bytes(raw, "little") if raw else 0


def set_bb(dev, addr, val):
    wr32(dev, 0x800 + addr, val)


def set_rf(dev, reg, val):
    """8188E LSSI: 地址进 [27:20], 数据 20-bit"""
    wr32(dev, BB_LSSI, ((reg & 0xFF) << 20) | (val & 0xFFFFF))


def replay(dev, path, kind):
    recs = Path(path).read_bytes()
    n = len(recs) // 8
    for i in range(n):
        a, v = struct.unpack_from("<2I", recs, i * 8)
        if kind == "mac":
            wr32(dev, a, v)
        elif kind == "bb":
            set_bb(dev, a, v)
        elif kind == "rf":
            set_rf(dev, a, v)
    return n


def build_beacon(bssid, ssid, ch):
    b = bytearray()
    b += b"\x80\x00"                 # beacon
    b += b"\x00\x00"                 # duration
    b += b"\xff" * 6                 # DA broadcast
    b += bssid                       # SA
    b += bssid                       # BSSID
    b += b"\x00\x00"                 # seq
    b += b"\x00" * 8                 # timestamp
    b += struct.pack("<H", 100)      # beacon interval
    b += struct.pack("<H", 0x0431)   # cap
    b += bytes([0, len(ssid)]) + ssid.encode()
    b += bytes([1, 1, ch])           # DS
    rates = bytes([0x82, 0x84, 0x8B, 0x96])
    b += bytes([1, len(rates)]) + rates
    return bytes(b)


def tx_desc(length, qsel=0x10, rate=0x00):
    d = bytearray(32)
    struct.pack_into("<I", d, 0, (1 << 31) | (1 << 30) | (1 << 29) | (length & 0xFFFF))
    struct.pack_into("<I", d, 4, (qsel & 0x1F) << 16)
    struct.pack_into("<I", d, 20, (rate & 0xFF) << 24)
    return bytes(d)


def main():
    tdir = Path(sys.argv[1])
    ch = int(sys.argv[2]) if len(sys.argv) > 2 else 1

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    print("[phy] before: CR=0x%08X TXPAUSE=0x%04X" % (rd32(dev, REG_CR), rd32(dev, REG_TXPAUSE) & 0xFFFF))

    print("[phy] replay MAC   : %d" % replay(dev, tdir / "mac_reg.bin", "mac"))
    print("[phy] replay BB PHY: %d" % replay(dev, tdir / "bb_phy.bin", "bb"))
    print("[phy] replay BB AGC: %d" % replay(dev, tdir / "bb_agc.bin", "bb"))
    print("[phy] replay RF A  : %d" % replay(dev, tdir / "rf_radioa.bin", "rf"))

    # 信道
    set_rf(dev, RF_CHNLBW, ch)
    time.sleep(0.02)

    # TX 使能
    wr16(dev, REG_TXPAUSE, 0x0000)
    cr = rd32(dev, REG_CR)
    wr32(dev, REG_CR, cr | 0x00000001 | 0x00000002)   # NETYPE? 先开启
    print("[phy] after : CR=0x%08X TXPAUSE=0x%04X" % (rd32(dev, REG_CR), rd32(dev, REG_TXPAUSE) & 0xFFFF))

    bssid = bytes.fromhex("021122334455")
    frame = build_beacon(bssid, "WifiIn-Test", ch)
    payload = tx_desc(len(frame)) + frame
    print("[tx] beacon len=%d, 每 100ms 发一次，共 30 次" % len(frame))
    ok = 0
    for i in range(30):
        sent, err = bulk_out(dev, payload)
        if sent is None:
            print("[tx] bulk OUT 失败 err=%s" % err)
            return 3
        ok += 1
        time.sleep(0.1)
    print("[tx] done, %d 帧已提交" % ok)
    return 0


if __name__ == "__main__":
    sys.exit(main())
