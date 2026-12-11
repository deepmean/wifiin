#!/usr/bin/env python3
"""
从 pcap（radiotap 或 802.11 linktype）中提取 WPA2 EAPOL 握手 / PMKID，
输出 hashcat 22000 格式（WPA*02*... / WPA*01*...）。

用法:
    handshake_to_22000.py <in.pcap> [out.22000]

支持的输入:
    - linktype 127 (radiotap)
    - linktype 105 (802.11)
纯标准库实现，不依赖 hcxtools，便于在任意 Windows/Linux 上跑。
"""
import struct
import sys


def read_pcap(path):
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 24:
        return []
    magic = data[:4]
    if magic == b"\xd4\xc3\xb2\xa1":
        endian, nano = "<", False
    elif magic == b"\xa1\xb2\xc3\xd4":
        endian, nano = ">", False
    elif magic == b"\x4d\x3c\xb2\xa1":
        endian, nano = "<", True
    elif magic == b"\xa1\xb2\x3c\x4d":
        endian, nano = ">", True
    else:
        return []
    linktype = struct.unpack_from(endian + "I", data, 20)[0]
    off = 24
    frames = []
    while off + 16 <= len(data):
        _, _, incl, _ = struct.unpack_from(endian + "IIII", data, off)
        off += 16
        if off + incl > len(data):
            break
        frames.append((linktype, data[off:off + incl]))
        off += incl
    return frames


def strip_radiotap(buf):
    if len(buf) < 4:
        return b""
    it_len = struct.unpack_from("<H", buf, 2)[0]
    return buf[it_len:]


def parse_80211(buf):
    """返回 (fc, addr1, addr2, addr3, body) 或 None"""
    if len(buf) < 24:
        return None
    fc = buf[0]
    flags = buf[1]
    ftype = (fc >> 2) & 0x3
    subtype = (fc >> 4) & 0xF
    a1 = buf[4:10]
    a2 = buf[10:16]
    a3 = buf[16:22]
    hdr = 24
    if ftype == 2 and (fc & 0x03) == 0x03:      # QoS data
        hdr += 2
    if len(buf) < hdr:
        return None
    return (fc, flags, ftype, subtype, a1, a2, a3, buf[hdr:])


def find_ssid_from_beacon(body):
    """从 beacon body（固定 12 字节 + IEs）解析 SSID"""
    if len(body) < 12:
        return None
    i = 12
    while i + 2 <= len(body):
        eid, elen = body[i], body[i + 1]
        if i + 2 + elen > len(body):
            break
        if eid == 0:
            return body[i + 2:i + 2 + elen]
        i += 2 + elen
    return None


def is_eapol(body):
    """LLC/SNAP + EtherType 0x888E"""
    return len(body) >= 8 and body[:6] == b"\xaa\xaa\x03\x00\x00\x00" and body[6:8] == b"\x88\x8e"


def parse_eapol_key(eapol):
    """eapol 从 LLC 之后的 0x888E 开始"""
    if len(eapol) < 99:
        return None
    # EAPOL header: version, type(3=key), len(2)
    ver, etype = eapol[0], eapol[1]
    if etype != 3:
        return None
    ver_ = eapol[0]
    key_info = struct.unpack_from(">H", eapol, 5)[0]
    key_len = struct.unpack_from(">H", eapol, 7)[0]
    replay = struct.unpack_from(">Q", eapol, 9)[0]
    nonce = eapol[17:17 + 32]
    mic = eapol[81:81 + 16]
    has_mic = bool(key_info & 0x0100)
    is_pairwise = bool(key_info & 0x0008)
    is_ack = bool(key_info & 0x0080)
    return {
        "ver": ver, "key_info": key_info, "len": key_len, "replay": replay,
        "nonce": nonce, "mic": mic, "has_mic": has_mic,
        "pairwise": is_pairwise, "ack": is_ack,
    }


def zdump(b):
    return b.hex()


def build_22000_eapol(ssid, ap, sta, anonce, eapol_with_mic, mic, msgpair=2):
    """WPA*02*MIC*AP*STA*SSID*ANONCE*EAPOL*MESSAGEPAIR"""
    eap_hex = zdump(eapol_with_mic)
    return "WPA*02*%s*%s*%s*%s*%s*%s*%02x" % (
        mic.hex(), ap.hex(), sta.hex(), ssid.hex(), anonce.hex(), eap_hex, msgpair)


def build_22000_pmkid(pmkid, ap, sta, ssid):
    """WPA*01*PMKID*AP*STA*SSID***"""
    return "WPA*01*%s*%s*%s*%s***" % (pmkid.hex(), ap.hex(), sta.hex(), ssid.hex())


def zero_mic(eapol, offset_in_eapol=81):
    b = bytearray(eapol)
    for i in range(16):
        b[offset_in_eapol + i] = 0
    return bytes(b)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    frames = read_pcap(sys.argv[1])
    if not frames:
        print("[x] no frames / unsupported pcap")
        return 2

    ssid = None
    m1 = {}     # sta -> (ap, anonce)
    out = []

    for linktype, raw in frames:
        buf = strip_radiotap(raw) if linktype == 127 else raw
        p = parse_80211(buf)
        if not p:
            continue
        fc, flags, ftype, subtype, a1, a2, a3, body = p

        if ftype == 0 and subtype == 8:          # beacon
            s = find_ssid_from_beacon(body)
            if s and ssid is None:
                ssid = s
            continue

        if ftype == 2 and is_eapol(body):
            eapol = body[8:]                      # skip LLC/SNAP
            info = parse_eapol_key(eapol)
            if not info or not info["pairwise"]:
                continue
            # 数据帧方向：toDS/fromDS 决定谁是谁
            todss = flags & 0x01
            fromdss = flags & 0x02
            if todss and not fromdss:        # STA -> AP
                ap, sta = a1, a2
            elif fromdss and not todss:      # AP -> STA
                ap, sta = a2, a1
            else:
                ap, sta = a3, a2
            if info["ack"] and not info["has_mic"]:
                m1[sta] = (ap, info["nonce"])     # 保存 ANonce
                continue
            if info["has_mic"] and not info["ack"]:
                if sta in m1 and m1[sta][0] == ap:
                    anonce = m1[sta][1]
                    if ssid is None:
                        continue
                    eap = zero_mic(eapol)
                    out.append(build_22000_eapol(ssid, ap, sta, anonce, eap, info["mic"]))
                    print("[+] EAPOL M2 matched: ap=%s sta=%s ssid=%s"
                          % (ap.hex(":"), sta.hex(":"), ssid.decode("utf-8", "replace")))

    if not out:
        print("[x] 没有凑齐 M1+M2 的握手（需要同时抓到 AP 的 M1 与客户端的 M2）")
        return 3

    dest = sys.argv[2] if len(sys.argv) > 2 else "handshake.22000"
    with open(dest, "w", encoding="utf-8") as f:
        for line in out:
            f.write(line + "\n")
    print("[+] 写入 %s（%d 条）" % (dest, len(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
