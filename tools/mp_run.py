#!/usr/bin/env python3
"""
MP 模式（不下载固件）单进程 bring-up + 单帧 TX + TX 报告读取。
每个阶段后做健康检查，卡在哪一步一目了然。

用法: mp_run.py [qsel]
"""
import struct
import sys
import time
from pathlib import Path

from winusb_probe import open_device, control, bulk_out, bulk_in, DEVICE_PATH

TDIR = Path(r"C:\llmProj\WifiIn\wifiin\tables")

REG_SYS_CFG = 0x00F0
REG_MCUFWDL = 0x0080
REG_SYS_FUNC_EN = 0x0002
REG_CR = 0x0100
REG_TXPAUSE = 0x0522
BB_LSSI = 0x840
RF_CHNLBW = 0x18


def rd(dev, reg, n, to=1200):
    b, e = control(dev, 0xC0, reg, n, timeout_ms=to)
    if b is None:
        raise OSError("rd 0x%04X/%d err=%s" % (reg, n, e))
    return int.from_bytes(b, "little")


def wr(dev, reg, n, v, to=1200):
    b, e = control(dev, 0x40, reg, n, v.to_bytes(n, "little"), timeout_ms=to)
    if e:
        raise OSError("wr 0x%04X/%d err=%s" % (reg, n, e))


def health(dev, tag):
    v = rd(dev, REG_SYS_CFG, 4)
    m = rd(dev, REG_MCUFWDL, 4)
    print("  [ok] %-10s SYS_CFG=0x%08X MCUFWDL=0x%08X CR=0x%04X"
          % (tag, v, m, rd(dev, REG_CR, 2)), flush=True)


def replay(dev, name, kind):
    data = (TDIR / name).read_bytes()
    if kind == "pwr":
        for i in range(len(data) // 20):
            base, off, msk, val, cmd = struct.unpack_from("<5I", data, i * 20)
            if cmd != 0x01:
                continue
            r = base + off
            wr(dev, r, 4, (rd(dev, r, 4) & ~msk) | (val & msk))
        return 0
    n = len(data) // 8
    fails = 0
    for i in range(n):
        a, v = struct.unpack_from("<2I", data, i * 8)
        try:
            if kind == "mac":
                wr(dev, a, 4, v)
            elif kind == "bb":
                wr(dev, 0x800 + a, 4, v)
            elif kind == "rf":
                wr(dev, BB_LSSI, 4, ((a & 0xFF) << 20) | (v & 0xFFFFF))
        except OSError:
            fails += 1
    return fails


def build_beacon(ch=1):
    bssid = bytes.fromhex("021122334455")
    f = bytearray(b"\x80\x00\x00\x00" + b"\xff" * 6 + bssid + bssid + b"\x00\x00")
    f += b"\x00" * 8 + struct.pack("<HH", 100, 0x0431)
    s = b"WifiIn-Test"
    f += bytes([0, len(s)]) + s + bytes([1, 1, ch])
    r = bytes([0x82, 0x84, 0x8B, 0x96])
    f += bytes([1, len(r)]) + r
    return bytes(f)


def build_desc(length, qsel):
    d = bytearray(32)
    # rtl8188eu_xmit.c: OWN|FSG|LSG | ((TXDESC_SIZE+OFFSET_SZ)<<OFFSET_SHT) | len
    struct.pack_into("<I", d, 0,
                     (1 << 31) | (1 << 30) | (1 << 29) | (32 << 16) | (length & 0xFFFF))
    struct.pack_into("<I", d, 4, (qsel & 0x1F) << 8)     # QSEL_SHT = 8
    return bytes(d)


def main():
    qsel = int(sys.argv[1], 0) if len(sys.argv) > 1 else 5
    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open fail err=%s" % err)
        return 2

    try:
        health(dev, "baseline")
        replay(dev, "poweron.bin", "pwr")
        wr(dev, REG_CR, 2, 0x0000)
        wr(dev, REG_CR, 2, 0x033F)
        health(dev, "poweron")

        wr(dev, 0x0214, 2, 0x0000); wr(dev, 0x0214, 2, 0x000D)
        wr(dev, 0x0200, 4, 0x808E000D)
        for r in (0x0424, 0x0425, 0x045D, 0x0114):
            wr(dev, r, 1, 0xAA)
        wr(dev, 0x0209, 1, 0xAA)
        wr(dev, 0x0116, 2, 0x23FF)
        wr(dev, 0x0104, 1, 0x00)
        wr(dev, 0x010C, 2, (rd(dev, 0x010C, 2) & 7) | 0xFFF0)
        health(dev, "queues")

        f1 = replay(dev, "mac_reg.bin", "mac")
        print("  mac 表: %d 条失败" % f1, flush=True)
        health(dev, "mac")

        fe = rd(dev, REG_SYS_FUNC_EN, 2)
        wr(dev, REG_SYS_FUNC_EN, 2, fe | 0x0003)
        health(dev, "func_en")

        f2 = replay(dev, "bb_phy.bin", "bb")
        f3 = replay(dev, "bb_agc.bin", "bb")
        print("  bb 表: phy %d / agc %d 失败" % (f2, f3), flush=True)
        health(dev, "bb")

        f4 = replay(dev, "rf_radioa.bin", "rf")
        print("  rf 表: %d 条失败" % f4, flush=True)
        wr(dev, BB_LSSI, 4, ((RF_CHNLBW & 0xFF) << 20) | 1)
        health(dev, "rf+ch1")

        wr(dev, REG_TXPAUSE, 2, 0x0000)
        health(dev, "txpause0")

        f = build_beacon(1)
        pkt = build_desc(len(f), qsel) + f
        print("[tx] 发送 1 帧, qsel=0x%02X, len=%d" % (qsel, len(f)), flush=True)
        n, e = bulk_out(dev, pkt)
        print("     bulk_out -> %s err=%s" % (n, e), flush=True)

        print("[tx] 读取 C2H / TX 报告 (EP 0x83)", flush=True)
        got = 0
        for i in range(6):
            data, ce = bulk_in(dev, 512, 0x83, 500)
            if data is None:
                print("     #%d 无数据 err=%s" % (i + 1, ce), flush=True)
                continue
            got += 1
            print("     #%d %d 字节: %s" % (i + 1, len(data), data[:32].hex()), flush=True)
        print("[tx] 收到 %d 个 C2H 包" % got, flush=True)
        health(dev, "after_tx")
    except OSError as ex:
        print("[x] 中断: %s" % ex, flush=True)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())