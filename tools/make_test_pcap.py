#!/usr/bin/env python3
"""生成一个合成 pcap：beacon + EAPOL M1 + M2，用于离线自测转换器。"""
import struct
import sys

AP = bytes.fromhex("504f3b0b6d0e")
STA = bytes.fromhex("aabbccddeeff")
SSID = b"liyuchenjia1"
ANONCE = bytes(range(32))
SNONCE = bytes(range(32, 64))
MIC = bytes.fromhex("00112233445566778899aabbccddeeff")


def radiotap():
    # len=8, present=0
    return struct.pack("<BBHI", 0, 0, 8, 0)


def beacon():
    b = bytearray()
    b += b"\x80\x00\x00\x00"
    b += b"\xff" * 6 + AP + AP + b"\x00\x00"
    b += b"\x00" * 8 + struct.pack("<HH", 100, 0x0431)
    b += bytes([0, len(SSID)]) + SSID
    b += bytes([1, 1, 1])
    return bytes(b)


def data_hdr(a1, a2, a3, flags=0x01):
    b = bytearray()
    b += bytes([0x08, flags, 0x00, 0x00])
    b += a1 + a2 + a3 + b"\x00\x00"
    return bytes(b)


def llc():
    return b"\xaa\xaa\x03\x00\x00\x00\x88\x8e"


def eapol_key(key_info, nonce, mic=None, replay=1):
    body = bytearray()
    body += b"\x02\x03"                          # version, type=key
    body += struct.pack(">H", 95)                # length
    body += b"\x02"                              # descriptor type
    body += struct.pack(">H", key_info)
    body += struct.pack(">H", 16)                # key length
    body += struct.pack(">Q", replay)            # replay counter
    body += nonce
    body += b"\x00" * 16                         # IV
    body += b"\x00" * 8                          # RSC
    body += b"\x00" * 8                          # Key ID
    body += (mic if mic else b"\x00" * 16)       # MIC
    body += struct.pack(">H", 0)                 # key data length
    return bytes(body)


def write_pcap(path):
    frames = []
    frames.append(beacon())
    # M1: AP -> STA (fromDS), ACK bit set, no MIC
    frames.append(data_hdr(STA, AP, AP, 0x02) + llc() + eapol_key(0x008A, ANONCE))
    # M2: STA -> AP (toDS), MIC bit set, no ACK
    frames.append(data_hdr(AP, STA, AP, 0x01) + llc() + eapol_key(0x010A, SNONCE, MIC))

    out = bytearray()
    out += struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 262144, 127)
    for f in frames:
        pkt = radiotap() + f
        out += struct.pack("<IIII", 0, 0, len(pkt), len(pkt)) + pkt
    open(path, "wb").write(bytes(out))
    print("wrote %s (%d frames)" % (path, len(frames)))


if __name__ == "__main__":
    write_pcap(sys.argv[1] if len(sys.argv) > 1 else "test_handshake.pcap")
