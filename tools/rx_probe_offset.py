#!/usr/bin/env python3
"""Find the real 802.11 frame offset inside the USB RX buffer.

The driver says frame_off = RXDESC_SIZE(24) + drvinfo_sz + shift_sz, but the
first captured buffers did not parse as 802.11 at that offset.  This tool does
not assume anything: it captures buffers and reports where the known BSSID of
the target AP (and any all-ones address) actually sits, so the layout can be
derived from data.

usage: rx_probe_offset.py [--seconds 20] [--channel 1] [--bssid 50:4F:3B:0B:6D:0E]
ASCII only.
"""
import argparse
import collections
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
    ap.add_argument("--seconds", type=int, default=20)
    ap.add_argument("--channel", type=int, default=1)
    ap.add_argument("--bssid", default="50:4F:3B:0B:6D:0E")
    ap.add_argument("--no-bringup", action="store_true")
    a = ap.parse_args()

    if not a.no_bringup:
        print("[1] bring-up chain")
        bringup(a.channel)

    bssid = bytes.fromhex(a.bssid.replace(":", "").replace("-", ""))
    bcast = b"\xff" * 6

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    hits = collections.Counter()
    samples = []
    bufs = 0
    sizes = collections.Counter()
    t0 = time.time()
    print("[2] scanning %d s" % a.seconds)
    try:
        while time.time() - t0 < a.seconds:
            data, _ = bulk_in(dev, 32768, 0x81, 300)
            if not data:
                continue
            bufs += 1
            sizes[len(data)] += 1
            for pat, tag in ((bssid, "BSSID"), (bcast, "BCAST")):
                start = 0
                while True:
                    i = data.find(pat, start)
                    if i < 0:
                        break
                    hits["%s@%d" % (tag, i)] += 1
                    if len(samples) < 8:
                        lo = max(0, i - 24)
                        samples.append((tag, i, data[lo:i + 8].hex()))
                    start = i + 1
    finally:
        try:
            from winusb_probe import winusb, kernel32
            h, wu = dev
            winusb.WinUsb_Free(wu)
            kernel32.CloseHandle(h)
        except Exception:
            pass

    print("[3] %d buffers, sizes: %s" % (bufs, dict(sizes)))
    print("    pattern offsets (most common first):")
    for k, v in hits.most_common(20):
        print("      %-14s x%d" % (k, v))
    print("    context samples (24 bytes before the hit):")
    for tag, off, ctx in samples:
        print("      %-6s at %3d  %s" % (tag, off, ctx))
    return 0


if __name__ == "__main__":
    sys.exit(main())
