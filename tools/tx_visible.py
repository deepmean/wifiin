#!/usr/bin/env python3
"""Is our transmitter actually radiating?  Ask the built-in Wi-Fi adapter.

We inject a beacon carrying SSID "WifiIn-Test" on channel 1 for N seconds and
poll `netsh wlan show networks` at the same time.  The Windows adapter scans
2.4 GHz in the background, so a well-formed beacon shows up as a visible SSID.
That splits "RF front end is dead" from "receive path is deaf" without any
second SDR: TX visible -> antenna and PA are fine.

usage: tx_visible.py [--channel 1] [--seconds 45] [--ssid WifiIn-Test]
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

from winusb_probe import open_device, control, bulk_out, DEVICE_PATH
import rf_rw

RF_CHNLBW = 0x18
REG_RFMOD = 0x800
B_CCK_EN = 0x1000000
B_OFDM_EN = 0x2000000
REG_MAC_TXEN = 0x0522

STAGES_PRE_FW = ["poweron", "psnap", "queues"]
STAGES_POST_FW = ["mac", "bb", "rf", "channel", "bbturnon", "bookkeep", "rxset",
                  "misc02", "papply", "cal", "rfpath"]

RATES = bytes([0x82, 0x84, 0x8B, 0x96])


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


def build_beacon(ssid, ch):
    bssid = bytes.fromhex("021122334455")
    f = bytearray(b"\x80\x00\x00\x00" + b"\xff" * 6 + bssid + bssid + b"\x00\x00")
    f += b"\x00" * 8 + struct.pack("<HH", 100, 0x0401)
    s = ssid.encode("ascii")
    f += bytes([0, len(s)]) + s + bytes([3, 1, ch])
    f += bytes([1, len(RATES)]) + RATES
    dsc = bytearray(32)
    struct.pack_into("<I", dsc, 0, (1 << 31) | (1 << 27) | (1 << 26) | (1 << 24)
                     | (32 << 16) | len(f))
    struct.pack_into("<I", dsc, 4, 0x12 << 8)
    struct.pack_into("<I", dsc, 12, 8 << 28)
    struct.pack_into("<I", dsc, 16, 0x180)
    cs = 0
    for i in range(16):
        cs ^= struct.unpack_from("<H", dsc, i * 2)[0]
    struct.pack_into("<I", dsc, 28, cs & 0xFFFF)
    return bytes(dsc) + bytes(f)


def scan_for(ssid):
    try:
        out = subprocess.run(["netsh", "wlan", "show", "networks"],
                             capture_output=True, text=True, timeout=25).stdout
    except Exception:
        return False, ""
    return (ssid in out), out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", type=int, default=1)
    ap.add_argument("--seconds", type=int, default=45)
    ap.add_argument("--ssid", default="WifiIn-Test")
    a = ap.parse_args()

    print("[1] bring-up chain")
    bringup(a.channel)

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    hit = False
    sent = 0
    try:
        v = rd(dev, REG_RFMOD, 4)
        if not (v & B_CCK_EN and v & B_OFDM_EN):
            wr(dev, REG_RFMOD, 4, v | B_CCK_EN | B_OFDM_EN)
            v = rd(dev, REG_RFMOD, 4)
        print("[2] rFPGA0_RFMOD=0x%08X bCCKEn=%d bOFDMEn=%d"
              % (v, (v >> 24) & 1, (v >> 25) & 1))
        wr(dev, REG_MAC_TXEN, 2, 0)
        set_channel(dev, a.channel)
        print("[3] RF 0x18 = 0x%05X" % rf_rw.rf_read(dev, RF_CHNLBW))

        pkt = build_beacon(a.ssid, a.channel)
        print("[4] injecting %d bytes every 40 ms for %d s, polling netsh"
              % (len(pkt), a.seconds))
        t0 = time.time()
        next_scan = 0.0
        while time.time() - t0 < a.seconds:
            n, _ = bulk_out(dev, pkt)
            if n:
                sent += 1
            time.sleep(0.04)
            if time.time() >= next_scan:
                next_scan = time.time() + 6.0
                found, _ = scan_for(a.ssid)
                print("    t=%4.1fs sent=%-5d netsh sees '%s': %s"
                      % (time.time() - t0, sent, a.ssid, found))
                if found:
                    hit = True
                    break
    finally:
        close_dev(dev)

    print("[5] sent %d frames, visible=%s" % (sent, hit))
    if not hit:
        print("    TX not observed by the built-in adapter.")
    return 0 if hit else 1


if __name__ == "__main__":
    sys.exit(main())
