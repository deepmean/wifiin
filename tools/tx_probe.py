#!/usr/bin/env python3
"""一次完整初始化 + 用指定 QSEL 发 N 帧，返回成功帧数。"""
import struct
import sys
import time
from pathlib import Path

from winusb_probe import open_device, control, bulk_out, DEVICE_PATH

REG_SYS_CFG = 0x00F0
REG_MCUFWDL = 0x0080
REG_SYS_FUNC_EN = 0x0002
REG_CR = 0x0100
REG_TXPAUSE = 0x0522
BB_LSSI = 0x840
RF_CHNLBW = 0x18
FW_START = 0x1000


def rd(dev, reg, n):
    b, e = control(dev, 0xC0, reg, n)
    if b is None:
        raise OSError("rd 0x%04X err=%s" % (reg, e))
    return int.from_bytes(b, "little")


def wr(dev, reg, n, v):
    b, e = control(dev, 0x40, reg, n, v.to_bytes(n, "little"))
    if e:
        raise OSError("wr 0x%04X err=%s" % (reg, e))


def replay(dev, path, kind):
    data = Path(path).read_bytes()
    if kind == "pwr":
        for i in range(len(data) // 20):
            base, off, msk, val, cmd = struct.unpack_from("<5I", data, i * 20)
            if cmd != 0x01:
                continue
            r = base + off
            cur = rd(dev, r, 4)
            wr(dev, r, 4, (cur & ~msk) | (val & msk))
        return
    for i in range(len(data) // 8):
        a, v = struct.unpack_from("<2I", data, i * 8)
        try:
            if kind == "mac":
                wr(dev, a, 4, v)
            elif kind == "bb":
                wr(dev, 0x800 + a, 4, v)
            elif kind == "rf":
                wr(dev, BB_LSSI, 4, ((a & 0xFF) << 20) | (v & 0xFFFFF))
        except OSError:
            pass


def fwdl(dev, path):
    img = Path(path).read_bytes()
    wr(dev, REG_MCUFWDL, 1, rd(dev, REG_MCUFWDL, 1) | 0x40)
    wr(dev, REG_MCUFWDL, 1, rd(dev, REG_MCUFWDL, 1) | 0x01)
    wr(dev, REG_MCUFWDL + 2, 1, rd(dev, REG_MCUFWDL + 2, 1) & 0xF7)
    pages, rem = divmod(len(img), 4096)
    for p in range(pages + (1 if rem else 0)):
        chunk = img[p * 4096:(p + 1) * 4096]
        v = rd(dev, REG_MCUFWDL + 2, 1)
        wr(dev, REG_MCUFWDL + 2, 1, (v & 0xF8) | (p & 7))
        off = 0
        while off < len(chunk):
            n = min(196, len(chunk) - off)
            wr(dev, FW_START + off, n, int.from_bytes(chunk[off:off + n], "little"))
            off += n
    wr(dev, REG_MCUFWDL, 1, rd(dev, REG_MCUFWDL, 1) & 0xFE)
    wr(dev, REG_MCUFWDL + 1, 1, 0x00)


def init(dev, tdir, fw):
    replay(dev, tdir / "poweron.bin", "pwr")
    wr(dev, REG_CR, 2, 0x0000)
    wr(dev, REG_CR, 2, rd(dev, REG_CR, 2) | 0x033F)
    wr(dev, 0x0214, 2, 0x0000); wr(dev, 0x0214, 2, 0x000D)
    wr(dev, 0x0200, 4, 0x808E000D)
    for r in (0x0424, 0x0425, 0x045D, 0x0114):
        wr(dev, r, 1, 0xAA)
    wr(dev, 0x0209, 1, 0xAA)
    wr(dev, 0x0116, 2, 0x23FF)
    wr(dev, 0x0104, 1, 0x00)
    wr(dev, 0x010C, 2, (rd(dev, 0x010C, 2) & 7) | 0xFFF0)
    cr = rd(dev, REG_CR, 4)
    wr(dev, REG_CR, 4, (cr & ~0x00030000) | 0x00010000)
    wr(dev, REG_TXPAUSE, 2, 0)
    fwdl(dev, fw)
    replay(dev, tdir / "mac_reg.bin", "mac")
    fe = rd(dev, REG_SYS_FUNC_EN, 2)
    wr(dev, REG_SYS_FUNC_EN, 2, fe | 0x0003)
    replay(dev, tdir / "bb_phy.bin", "bb")
    replay(dev, tdir / "bb_agc.bin", "bb")
    replay(dev, tdir / "rf_radioa.bin", "rf")
    wr(dev, BB_LSSI, 4, ((RF_CHNLBW & 0xFF) << 20) | 1)


def beacon(ch):
    bssid = bytes.fromhex("021122334455")
    f = bytearray(b"\x80\x00\x00\x00" + b"\xff" * 6 + bssid + bssid + b"\x00\x00")
    f += b"\x00" * 8 + struct.pack("<HH", 100, 0x0431)
    s = b"WifiIn-Test"
    f += bytes([0, len(s)]) + s + bytes([1, 1, ch])
    r = bytes([0x82, 0x84, 0x8B, 0x96])
    f += bytes([1, len(r)]) + r
    return bytes(f)


def main():
    qsel = int(sys.argv[1], 0)
    n_frames = int(sys.argv[2]) if len(sys.argv) > 2 else 8
    tdir = Path(r"C:\llmProj\WifiIn\wifiin\tables")
    fw = r"C:\llmProj\WifiIn\firmware\rtl8188eufw.bin"

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("open fail %s" % err); return 2
    init(dev, tdir, fw)

    f = beacon(1)
    desc = bytearray(32)
    # rtl8188eu_xmit.c: OWN|FSG|LSG + ((TXDESC_SIZE+OFFSET_SZ)<<OFFSET_SHT) + len
    struct.pack_into("<I", desc, 0,
                     (1 << 31) | (1 << 30) | (1 << 29) | (32 << 16) | len(f))
    # QSEL_SHT = 8
    struct.pack_into("<I", desc, 4, (qsel & 0x1F) << 8)
    pkt = bytes(desc) + f

    ok = 0
    for i in range(n_frames):
        n, e = bulk_out(dev, pkt)
        if n is None:
            print("QSEL=0x%02X 送出 %d/%d 帧 (err=%s)" % (qsel, ok, n_frames, e))
            return 0
        ok += 1
    print("QSEL=0x%02X 送出 %d/%d 帧  (全部成功)" % (qsel, ok, n_frames))
    return 0


if __name__ == "__main__":
    sys.exit(main())
