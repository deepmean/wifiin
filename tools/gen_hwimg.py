#!/usr/bin/env python3
"""
从经典 rtl8188eu 驱动里抽取 8188E 的初始化表，转成 wifiin 可回放的二进制。

数据格式（odm 的 *Array 均为成对 u32）：
    (offset, data) 有效写
    v1 == 0xfe/0xfd/0xfc/0xfb/0xffe  延时标记
    v1 >= 0xCDCDCDCD                 条件块标记（板型/接口/平台），首版跳过

输出记录: <u32 addr><u32 value> 8 字节/条
    bb_phy.bin    → 写 0x800 + addr
    bb_agc.bin    → 写 0x800 + addr
    mac_reg.bin   → 写 addr
    rf_radioa.bin → RF 间接写（LSSI），reg = addr
"""
import re
import struct
import sys
from pathlib import Path

DELAY_MARKS = {0xfe, 0xfd, 0xfc, 0xfb, 0xffe}
COND_THRESHOLD = 0xCDCDCDCD


def grab_array(text: str, name: str):
    m = re.search(rf"{name}\s*\[\s*\]\s*=\s*\{{(.*?)\}}\s*;", text, re.S)
    if not m:
        raise SystemExit(f"数组 {name} 未找到")
    return [int(x, 16) for x in re.findall(r"0x[0-9A-Fa-f]+", m.group(1))]


def pairs(vals, keep_delays=False):
    out = []
    skipped_cond = 0
    i = 0
    while i + 1 < len(vals):
        a, b = vals[i], vals[i + 1]
        if a >= COND_THRESHOLD:
            skipped_cond += 1
            i += 2
            continue
        if a in DELAY_MARKS:
            if keep_delays:
                out.append((a, b))
            i += 2
            continue
        out.append((a, b))
        i += 2
    return out, skipped_cond


def dump(path: Path, recs):
    with path.open("wb") as f:
        for a, b in recs:
            f.write(struct.pack("<2I", a & 0xFFFFFFFF, b & 0xFFFFFFFF))
    print(f"  {path.name:16s} {len(recs):4d} 条  {path.stat().st_size:5d} B")


def main():
    root = Path(sys.argv[1])          # .../ref/rtl8188eu-classic
    outdir = Path(sys.argv[2])        # .../wifiin/tables
    outdir.mkdir(parents=True, exist_ok=True)

    bb_src = (root / "hal" / "HalHWImg8188E_BB.c").read_text(errors="ignore")
    rf_src = (root / "hal" / "HalHWImg8188E_RF.c").read_text(errors="ignore")
    mac_src = (root / "hal" / "HalHWImg8188E_MAC.c").read_text(errors="ignore")

    for name, src, out, note in [
        ("array_phy_reg_1t_8188e", bb_src, "bb_phy.bin", ""),
        ("array_agc_tab_1t_8188e", bb_src, "bb_agc.bin", ""),
        ("array_MAC_REG_8188E", mac_src, "mac_reg.bin", ""),
        ("Array_RadioA_1T_8188E", rf_src, "rf_radioa.bin", ""),
    ]:
        recs, cond = pairs(grab_array(src, name))
        print(f"{name}: 有效 {len(recs)} 条, 跳过条件块 {cond} 个")
        dump(outdir / out, recs)


if __name__ == "__main__":
    main()