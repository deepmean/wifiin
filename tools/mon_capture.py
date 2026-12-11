#!/usr/bin/env python3
"""Bring the unit up and capture every 802.11 frame the RX path delivers.

Runs the full doctor chain (including the `bbturnon` stage), then reads bulk IN
and walks the 8188E RX descriptors.  Prints a per-type / per-BSSID summary and
writes a DLT_IEEE802_11 pcap.

usage: mon_capture.py [--seconds 15] [--channel 1] [--out cap.pcap] [--no-bringup]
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

from winusb_probe import open_device, control, bulk_in, DEVICE_PATH

RXDESC_SIZE = 24
STAGES_PRE_FW = ["poweron", "psnap", "queues"]
STAGES_POST_FW = ["mac", "bb", "rf", "channel", "bbturnon", "bookkeep", "rxset",
                  "misc02", "papply", "cal", "rfpath"]

MGMT = {0: "assoc-req", 1: "assoc-resp", 2: "reassoc-req", 3: "reassoc-resp",
        4: "probe-req", 5: "probe-resp", 8: "beacon", 9: "atim",
        10: "disassoc", 11: "auth", 12: "deauth", 13: "action"}
CTRL = {8: "block-ack-req", 9: "block-ack", 10: "ps-poll", 11: "rts",
        12: "cts", 13: "ack", 14: "cf-end", 15: "cf-end-ack"}
DATA = {0: "data", 1: "data-cf-ack", 2: "data-cf-poll", 3: "data-cf-ack-poll",
        4: "null", 5: "cf-ack", 6: "cf-poll", 7: "cf-ack-poll",
        8: "qos-data", 9: "qos-data-cf-ack", 12: "qos-null", 15: "qos-cf-poll"}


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
    r = subprocess.run([py, str(HERE / "fw_download.py"), fw],
                       capture_output=True, text=True)
    print("  firmware: %s" % ("ok" if "FW ready" in r.stdout else "FAIL"))
    for st in STAGES_POST_FW:
        subprocess.run([py, str(HERE / "phy_stage.py"), st, t, str(channel)],
                       capture_output=True, text=True)


def close_dev(dev):
    try:
        from winusb_probe import winusb, kernel32
        h, wu = dev
        winusb.WinUsb_Free(wu)
        kernel32.CloseHandle(h)
    except Exception:
        pass


def macstr(b):
    return ":".join("%02X" % x for x in b)


class Pcap:
    def __init__(self, path):
        self.f = open(path, "wb")
        self.f.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 105))

    def write(self, frame):
        ts = time.time()
        self.f.write(struct.pack("<IIII", int(ts), int((ts % 1) * 1e6),
                                 len(frame), len(frame)))
        self.f.write(frame)

    def close(self):
        self.f.close()


def parse_desc(buf, off, n):
    """Return (pkt_len, drvinfo, shift, crc_err, icv_err, frame_off) or None."""
    if off + RXDESC_SIZE > n:
        return None
    dw0 = struct.unpack_from("<I", buf, off)[0]
    pkt_len = dw0 & 0x3FFF
    drvinfo = ((dw0 >> 16) & 0xF) * 8
    shift = (dw0 >> 24) & 0x3
    crc_err = (dw0 >> 14) & 1
    icv_err = (dw0 >> 15) & 1
    foff = off + RXDESC_SIZE + drvinfo + shift
    if pkt_len == 0 or foff + pkt_len > n:
        return None
    return pkt_len, drvinfo, shift, crc_err, icv_err, foff


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=15)
    ap.add_argument("--channel", type=int, default=1)
    ap.add_argument("--out", default="mon.pcap")
    ap.add_argument("--no-bringup", action="store_true")
    a = ap.parse_args()

    if not a.no_bringup:
        print("[1] bring-up chain")
        bringup(a.channel)

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    pc = Pcap(a.out)
    types = collections.Counter()
    bssids = collections.Counter()
    total = 0
    bad = 0
    t0 = time.time()
    print("[2] capturing %d s on channel %d -> %s" % (a.seconds, a.channel, a.out))
    try:
        while time.time() - t0 < a.seconds:
            data, _ = bulk_in(dev, 32768, 0x81, 300)
            if not data:
                continue
            n = len(data)
            off = 0
            while True:
                d = parse_desc(data, off, n)
                if d is None:
                    break
                pkt_len, drvinfo, shift, crc_err, icv_err, foff = d
                frame = data[foff:foff + pkt_len]
                off = foff + pkt_len
                total += 1
                if crc_err or icv_err:
                    bad += 1
                    continue
                pc.write(frame)
                if len(frame) < 24:
                    continue
                fc = struct.unpack_from("<H", frame, 0)[0]
                ftype = (fc >> 2) & 3
                sub = (fc >> 4) & 0xF
                if ftype == 0:
                    name = MGMT.get(sub, "mgmt-%d" % sub)
                elif ftype == 1:
                    name = CTRL.get(sub, "ctrl-%d" % sub)
                elif ftype == 2:
                    name = DATA.get(sub, "data-%d" % sub)
                else:
                    name = "ext"
                types[name] += 1
                if ftype in (0, 2) and len(frame) >= 22:
                    bssids[macstr(frame[16:22])] += 1
    finally:
        pc.close()
        close_dev(dev)

    print("[3] %d descriptors, %d CRC/ICV errors, %d frames written"
          % (total, bad, sum(types.values())))
    print("    frame types:")
    for k, v in types.most_common():
        print("      %-16s %d" % (k, v))
    print("    BSSIDs (addr3):")
    for k, v in bssids.most_common(10):
        print("      %s  %d" % (k, v))
    return 0


if __name__ == "__main__":
    sys.exit(main())
