#!/usr/bin/env python3
"""8188E 分阶段 bring-up，每阶段后做健康检查（读 SYS_CFG）。
   任一阶段 err=121 就说明该阶段写坏了，用 pnputil /restart-device 恢复。

用法: phy_stage.py <stage> [tables_dir] [channel]
      stage = probe | poweron | mac | bb | rf | channel | tx
"""
import struct
import sys
import time
from pathlib import Path

from winusb_probe import open_device, control, bulk_out, DEVICE_PATH

REG_SYS_CFG = 0x00F0
REG_MCUFWDL = 0x0080
REG_SYS_FUNC_EN = 0x0002
REG_CR = 0x0100
REG_TXPAUSE = 0x0522
BB_LSSI = 0x840
RF_CHNLBW = 0x18


def rd32(dev, reg):
    raw, err = control(dev, 0xC0, reg, 4)
    if raw is None:
        raise OSError("rd32 0x%04X err=%s" % (reg, err))
    return int.from_bytes(raw, "little")


def wr32(dev, reg, val):
    _, err = control(dev, 0x40, reg, 4, val.to_bytes(4, "little"))
    if err:
        raise OSError("wr32 0x%04X err=%s" % (reg, err))


def wr16(dev, reg, val):
    _, err = control(dev, 0x40, reg, 2, val.to_bytes(2, "little"))
    if err:
        raise OSError("wr16 0x%04X err=%s" % (reg, err))


def rd16(dev, reg):
    raw, err = control(dev, 0xC0, reg, 2)
    if raw is None:
        raise OSError("rd16 0x%04X err=%s" % (reg, err))
    return int.from_bytes(raw, "little")


def health(dev, tag):
    v = rd32(dev, REG_SYS_CFG)
    m = rd32(dev, REG_MCUFWDL)
    print("  [ok] %-8s SYS_CFG=0x%08X MCUFWDL=0x%08X" % (tag, v, m))
    return v


def replay(dev, path, kind, verbose=False):
    data = Path(path).read_bytes()
    if kind == "pwrseq":
        # 20 字节记录: base, offset, msk, value, cmd
        n = len(data) // 20
        applied = 0
        for i in range(n):
            base, off, msk, val, cmd = struct.unpack_from("<5I", data, i * 20)
            if cmd != 0x01:            # 只处理 PWR_CMD_WRITE
                continue
            reg = (base + off) & 0xFFFFFFFF
            cur = rd32(dev, reg)
            wr32(dev, reg, (cur & ~msk) | (val & msk))
            applied += 1
        return applied

    n = len(data) // 8
    fails = []
    for i in range(n):
        a, v = struct.unpack_from("<2I", data, i * 8)
        if verbose:
            print("    [%3d/%d] %-3s 0x%03X <= 0x%08X" % (i + 1, n, kind, a, v), flush=True)
        try:
            if kind == "mac":
                wr32(dev, a, v)
            elif kind == "bb":
                wr32(dev, 0x800 + a, v)
            elif kind == "rf":
                wr32(dev, BB_LSSI, ((a & 0xFF) << 20) | (v & 0xFFFFF))
        except OSError as ex:
            fails.append((a, v, str(ex)))
            if verbose:
                print("      !! 跳过: %s" % ex, flush=True)
    if fails:
        print("  [warn] %s 有 %d 条写入超时，已跳过:" % (kind, len(fails)), flush=True)
        for a, v, e in fails[:10]:
            print("        0x%03X <= 0x%08X  (%s)" % (a, v, e), flush=True)
    return n - len(fails)


