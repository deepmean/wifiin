#!/usr/bin/env python3
"""闭环自测：用已知口令生成带正确 MIC 的 pcap -> 转 22000 -> 校验器应命中正确口令、拒绝错误口令。"""
import hmac
import hashlib
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import handshake_to_22000 as H
import wpa_verify as V

AP = bytes.fromhex("504f3b0b6d0e")
STA = bytes.fromhex("aabbccddeeff")
SSID = b"liyuchenjia1"
PASS = "liyuchenjia1"
ANONCE = bytes(range(32))
SNONCE = bytes(range(32, 64))


def eapol_bytes(key_info, nonce, mic=b"\x00" * 16, replay=1):
    b = bytearray()
    b += b"\x02\x03" + struct.pack(">H", 95) + b"\x02"
    b += struct.pack(">H", key_info) + struct.pack(">H", 16)
    b += struct.pack(">Q", replay)
    b += nonce + b"\x00" * 16 + b"\x00" * 8 + b"\x00" * 8
    b += mic + struct.pack(">H", 0)
    return bytes(b)


def compute_mic(passphrase, eapol_zeroed):
    pmk = hashlib.pbkdf2_hmac("sha1", passphrase.encode(), SSID, 4096, 32)
    ptk = V.derive_ptk(pmk, AP, STA, (ANONCE, SNONCE))
    return hmac.new(ptk[:16], eapol_zeroed, hashlib.sha1).digest()[:16]


def radiotap():
    return struct.pack("<BBHI", 0, 0, 8, 0)


def beacon():
    b = bytearray(b"\x80\x00\x00\x00" + b"\xff" * 6 + AP + AP + b"\x00\x00")
    b += b"\x00" * 8 + struct.pack("<HH", 100, 0x0431)
    b += bytes([0, len(SSID)]) + SSID + bytes([1, 1, 1])
    return bytes(b)


def data_hdr(a1, a2, a3, flags):
    return bytes([0x08, flags, 0, 0]) + a1 + a2 + a3 + b"\x00\x00"


def llc():
    return b"\xaa\xaa\x03\x00\x00\x00\x88\x8e"


def main():
    m1 = eapol_bytes(0x008A, ANONCE)
    m2_zero = eapol_bytes(0x010A, SNONCE)
    mic = compute_mic(PASS, m2_zero)
    m2 = eapol_bytes(0x010A, SNONCE, mic)

    frames = [
        beacon(),
        data_hdr(STA, AP, AP, 0x02) + llc() + m1,
        data_hdr(AP, STA, AP, 0x01) + llc() + m2,
    ]
    out = bytearray(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 262144, 127))
    for f in frames:
        pkt = radiotap() + f
        out += struct.pack("<IIII", 0, 0, len(pkt), len(pkt)) + pkt
    pcap = HERE / "selftest.pcap"
    pcap.write_bytes(bytes(out))
    print("[1] pcap 写入 %s, MIC=%s" % (pcap.name, mic.hex()))

    r = subprocess.run([sys.executable, str(HERE / "handshake_to_22000.py"),
                        str(pcap), str(HERE / "selftest.22000")],
                       capture_output=True, text=True)
    print("[2] 转换:", (r.stdout or r.stderr).strip().splitlines()[-1])

    entry = V.parse_22000((HERE / "selftest.22000").read_text().splitlines()[0])
    ok_right = V.check(entry, PASS)
    ok_wrong = V.check(entry, "wrong-password")
    print("[3] 正确口令 %r -> %s" % (PASS, ok_right))
    print("[4] 错误口令 -> %s" % ok_wrong)
    ok = ok_right and not ok_wrong
    print("[%s] 闭环自测" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())