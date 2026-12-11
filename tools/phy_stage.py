#!/usr/bin/env python3
"""RTL8188EUS staged bring-up (Windows/WinUSB). ASCII only.

usage: phy_stage.py <stage> <tables_dir> [channel]
stages: probe poweron queues mac bb rf channel rxset tx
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
REG_LLT_INIT = 0x01E0
LLT_LAST_TX_ENTRY = 176
TX_PAGE_BNDY = 0xAA


def llt_write(dev, addr, data):
    """_LLTWrite: addr[15:8] | data[7:0] | op(1=write)<<30, then poll op==0"""
    wr(dev, REG_LLT_INIT, 4, ((addr & 0xFF) << 8) | (data & 0xFF) | (1 << 30))
    for _ in range(2000):
        cur = rd(dev, REG_LLT_INIT, 4)
        if ((cur >> 30) & 0x3) == 0:
            return 0
        time.sleep(0.00005)
    return -1


def init_llt(dev, bndy=TX_PAGE_BNDY):
    """InitLLTTable: ring for TX pages then RX pages (vendor order)"""
    for i in range(bndy - 1):
        if llt_write(dev, i, i + 1):
            return -1
    if llt_write(dev, bndy - 1, 0xFF):
        return -1
    for i in range(bndy, LLT_LAST_TX_ENTRY):
        if llt_write(dev, i, i + 1):
            return -1
    return llt_write(dev, LLT_LAST_TX_ENTRY, bndy)


def rd(dev, reg, n):
    raw, err = control(dev, 0xC0, reg, n)
    if raw is None:
        raise OSError("rd 0x%04X/%d err=%s" % (reg, n, err))
    return int.from_bytes(raw, "little")


def wr(dev, reg, n, v):
    _, err = control(dev, 0x40, reg, n, v.to_bytes(n, "little"))
    if err:
        raise OSError("wr 0x%04X/%d err=%s" % (reg, n, err))


def wrb(dev, reg, v):
    _, err = control(dev, 0x40, reg, 1, bytes([v & 0xFF]))
    if err:
        raise OSError("wrb 0x%04X err=%s" % (reg, err))


def rdb(dev, reg):
    raw, err = control(dev, 0xC0, reg, 1)
    if raw is None:
        raise OSError("rdb 0x%04X err=%s" % (reg, err))
    return raw[0]


def health(dev, tag):
    v = rd(dev, REG_SYS_CFG, 4)
    m = rd(dev, REG_MCUFWDL, 4)
    print("  [ok] %-10s SYS_CFG=0x%08X MCUFWDL=0x%08X CR=0x%04X"
          % (tag, v, m, rd(dev, REG_CR, 2)), flush=True)


def replay(dev, path, kind):
    data = Path(path).read_bytes()
    if kind in ("pwr", "pwrseq"):
        for i in range(len(data) // 20):
            base, off, msk, val, cmd = struct.unpack_from("<5I", data, i * 20)
            if cmd != 0x01:
                continue
            r = base + off
            # vendor HalPwrSeqCmdParsing uses 8-bit read-modify-write at the byte offset
            cur = rdb(dev, r)
            wrb(dev, r, (cur & ~msk) | (val & msk))
        return 0
    n = len(data) // 8
    fails = 0
    for i in range(n):
        a, v = struct.unpack_from("<2I", data, i * 8)
        try:
            if kind == "mac":
                # vendor odm_ConfigMAC_8188E applies one BYTE per entry
                wrb(dev, a, v & 0xFF)
            elif kind == "bb":
                # table addresses ARE BB register addresses (0x800-0xFFF)
                wr(dev, a, 4, v)
            elif kind == "rf":
                wr(dev, BB_LSSI, 4, ((a & 0xFF) << 20) | (v & 0xFFFFF))
        except OSError:
            fails += 1
    return fails


def main():
    stage = sys.argv[1] if len(sys.argv) > 1 else "probe"
    tdir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("tables")
    ch = int(sys.argv[3]) if len(sys.argv) > 3 else 1

    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    try:
        health(dev, "before")

        if stage == "probe":
            print("  FUNC_EN=0x%04X RF_CTRL=0x%02X"
                  % (rd(dev, REG_SYS_FUNC_EN, 2), rdb(dev, 0x001F)))
            return 0

        if stage == "poweron":
            print("[stage] poweron %d entries" % replay(dev, tdir / "poweron.bin", "pwrseq"))
            wr(dev, REG_CR, 2, 0x0000)
            time.sleep(0.01)
            wr(dev, REG_CR, 2, 0x063F)
            time.sleep(0.01)
            print("  REG_CR=0x%04X" % rd(dev, REG_CR, 2))
            health(dev, "poweron")

        elif stage == "queues":
            wr(dev, 0x0214, 2, 0x0000)
            wr(dev, 0x0214, 2, 0x000D)
            wr(dev, 0x0200, 4, 0x808E000D)
            for r in (0x0424, 0x0425, 0x045D, 0x0114):
                wrb(dev, r, 0xAA)               # TX_PAGE_BOUNDARY_88E
            wrb(dev, 0x0209, 0xAA)              # REG_TDECTRL+1
            wr(dev, 0x0116, 2, 0x23FF)          # RX page boundary
            wrb(dev, 0x0104, 0x00)              # REG_PBP 128/128
            wr(dev, 0x010C, 2, (rd(dev, 0x010C, 2) & 7) | 0xFFF0)
            print("  TRXDMA_CTRL=0x%04X" % rd(dev, 0x010C, 2))
            health(dev, "queues")

        elif stage == "mac":
            f = replay(dev, tdir / "mac_reg.bin", "mac")
            print("  mac table: %d failed" % f)
            health(dev, "mac")

        elif stage == "bb":
            # PHY_BBConfig8188E
            fe = rd(dev, REG_SYS_FUNC_EN, 2)
            wr(dev, REG_SYS_FUNC_EN, 2, fe | (1 << 13) | 0x0003)
            time.sleep(0.01)
            wrb(dev, 0x001F, 0x07)              # RF_EN|RF_RSTB|RF_SDMRSTB
            # FEN_USBA(0x04)|FEN_USBD(0x10)|FEN_BB_GLB_RSTn(0x02)|FEN_BBRSTB(0x01)
            wrb(dev, 0x0002, 0x17)
            time.sleep(0.01)
            print("  FUNC_EN=0x%04X RF_CTRL=0x%02X"
                  % (rd(dev, REG_SYS_FUNC_EN, 2), rdb(dev, 0x001F)))
            health(dev, "bb_on")
            f1 = replay(dev, tdir / "bb_phy.bin", "bb")
            f2 = replay(dev, tdir / "bb_agc.bin", "bb")
            print("  bb tables: phy %d / agc %d failed" % (f1, f2))
            health(dev, "bb")

        elif stage == "rf":
            f = replay(dev, tdir / "rf_radioa.bin", "rf")
            print("  rf table: %d failed" % f)
            health(dev, "rf")

        elif stage == "channel":
            # PHY_SwChnl8188E 20MHz: BWOPMODE |= BIT2, clear RFMOD.bRFMOD
            wrb(dev, 0x0603, rdb(dev, 0x0603) | 0x04)
            wr(dev, 0x800, 4, rd(dev, 0x800, 4) & ~0x1)
            wr(dev, 0x900, 4, rd(dev, 0x900, 4) & ~0x1)
            wr(dev, BB_LSSI, 4, ((RF_CHNLBW & 0xFF) << 20) | (ch & 0xFFF))
            time.sleep(0.01)
            print("  RF_CHNLBW=%d BWOPMODE=0x%02X" % (ch, rdb(dev, 0x0603)))
            health(dev, "channel")

        elif stage == "rxset":
            wr(dev, 0x0610, 4, 0x87654321)
            wr(dev, 0x0700, 4, 0x87654321)
            wrb(dev, 0x0420, rdb(dev, 0x0420) | 0x80)
            wrb(dev, 0x0640, 0x40)
            wr(dev, 0x00B4, 4, 0xFFFFFFFF)
            wr(dev, 0x00B0, 4, 0x00000000)
            wr(dev, 0x00B8, 4, 0x00000000)
            wrb(dev, 0xFE55, rdb(dev, 0xFE55) | 0x10)
            wrb(dev, 0x01CC, 0x0F)
            wr(dev, REG_CR, 2, 0x063F)
            wr(dev, REG_TXPAUSE, 2, 0x0000)
            wr(dev, 0x06A0, 2, 0xFFFF)
            wr(dev, 0x06A2, 2, 0xFFFF)
            wr(dev, 0x06A4, 2, 0xFFFF)
            wr(dev, 0x0608, 4, 0x700060CF)                 # vendor ReceiveConfig
            # USB RX DMA aggregation (working driver: USB_RX_AGG_DMA)
            wrb(dev, 0x010C, rdb(dev, 0x010C) | 0x04)      # RXDMA_AGG_EN = BIT2
            wrb(dev, 0xFE55, rdb(dev, 0xFE55) & ~0x08)     # USB_AGG_EN off
            wrb(dev, 0x0280, 48)                           # UsbRxAggPageCount
            wrb(dev, 0x0281, 0x04)                         # UsbRxAggPageTimeout
            print("  rxset done")
            health(dev, "rxset")

        elif stage == "llt":
            rc = init_llt(dev)
            print("  LLT init: %s" % ("ok" if rc == 0 else "FAILED"))
            health(dev, "llt")

        elif stage == "tail":
            # _InitRDGSetting
            wrb(dev, 0x0524, 0xFF)              # REG_RD_CTRL
            wr(dev, 0x0544, 2, 0x0200)          # REG_RD_NAV_NXT
            wrb(dev, 0x0463, 0x05)              # REG_RD_RESP_PKT_TH
            # _InitAntenna_Selection (AntDivCfg != 0 path)
            wr(dev, 0x004C, 4, rd(dev, 0x004C, 4) | (1 << 23))   # REG_LEDCFG0
            wr(dev, 0x0878, 4, rd(dev, 0x0878, 4) | (1 << 13))   # rFPGA0_XAB_RFParameter
            # usb_AggSettingTxUpdate beacon block (AP mode)
            wr(dev, 0x0550, 2, 0x1010)          # REG_BCN_CTRL
            wr(dev, 0x0540, 2, 0x6404)          # REG_TBTT_PROHIBIT
            wrb(dev, 0x0558, 0x05)              # REG_DRVERLYINT
            wrb(dev, 0x0559, 0x02)              # REG_BCNDMATIM
            wr(dev, 0x0510, 2, 0x660F)          # REG_BCNTCFG
            print("  tail: RDG + antenna + BCN regs written")
            health(dev, "tail")

        elif stage == "psnap":
            # 上电后 EFUSE autoload 已把校准功率写进这些寄存器；BB 表会覆盖它们。
            regs = [0xE00, 0xE04, 0xE08, 0xE10, 0xE14, 0xE18, 0xE1C,
                    0x830, 0x834, 0x838, 0x83C, 0x848]
            vals = {("%03X" % r): rd(dev, r, 4) for r in regs}
            (tdir / "txpower.json").write_text(__import__("json").dumps(vals))
            print("  txpower snapshot: " + ", ".join("%s=0x%08X" % (k, v) for k, v in vals.items()))
            health(dev, "psnap")

        elif stage == "papply":
            import json
            vals = json.loads((tdir / "txpower.json").read_text())
            for k, v in vals.items():
                wr(dev, int(k, 16), 4, v)
            print("  txpower restored (%d regs)" % len(vals))
            health(dev, "papply")

        elif stage == "cal":
            import rf_rw
            # --- TX report + DMA tweaks from working driver's init tail ---
            wrb(dev, 0x0421, 0x0F)                   # FWHW_TXQ_CTRL+1 : enable TX report
            wr(dev, 0x04F0, 2, 0x3DF0)               # REG_TX_RPT_TIME
            wrb(dev, 0x04D3, 0x01)                   # EARLY_MODE_CONTROL+3
            wr(dev, 0x020C, 2, (rd(dev, 0x020C, 2) | (1 << 9)))   # DROP_DATA_EN
            wr(dev, 0x0420, 4, rd(dev, 0x0420, 4) | (1 << 12))    # ack for mgmt xmit
            wrb(dev, 0xFE58, 0x00)                   # REG_USB_HRPWM
            print("  tx-report/dma/usb regs done")

            # --- LC calibration (LCK): RF 0x18 bit15 pulse ---
            lc = rf_rw.rf_read(dev, 0x18)
            rf_rw.rf_write(dev, 0x18, lc | 0x8000)
            time.sleep(0.12)
            rf_rw.rf_write(dev, 0x18, lc)
            back = rf_rw.rf_read(dev, 0x18)
            print("  LCK done: 0x%05X -> 0x%05X" % (lc, back))

            # --- IQK request flag equivalent: nothing synchronous on 8188E ---
            health(dev, "cal")

        elif stage == "misc02":
            # --- _InitWMACSetting: RCR without AAP, MAR all-ones ---
            wr(dev, 0x0608, 4, 0x700060CE)
            wr(dev, 0x0620, 4, 0xFFFFFFFF)
            wr(dev, 0x0624, 4, 0xFFFFFFFF)
            # --- _InitAdaptiveCtrl: RRSR = CCK 1M only, SIFS, retry limit ---
            wr(dev, 0x0440, 4, 0x000FFFF1)
            wr(dev, 0x0428, 2, 0x100A)          # REG_SPEC_SIFS
            wr(dev, 0x042A, 2, 0x0707)          # REG_RL = _LRL(7)|_SRL(7)
            # --- _InitEDCA ---
            wr(dev, 0x063A, 2, 0x100A)          # REG_MAC_SPEC_SIFS
            wr(dev, 0x0514, 2, 0x100A)          # REG_SIFS_CTX
            wr(dev, 0x0516, 2, 0x100A)          # REG_SIFS_TRX
            wr(dev, 0x0500, 4, 0x002FA226)      # EDCA VO
            wr(dev, 0x0504, 4, 0x005EA324)      # EDCA VI
            wr(dev, 0x0508, 4, 0x005EA42B)      # EDCA BE
            wr(dev, 0x050C, 4, 0x0000A44F)      # EDCA BK
            # --- enable MACTXEN/MACRXEN ---
            wr(dev, REG_CR, 2, (rd(dev, REG_CR, 2) | 0x00C0))
            # --- no-link MACID ---
            wr(dev, 0x0484, 4, 0xFFFFFFFF)
            wr(dev, 0x0488, 4, 0xFFFFFFFF)
            print("  misc02 done: RCR/RRSR/SIFS/EDCA/RL/MACTXEN+MACRXEN")
            health(dev, "misc02")

        elif stage == "powercycle":
            # vendor card_disable_flow then card_enable_flow (USB entries only)
            def rmw(reg, msk, val):
                cur = rdb(dev, reg)
                wrb(dev, reg, (cur & ~msk) | (val & msk))

            # ACT -> CARDEMU
            rmw(0x001F, 0xFF, 0x00)          # RF off
            rmw(0x0023, 0x10, 0x10)
            rmw(0x0005, 0x02, 0x02)
            time.sleep(0.02)
            # CARDEMU -> CARDDIS
            rmw(0x0026, 0x80, 0x80)
            rmw(0x0005, 0x18, 0x08)
            rmw(0x0007, 0xFF, 0x00)
            rmw(0x0041, 0x10, 0x00)
            rmw(0xFE10, 0x10, 0x10)
            time.sleep(0.05)
            print("  powered down: SYS_ISO=0x%08X FUNC_EN=0x%04X"
                  % (rd(dev, 0x0000, 4), rd(dev, REG_SYS_FUNC_EN, 2)))
            # CARDDIS -> CARDEMU
            rmw(0x0005, 0x18, 0x00)
            time.sleep(0.02)
            # CARDEMU -> ACT
            time.sleep(0.01)
            rmw(0x0002, 0x03, 0x00)
            rmw(0x0026, 0x80, 0x80)
            rmw(0x0005, 0x80, 0x00)
            rmw(0x0005, 0x18, 0x00)
            rmw(0x0005, 0x01, 0x01)
            time.sleep(0.02)
            rmw(0x0023, 0x10, 0x00)
            time.sleep(0.02)
            print("  powered up  : SYS_ISO=0x%08X FUNC_EN=0x%04X SYS_CFG=0x%08X"
                  % (rd(dev, 0x0000, 4), rd(dev, REG_SYS_FUNC_EN, 2), rd(dev, REG_SYS_CFG, 4)))
            health(dev, "powercycle")

        elif stage == "rxdiag":
            # Hardware RX statistics (REG_RXERR_RPT): proves whether the PHY
            # detects any PPDU at all. All-zero over several seconds means the
            # analog front-end produces nothing -- not a filter/DMA problem.
            names = {0: "OFDM_PPDU", 1: "OFDM_FALSE_ALARM", 2: "OFDM_MPDU_OK",
                     3: "OFDM_MPDU_FAIL", 4: "CCK_PPDU", 5: "CCK_FALSE_ALARM",
                     6: "CCK_MPDU_OK", 7: "CCK_MPDU_FAIL", 8: "HT_PPDU",
                     9: "HT_FALSE_ALARM", 10: "HT_MPDU_TOTAL", 11: "HT_MPDU_OK",
                     12: "HT_MPDU_FAIL", 15: "RX_FULL_DROP"}
            for t in (0, 2, 4, 6, 8, 11, 15):
                wr(dev, 0x0664, 4, (t << 28) | (1 << 27))
                time.sleep(0.05)
                a = rd(dev, 0x0664, 4) & 0xFFFFF
                time.sleep(2.0)
                b = rd(dev, 0x0664, 4) & 0xFFFFF
                print("  %-16s %6d -> %6d  %s"
                      % (names[t], a, b, "+%d" % (b - a) if b != a else "flat"))
            health(dev, "rxdiag")

        elif stage == "rfpath":
            # phy_setrfpathswitch_8188e(main = true, is2t = false)
            #   LEDCFG2 |= BIT7
            #   SetBBReg(rFPGA0_XAB_RFParameter, BIT13, 1)
            #   SetBBReg(rFPGA0_XA_RFInterfaceOE, BIT8|BIT9, 0x2)  -> Main
            wrb(dev, 0x004E, rdb(dev, 0x004E) | 0x80)
            wr(dev, 0x0878, 4, rd(dev, 0x0878, 4) | 0x2000)
            wr(dev, 0x0860, 4, (rd(dev, 0x0860, 4) & ~0x300) | 0x200)
            print("  rf path -> Main: BB860=0x%08X BB878=0x%08X LEDCFG2=0x%02X"
                  % (rd(dev, 0x0860, 4), rd(dev, 0x0878, 4), rdb(dev, 0x004E)))
            health(dev, "rfpath")

        elif stage == "tx":
            wr(dev, REG_TXPAUSE, 2, 0x0000)
            bssid = bytes.fromhex("021122334455")
            f = bytearray(b"\x80\x00\x00\x00" + b"\xff" * 6 + bssid + bssid + b"\x00\x00")
            f += b"\x00" * 8 + struct.pack("<HH", 100, 0x0431)
            s = b"WifiIn-Test"
            f += bytes([0, len(s)]) + s + bytes([3, 1, ch])
            r = bytes([0x82, 0x84, 0x8B, 0x96])
            f += bytes([1, len(r)]) + r
            dsc = bytearray(32)
            struct.pack_into("<I", dsc, 0, (1 << 31) | (1 << 30) | (1 << 29) | (32 << 16) | len(f))
            struct.pack_into("<I", dsc, 4, 0x12 << 8)     # QSLT_MGNT
            struct.pack_into("<I", dsc, 12, 8 << 28)
            struct.pack_into("<I", dsc, 16, 0x180)
            cs = 0
            for i in range(16):
                cs ^= struct.unpack_from("<H", dsc, i * 2)[0]
            struct.pack_into("<I", dsc, 28, cs & 0xFFFF)
            raw = bytes(dsc) + bytes(f)
            ok = 0
            for i in range(10):
                n, e = bulk_out(dev, raw)
                if n is None:
                    print("  frame %d failed err=%s" % (i + 1, e))
                    break
                ok += 1
            print("  sent %d/10 frames" % ok)
            health(dev, "tx")

        else:
            print("[x] unknown stage %s" % stage)
            return 1
    except OSError as ex:
        print("[x] aborted: %s" % ex)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
