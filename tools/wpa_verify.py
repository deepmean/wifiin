#!/usr/bin/env python3
"""
WPA2-PSK 握手校验 / 纯 Python 破解（不依赖 hashcat）。
输入 hashcat 22000 行，验证候选口令是否匹配 MIC。

用法:
    wpa_verify.py <file.22000> <passphrase>      # 单个口令验证
    wpa_verify.py <file.22000> --dict rockyou.txt # 字典尝试

实现: PBKDF2-SHA1(4096) -> PMK, PRF-512 -> PTK, HMAC-SHA1(KCK, EAPOL) -> MIC
"""
import hashlib
import hmac
import struct
import sys


def parse_22000(line):
    f = line.strip().split("*")
    if len(f) < 9 or f[0] != "WPA":
        return None
    if f[1] != "02":
        return None
    return {
        "mic": bytes.fromhex(f[2]),
        "ap": bytes.fromhex(f[3]),
        "sta": bytes.fromhex(f[4]),
        "ssid": bytes.fromhex(f[5]),
        "anonce": bytes.fromhex(f[6]),
        "eapol": bytes.fromhex(f[7]),
    }


def prf512(pmk, label, data):
    """802.11i PRF-512（HMAC-SHA1）"""
    out = b""
    i = 0
    while len(out) < 64:
        out += hmac.new(pmk, label + b"\x00" + data + bytes([i]), hashlib.sha1).digest()
        i += 1
    return out[:64]


def derive_ptk(pmk, ap, sta, snonce_or_anonce_pair):
    """PTK = PRF-512(PMK, "Pairwise key expansion", min||max||min||max)"""
    a, b = ap, sta
    if a > b:
        a, b = b, a
    na, nb = snonce_or_anonce_pair
    if na > nb:
        na, nb = nb, na
    return prf512(pmk, b"Pairwise key expansion", a + b + na + nb)


def check(entry, passphrase):
    e = entry["eapol"]
    # 从 EAPOL 取 SNonce（M2 的 nonce）与 key info
    if len(e) < 99:
        return False
    nonce = e[17:49]
    pmk = hashlib.pbkdf2_hmac("sha1", passphrase.encode("utf-8"), entry["ssid"], 4096, 32)
    ptk = derive_ptk(pmk, entry["ap"], entry["sta"], (entry["anonce"], nonce))
    kck = ptk[0:16]
    mac = hmac.new(kck, e, hashlib.sha1).digest()[:16]
    return hmac.compare_digest(mac, entry["mic"])


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    lines = [l for l in open(sys.argv[1], encoding="utf-8").read().splitlines() if l.strip()]
    if not lines:
        print("[x] 22000 文件为空")
        return 2
    entry = parse_22000(lines[0])
    if not entry:
        print("[x] 不是 WPA*02* 格式")
        return 2

    if sys.argv[2] == "--dict":
        n = 0
        for pw in open(sys.argv[3], encoding="utf-8", errors="ignore"):
            pw = pw.rstrip("\r\n")
            n += 1
            if n % 2000 == 0:
                print("  tried %d ..." % n, flush=True)
            if check(entry, pw):
                print("[+] FOUND: %s  (after %d)" % (pw, n))
                return 0
        print("[-] 字典跑完 %d 条，未命中" % n)
        return 3

    ok = check(entry, sys.argv[2])
    print("[%s] passphrase=%r ssid=%s" %
          ("MATCH" if ok else "no", sys.argv[2], entry["ssid"].decode("utf-8", "replace")))
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())