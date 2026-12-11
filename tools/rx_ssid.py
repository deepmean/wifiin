#!/usr/bin/env python3
"""Capture real 802.11 frames and report which SSIDs we actually hear.

Answers two open questions in one shot:
  * what is the true offset of the MAC frame inside a USB RX buffer
    (found empirically by locating the broadcast address / an SSID tag)
  * which real-world channel the RF_CHNLBW value we wrote is really tuned to
    (the SSID names are ground truth from `netsh wlan show networks`)

usage: rx_ssid.py [--channel 7] [--seconds 6]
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
import rf_rw

RF_CHNLBW = 0x18
REG_BB_LSSI = 0x0840
REG_RFMOD = 0x800
B_CCK_EN = 0x1000000
B_OFDM_EN = 0x2000000
BCAST = b"\xff" * 6
RXDESC = 24

STAGES_PRE_FW = ["poweron", "psnap", "queues"]
STAGES_POST_FW = ["mac", "bb", "rf", "channel", "bbturnon", "bookkeep", "rxset",
                  "misc02", "papply", "cal", "rfpath"]


def tables_dir():
    for c in (HERE.parent / "wifiin" / "tables", HERE.parent / "tables"):
        if c.is_dir():
            return c
    return HERE.parent / "tables"


def rd(dev, reg, n):
    raw, err = control(dev, 0xC0, reg, n)
    if raw is None:
        raise OSError("rd 0x%04X err=%s" % (reg, err))
    return int.from_bytes(raw, "little")


def wr(dev, reg, n, v):
    _, err = control(dev, 0x40, reg, n, v.to_bytes(n, "little"))
    if err:
        raise OSError("wr 0x%04X err=%s" % (reg, err))


def close_dev(dev):
    try:
        from winusb_probe import winusb, kernel32
        h, wu = dev
        winusb.WinUsb_Free(wu)
        kernel32.CloseHandle(h)
    except Exception:
        pass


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


def set_channel(dev, ch):
    old = rf_rw.rf_read(dev, RF_CHNLBW)
    v1 = ((old & 0xFFFFFC00) | (ch & 0x3FF)) & 0xFFFFF
    rf_rw.rf_write(dev, RF_CHNLBW, v1)
    v2 = (v1 & 0xFFFFF3FF) | 0xC00
    rf_rw.rf_write(dev, RF_CHNLBW, v2)
    rf_rw.rf_write(dev, RF_CHNLBW, v2 | 0x8000)
    time.sleep(0.02)
    rf_rw.rf_write(dev, RF_CHNLBW, v2)
    time.sleep(0.12)
    return rf_rw.rf_read(dev, RF_CHNLBW)


def ssids(frame):
    """Walk the tagged parameters of a management frame.

    Beacon / probe response carry the 12-byte fixed field (timestamp,
    interval, capability) before the IEs; a probe request starts with them
    right after the 24-byte header.
    """
    out = []
    if len(frame) < 24:
        return out
    fc = struct.unpack_from("<H", frame, 0)[0]
    subtype = (fc >> 4) & 0xF
    off = 24 if subtype == 4 else 36
    if len(frame) < off:
        return out
    while off + 2 <= len(frame):
        tid = frame[off]
        tlen = frame[off + 1]
        body = frame[off + 2:off + 2 + tlen]
        if len(body) < tlen:
            break
        if tid == 0:
            try:
                out.append(body.decode("utf-8", "replace"))
            except Exception:
                pass
        if tid == 3 and body:
            out.append("ch=%d" % body[0])
        off += 2 + tlen
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", type=int, default=7)
    ap.add_argument("--seconds", type=int, default=6)
    a = ap.parse_args()

    print("[1] bring-up chain")
    bringup(a.channel)

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    names = collections.Counter()
    offs = collections.Counter()
    total = 0
    shown = 0
    try:
        v = rd(dev, REG_RFMOD, 4)
        if not (v & B_CCK_EN and v & B_OFDM_EN):
            wr(dev, REG_RFMOD, 4, v | B_CCK_EN | B_OFDM_EN)
        got = set_channel(dev, a.channel)
        print("[2] RF 0x18 = 0x%05X, capturing %d s"
              % (got, a.seconds))

        t0 = time.time()
        while time.time() - t0 < a.seconds:
            data, _ = bulk_in(dev, 32768, 0x81, 250)
            if not data:
                continue
            total += 1
            i = data.find(BCAST)
            while i >= 0:
                offs[i - 4] += 1
                i = data.find(BCAST, i + 1)
            # The RX descriptor tells us where the frame starts: dw0[19:16] is
            # the driver-info size in 8-byte units, so the MAC frame begins at
            # RXDESC + drvinfo.  _InitDriverInfoSize(4) -> 24 + 32 = 56, which
            # is where the probe-request FC 0x0040 actually shows up.
            dw0 = struct.unpack_from("<I", data, 0)[0]
            drv_sz = ((dw0 >> 16) & 0xF) * 8
            bases = [RXDESC + drv_sz, RXDESC, RXDESC + 8, RXDESC + 32]
            for base in bases:
                if base + 24 > len(data):
                    continue
                fc = struct.unpack_from("<H", data, base)[0]
                if fc in (0x0080, 0x0050, 0x0040, 0x0008, 0x0048):
                    f = data[base:]
                    info = ssids(f)
                    if info:
                        names[", ".join(info)] += 1
                    if shown < 4:
                        print("    base %d fc=0x%04X %s" % (base, fc,
                                                            " ".join(info)))
                        shown += 1
                    break
    finally:
        close_dev(dev)

    print("[3] %d buffers" % total)
    print("    broadcast-addr positions (offset-4 = frame start):")
    for k, v in offs.most_common(8):
        print("      %d  x%d" % (k, v))
    print("    beacons/probe-responses parsed: %d" % sum(names.values()))
    for k, v in names.most_common(12):
        print("      %-40s x%d" % (k, v))
    return 0


if __name__ == "__main__":
    sys.exit(main())
