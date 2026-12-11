#!/usr/bin/env python3
"""
把 rtl8188eus 的 WLAN_PWR_CFG 上电序列机械转成 wifiin 可回放的二进制表。

条目格式（见 include/Hal8188EPwrSeq.h 顶部注释）：
    { offset, cut_msk, fab_msk, interface_msk, base, cmd, msk, value }

回放语义与 HalPwrSeqCmdParsing 一致：
    v = read32(base + offset)
    v = (v & ~msk) | (value & msk)
    write32(base + offset, v)

用法：
    python tools/gen_pwrseq.py <rtl8188eus 根目录> <输出 poweron.bin>
"""
import re
import struct
import sys
from pathlib import Path

PWR_CMD_WRITE   = 0x01
PWR_CMD_POLLING = 0x02
PWR_CMD_DELAY   = 0x03
PWR_INTF_USB    = 1 << 1
PWR_INTF_ALL    = 0xF
PWR_BASEADDR_MAC = 0

SYM = {
    "PWR_CUT_ALL_MSK": 0xFF,
    "PWR_FAB_ALL_MSK": 0xF,
    "PWR_INTF_SDIO_MSK": 1 << 0,
    "PWR_INTF_USB_MSK": 1 << 1,
    "PWR_INTF_PCI_MSK": 1 << 2,
    "PWR_INTF_ALL_MSK": 0xF,
    "PWR_BASEADDR_MAC": 0,
    "PWR_BASEADDR_USB": 1,
    "PWR_BASEADDR_PCIE": 2,
    "PWR_BASEADDR_SDIO": 3,
    "PWR_CMD_READ": 0x00,
    "PWR_CMD_WRITE": 0x01,
    "PWR_CMD_POLLING": 0x02,
    "PWR_CMD_DELAY": 0x03,
    "PWR_CMD_END": 0x04,
    "BIT0": 1 << 0, "BIT1": 1 << 1, "BIT2": 1 << 2, "BIT3": 1 << 3,
    "BIT4": 1 << 4, "BIT5": 1 << 5, "BIT6": 1 << 6, "BIT7": 1 << 7,
    "BIT8": 1 << 8, "BIT9": 1 << 9, "BIT10": 1 << 10, "BIT11": 1 << 11,
    "BIT12": 1 << 12, "BIT13": 1 << 13, "BIT14": 1 << 14, "BIT15": 1 << 15,
    "BIT16": 1 << 16, "BIT17": 1 << 17, "BIT18": 1 << 18, "BIT19": 1 << 19,
    "BIT20": 1 << 20, "BIT21": 1 << 21, "BIT22": 1 << 22, "BIT23": 1 << 23,
    "BIT24": 1 << 24, "BIT25": 1 << 25, "BIT26": 1 << 26, "BIT27": 1 << 27,
    "BIT28": 1 << 28, "BIT29": 1 << 29, "BIT30": 1 << 30, "BIT31": 1 << 31,
}


def eval_token(tok: str) -> int:
    tok = tok.strip()
    if tok in SYM:
        return SYM[tok]
    if tok.startswith("0x") or tok.startswith("0X"):
        return int(tok, 16)
    if re.fullmatch(r"\d+", tok):
        return int(tok)
    # bare expression of symbols / BIT() / |
    expr = re.sub(r"BIT\((\d+)\)", lambda m: str(1 << int(m.group(1))), tok)
    for name, val in SYM.items():
        expr = re.sub(rf"\b{name}\b", str(val), expr)
    try:
        return int(eval(expr, {"__builtins__": {}}, {}))
    except Exception:
        raise SystemExit(f"无法解析符号: {tok}")


def parse_macros(header: Path):
    text = header.read_text(errors="ignore")
    macros = {}
    for m in re.finditer(r"#define\s+(RTL8188E_\w+)\s*(.*?)(?=\n\s*#define|\n\s*extern|\Z)",
                         text, re.S):
        name, body = m.group(1), m.group(2)
        entries = []
        for em in re.finditer(r"\{([^{}]*)\}", body):
            fields = [f.strip() for f in em.group(1).split(",")]
            if len(fields) != 8:
                continue
            try:
                vals = [eval_token(f) for f in fields]
            except SystemExit:
                # DELAY 条目里的 PWRSEQ_DELAY_US 之类非寄存器常量，注入路径不需要
                continue
            entries.append(vals)
        if entries:
            macros[name] = entries
    return macros


def flow_order(cfile: Path):
    text = cfile.read_text(errors="ignore")
    m = re.search(r"rtl8188E_power_on_flow\[[^\]]*\]\s*=\s*\{(.*?)\};", text, re.S)
    if not m:
        raise SystemExit("找不到 rtl8188E_power_on_flow")
    return re.findall(r"(RTL8188E_\w+)", m.group(1))


def main():
    root = Path(sys.argv[1])
    out = Path(sys.argv[2])
    macros = parse_macros(root / "include" / "Hal8188EPwrSeq.h")
    order = flow_order(root / "hal" / "rtl8188e" / "Hal8188EPwrSeq.c")

    records = []
    skipped_usb_base = 0
    for name in order:
        for offset, cut, fab, intf, base, cmd, msk, val in macros.get(name, []):
            if cmd == 0x04:                      # END
                continue
            if intf != PWR_INTF_ALL and not (intf & PWR_INTF_USB):
                continue
            if base != PWR_BASEADDR_MAC:
                skipped_usb_base += 1            # USB/SDIO 基址块，注入路径不需要
                continue
            records.append((base, offset, msk, val, cmd))

    with out.open("wb") as f:
        for rec in records:
            f.write(struct.pack("<5I", *rec))

    print(f"macros={len(macros)} order={order}")
    print(f"records={len(records)} skipped_non_mac_base={skipped_usb_base}")
    print(f"written: {out} ({out.stat().st_size} bytes, {out.stat().st_size // 20} entries)")


if __name__ == "__main__":
    main()