def main():
    stage = sys.argv[1] if len(sys.argv) > 1 else "probe"
    tdir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("tables")
    ch = int(sys.argv[3]) if len(sys.argv) > 3 else 1

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    health(dev, "before")

    if stage == "probe":
        print("  FUNC_EN=0x%04X" % rd16(dev, REG_SYS_FUNC_EN))
        return 0

    if stage == "poweron":
        print("[stage] poweron  %d 条" % replay(dev, tdir / "poweron.bin", "pwrseq"))
        health(dev, "poweron")
        # rtl8188eu_InitPowerOn: REG_CR 清零后使能 DMA/WMAC/SCHEDULE/SEC/CALTMR
        wr16(dev, 0x0100, 0x0000)
        time.sleep(0.01)
        # 厂商：先写 0，再写绝对位掩码（读回值在此状态下不可靠，不能做 read-modify-write）
        wr16(dev, 0x0100, 0x033F)
        time.sleep(0.01)
        print("  REG_CR=0x%04X" % rd16(dev, 0x0100))
        health(dev, "reg_cr")

    elif stage == "mac":
        pass

    elif stage == "queues":
        # 对齐 _InitQueueReservedPage / _InitTxBufferBoundary / _InitPageBoundary
        wr16(dev, 0x0214, 0x0000)          # REG_RQPN_NPQ
        wr16(dev, 0x0214, 0x000D)
        wr32(dev, 0x0200, 0x808E000D)      # REG_RQPN
        for reg in (0x0424, 0x0425, 0x045D, 0x0114):
            _, e = control(dev, 0x40, reg, 1, bytes([0xAA]))   # TX_PAGE_BOUNDARY_88E
            if e:
                print("  [warn] bndy 0x%03X err=%s" % (reg, e))
        _, e = control(dev, 0x40, 0x0209, 1, bytes([0xAA]))    # REG_TDECTRL+1
        wr16(dev, 0x0116, 0x23FF)          # REG_TRXFF_BNDY+2 = MAX_RX_DMA_BUFFER_SIZE_88E-1
        _, e = control(dev, 0x40, 0x0104, 1, bytes([0x00]))    # REG_PBP = 128/128
        # _InitQueuePriority：单 bulk-out EP，六个队列全部映射 QUEUE_HIGH(3)
        t = rd16(dev, 0x010C)
        wr16(dev, 0x010C, (t & 0x0007) | 0xFFF0)               # REG_TRXDMA_CTRL
        # REG_CR：NETTYPE = NT_LINK_AP
        cr = rd32(dev, REG_CR)
        wr32(dev, REG_CR, (cr & ~0x00030000) | 0x00010000)
        wr16(dev, REG_TXPAUSE, 0x0000)                          # 打开 TX
        print("  queues/page/boundary + TRXDMA_CTRL=0x%04X 已写入" % rd16(dev, 0x010C))
        health(dev, "queues")

    elif stage == "mac":
        print("[stage] mac      逐条写入 90 条", flush=True)
        print("[stage] mac      %d 条" % replay(dev, tdir / "mac_reg.bin", "mac", verbose=True))
        health(dev, "mac")

    elif stage == "bb":
        fe = rd16(dev, REG_SYS_FUNC_EN)
        print("  FUNC_EN=0x%04X -> 置 BIT0|BIT1" % fe)
        wr16(dev, REG_SYS_FUNC_EN, fe | 0x0003)
        time.sleep(0.01)
        health(dev, "funcen")
        print("[stage] bb_phy   %d 条" % replay(dev, tdir / "bb_phy.bin", "bb"))
        health(dev, "bb_phy")
        print("[stage] bb_agc   %d 条" % replay(dev, tdir / "bb_agc.bin", "bb"))
        health(dev, "bb_agc")

    elif stage == "rf":
        print("[stage] rf       %d 条" % replay(dev, tdir / "rf_radioa.bin", "rf"))
        health(dev, "rf")

    elif stage == "channel":
        wr32(dev, BB_LSSI, ((RF_CHNLBW & 0xFF) << 20) | (ch & 0xFFF))
        time.sleep(0.01)
        print("  RF_CHNLBW=%d" % ch)
        health(dev, "channel")

    elif stage == "tx":
        wr16(dev, REG_TXPAUSE, 0x0000)
        health(dev, "txpause0")
        frame = bytearray()
        frame += b"\x80\x00\x00\x00" + b"\xff" * 6 + bytes.fromhex("021122334455") * 2 + b"\x00\x00"
        frame += b"\x00" * 8 + struct.pack("<HH", 100, 0x0431)
        ssid = b"WifiIn-Test"
        frame += bytes([0, len(ssid)]) + ssid + bytes([1, 1, ch])
        rates = bytes([0x82, 0x84, 0x8B, 0x96])
        frame += bytes([1, len(rates)]) + rates
        desc = bytearray(32)
        struct.pack_into("<I", desc, 0,
                         (1 << 31) | (1 << 30) | (1 << 29) | (32 << 16) | len(frame))
        struct.pack_into("<I", desc, 4, 0x05 << 8)   # QSEL_SHT=8, mgmt queue
        payload = bytes(desc) + bytes(frame)
        for _ in range(20):
            sent, e = bulk_out(dev, payload)
            if sent is None:
                print("[tx] bulk err=%s" % e)
                return 3
            time.sleep(0.1)
        print("[tx] 20 帧已提交")
        health(dev, "tx")

    return 0


if __name__ == "__main__":
    sys.exit(main())
