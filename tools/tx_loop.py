#!/usr/bin/env python3
"""Continuously inject a WifiIn-Test beacon for N seconds (TX throughput test).

usage: tx_loop.py [seconds] [channel]
"""
import struct
import sys
import time

from winusb_probe import open_device, control, bulk_out, DEVICE_PATH


def main():
    secs = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    ch = int(sys.argv[2]) if len(sys.argv) > 2 else 1

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    def wr(r, n, v):
        control(dev, 0x40, r, n, v.to_bytes(n, "little"))

    wr(0x0522, 2, 0)

    bssid = bytes.fromhex("021122334455")
    f = bytearray(b"\x80\x00\x00\x00" + b"\xff" * 6 + bssid + bssid + b"\x00\x00")
    f += b"\x00" * 8 + struct.pack("<HH", 100, 0x0431)
    ssid = b"WifiIn-Test"
    f += bytes([0, len(ssid)]) + ssid + bytes([3, 1, ch])
    rates = bytes([0x82, 0x84, 0x8B, 0x96])
    f += bytes([1, len(rates)]) + rates

    dsc = bytearray(32)
    # OWN=31 FSG=27 LSG=26 BMC=24 OFFSET=32<<16
    struct.pack_into("<I", dsc, 0, (1 << 31) | (1 << 27) | (1 << 26) | (1 << 24)
                     | (32 << 16) | len(f))
    struct.pack_into("<I", dsc, 4, 0x12 << 8)      # QSLT_MGNT
    struct.pack_into("<I", dsc, 12, 8 << 28)
    struct.pack_into("<I", dsc, 16, 0x180)
    cs = 0
    for i in range(16):
        cs ^= struct.unpack_from("<H", dsc, i * 2)[0]
    struct.pack_into("<I", dsc, 28, cs & 0xFFFF)
    pkt = bytes(dsc) + bytes(f)

    t0 = time.time()
    ok = 0
    while time.time() - t0 < secs:
        n, e = bulk_out(dev, pkt)
        if n is None:
            time.sleep(0.005)
            continue
        ok += 1
        time.sleep(0.015)
    print("[tx] sent %d frames in %d s" % (ok, secs))
    return 0


if __name__ == "__main__":
    sys.exit(main())