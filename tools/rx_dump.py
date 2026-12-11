#!/usr/bin/env python3
"""Dump raw RX buffers so the descriptor layout can be verified against real data.

usage: rx_dump.py [--seconds 5] [--channel 1] [--buffers 4]
ASCII only.
"""
import argparse
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from winusb_probe import open_device, bulk_in, DEVICE_PATH

STAGES_PRE_FW = ["poweron", "psnap", "queues"]
STAGES_POST_FW = ["mac", "bb", "rf", "channel", "bbturnon", "bookkeep", "rxset",
                  "misc02", "papply", "cal", "rfpath"]


def tables_dir():
    for c in (HERE.parent / "wifiin" / "tables", HERE.parent / "tables"):
        if c.is_dir():
            return c
    return HERE.parent / "tables"


def bringup(channel):
    py = sys.executable
    t = str(tables_dir())
    fw = str(HERE.parent / "firmware" / "rtl8188eufw.bin")
    for st in STAGES_PRE_FW:
        subprocess.run([py, str(HERE / "phy_stage.py"), st, t, str(channel)],
                       capture_output=True, text=True)
    subprocess.run([py, str(HERE / "fw_download.py"), fw],
                   capture_output=True, text=True)
    for st in STAGES_POST_FW:
        subprocess.run([py, str(HERE / "phy_stage.py"), st, t, str(channel)],
                       capture_output=True, text=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=5)
    ap.add_argument("--channel", type=int, default=1)
    ap.add_argument("--buffers", type=int, default=4)
    ap.add_argument("--no-bringup", action="store_true")
    a = ap.parse_args()

    if not a.no_bringup:
        bringup(a.channel)

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    got = 0
    t0 = time.time()
    try:
        while got < a.buffers and time.time() - t0 < a.seconds:
            data, _ = bulk_in(dev, 32768, 0x81, 300)
            if not data:
                continue
            got += 1
            print("=== buffer %d: %d bytes ===" % (got, len(data)))
            for i in range(0, min(len(data), 160), 16):
                chunk = data[i:i + 16]
                print("  %04X  %s  %s" % (
                    i, " ".join("%02X" % b for b in chunk),
                    "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)))
            dw0 = struct.unpack_from("<I", data, 0)[0]
            print("  dw0=0x%08X pkt_len=%d drvinfo=%d shift=%d crc=%d icv=%d physt=%d qos=%d"
                  % (dw0, dw0 & 0x3FFF, ((dw0 >> 16) & 0xF) * 8,
                     (dw0 >> 24) & 0x3, (dw0 >> 14) & 1, (dw0 >> 15) & 1,
                     (dw0 >> 26) & 1, (dw0 >> 23) & 1))
            # look for the known BSSID of the target AP anywhere in the buffer
            for pat in (bytes.fromhex("504f3b0b6d0e"), b"\xff\xff\xff\xff\xff\xff"):
                idx = data.find(pat)
                if idx >= 0:
                    print("  pattern %s at offset %d (0x%X)" % (pat.hex(), idx, idx))
            # candidate frame starts: show what FC would be at various offsets
            for off in (24, 32, 40, 48, 56, 64):
                if off + 2 <= len(data):
                    fc = struct.unpack_from("<H", data, off)[0]
                    print("    off %2d FC=0x%04X type=%d sub=%d"
                          % (off, fc, (fc >> 2) & 3, (fc >> 4) & 0xF))
    finally:
        try:
            from winusb_probe import winusb, kernel32
            h, wu = dev
            winusb.WinUsb_Free(wu)
            kernel32.CloseHandle(h)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
