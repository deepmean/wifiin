#!/usr/bin/env python3
"""RTL8188EUS staged bring-up (Windows/WinUSB). ASCII only.

usage: phy_stage.py <stage> <tables_dir> [channel]
stages: probe poweron queues mac bb rf channel bbturnon bookkeep llt rxset
        misc02 tail papply cal rfpath tx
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

# ---------------------------------------------------------------------------
# MAC bookkeeping constants -- vendor truth, ref/rtl8188eus
# ---------------------------------------------------------------------------
# include/rtl8188e_hal.h:114,125,127 (CONFIG_USB_HCI)
RX_DMA_SIZE = 0x2800
RX_DMA_RESERVD_FW_FEATURE = 0x200
MAX_RX_DMA_BUFFER_SIZE = RX_DMA_SIZE - RX_DMA_RESERVD_FW_FEATURE
# _InitPageBoundary(): rxff_bndy = MAX_RX_DMA_BUFFER_SIZE - 1 -> REG_TRXFF_BNDY+2
RX_PAGE_BOUNDARY = MAX_RX_DMA_BUFFER_SIZE - 1                # 0x25FF

# include/rtl8188e_hal.h:136,143,152,156,157 (USB build, CONFIG_WOWLAN off)
TOTAL_PAGE_NUMBER = 0xB0 - 1                                 # 0xAF
BCNQ_PAGE_NUM = 0x08
WOWLAN_PAGE_NUM = 0x00
TX_TOTAL_PAGE_NUMBER = TOTAL_PAGE_NUMBER - BCNQ_PAGE_NUM - WOWLAN_PAGE_NUM
TX_PAGE_BOUNDARY = TX_TOTAL_PAGE_NUMBER + 1                  # 0xA8
TX_PAGE_BNDY = TX_PAGE_BOUNDARY                              # back-compat name

# include/hal_com_reg.h:1815  LAST_ENTRY_OF_TX_PKT_BUFFER_8188E
LLT_LAST_TX_ENTRY = 175

# _InitQueueReservedPage(), normal (wifi_spec = 0) branch:
# ref/rtl8188eu-classic/hal/usb_halinit.c:196-198, the same hard-coded page
# split the shipping Linux driver uses on this chip.  It is self-consistent
# with the vendor boundary: 13 + 142 + 13 = 168 = 0xA8 = TX_PAGE_BOUNDARY,
# so the TX/beacon page split used by InitLLTTable() matches RQPN exactly.
RQPN_HPQ_PAGES = 0x0D
RQPN_LPQ_PAGES = 0x00
RQPN_NPQ_PAGES = 0x0D
RQPN_PUBQ_PAGES = 0x8E
RQPN_VALUE = (RQPN_HPQ_PAGES | (RQPN_LPQ_PAGES << 8)
              | (RQPN_PUBQ_PAGES << 16) | (1 << 31))         # 0x808E000D

# _InitNormalChipTwoOutEpPriority(): this unit has 2 bulk OUT pipes
# (WinUsb_QueryPipe: 0x02 and 0x03), so OutEpQueueSel = TX_SELE_HQ|TX_SELE_NQ
# and OutEpNumber = 2.  With wifi_spec = 0: beQ = bkQ = QUEUE_NORMAL(2),
# viQ = voQ = mgtQ = hiQ = QUEUE_HIGH(3)  ->  REG_TRXDMA_CTRL = 0xFAF0.
TRXDMA_CTRL_MAPS = ((3 << 14) | (3 << 12) | (2 << 10) | (2 << 8)
                    | (3 << 6) | (3 << 4))                   # 0xFAF0

# _InitInterrupt(): hal_com_reg.h:1013,1016,1026,1027 / 1053-1056
HIMR_VALUE = (1 << 29) | (1 << 26) | (1 << 9) | (1 << 8)      # 0x24000300
HIMRE_VALUE = (1 << 11) | (1 << 10) | (1 << 9) | (1 << 8)     # 0x00000F00

# hal_com_reg.h:1329,1330,1333  _InitNetworkType()
MASK_NETTYPE = 0x30000
NETTYPE_LINK_AP = (0x2 & 0x3) << 16                          # 0x20000

# hal_com.h:333,335  InitBeaconParameters_8188e()
TBTT_PROHIBIT_SETUP_TIME = 0x04
TBTT_PROHIBIT_HOLD_TIME_STOP_BCN = 0x64
DRIVER_EARLY_INT_TIME = 0x05
BCN_DMA_ATIME_INT_TIME = 0x02

# hal_com_reg.h:1422  DROP_DATA_EN
DROP_DATA_EN = 1 << 9

# registers used by the bookkeeping block
REG_PBP = 0x0104
REG_TRXDMA_CTRL = 0x010C
REG_TRXFF_BNDY = 0x0114
REG_RQPN = 0x0200
REG_TXDMA_OFFSET_CHK = 0x020C
REG_RQPN_NPQ = 0x0214
REG_HWSEQ_CTRL = 0x0423
REG_BCNQ_BDNY = 0x0424
REG_MGQ_BDNY = 0x0425
REG_WMAC_LBK_BF_HD = 0x045D
REG_MACID_NO_LINK_0 = 0x0484
REG_MACID_NO_LINK_1 = 0x0488
REG_PKT_VO_VI_LIFE_TIME = 0x04C0
REG_PKT_BE_BK_LIFE_TIME = 0x04C2
REG_BAR_MODE_CTRL = 0x04CC
REG_BCNTCFG = 0x0510
REG_TBTT_PROHIBIT = 0x0540
REG_BCN_CTRL = 0x0550
REG_DRVERLYINT = 0x0558
REG_BCNDMATIM = 0x0559
REG_RX_DRVINFO_SZ = 0x060F
REG_HIMR = 0x00B0
REG_HISR = 0x00B4
REG_HIMRE = 0x00B8
REG_USB_SPECIAL_OPTION = 0xFE55
REG_TDECTRL = 0x0208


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
    """InitLLTTable(Adapter, txpktbuf_bndy)

    ref/rtl8188eus/hal/rtl8188e/rtl8188e_hal_init.c:2860-2900:
      for i in 0 .. bndy-2        : _LLTWrite(i, i+1)
      _LLTWrite(bndy-1, 0xFF)                      (end of the data ring)
      for i in bndy .. LAST-1     : _LLTWrite(i, i+1)   (beacon/loopback ring)
      _LLTWrite(LAST, bndy)                        (close the ring)
    LAST = LAST_ENTRY_OF_TX_PKT_BUFFER_8188E = 175, not 176 (hal_com_reg.h:1815).
    """
    for i in range(bndy - 1):
        if llt_write(dev, i, i + 1):
            return -1
    if llt_write(dev, bndy - 1, 0xFF):
        return -1
    for i in range(bndy, LLT_LAST_TX_ENTRY):
        if llt_write(dev, i, i + 1):
            return -1
    return llt_write(dev, LLT_LAST_TX_ENTRY, bndy)


def bookkeep(dev):
    """Vendor MAC bookkeeping block, in vendor order.

    Sources (ref/rtl8188eus):
      hal/rtl8188e/usb/usb_halinit.c:304 _InitQueueReservedPage
      hal/rtl8188e/usb/usb_halinit.c:527 _InitQueuePriority
      hal/rtl8188e/usb/usb_halinit.c:371 _InitPageBoundary
      hal/rtl8188e/rtl8188e_hal_init.c:3466 _InitTransferPageSize
      hal/rtl8188e/usb/usb_halinit.c:352 _InitTxBufferBoundary
      hal/rtl8188e/rtl8188e_hal_init.c:2860 InitLLTTable
      hal/rtl8188e/usb/usb_halinit.c:582 _InitDriverInfoSize
      hal/rtl8188e/usb/usb_halinit.c:258 _InitInterrupt
      hal/rtl8188e/usb/usb_halinit.c:566 _InitNetworkType
      hal/rtl8188e/usb/usb_halinit.c:686 _InitBeaconMaxError  (empty body)
      hal/rtl8188e/rtl8188e_hal_init.c:2585 InitBeaconParameters_8188e
      hal/rtl8188e/usb/usb_halinit.c:554 _InitHardwareDropIncorrectBulkOut
      hal/rtl8188e/usb/usb_halinit.c:1511 REG_MACID_NO_LINK_0/1
      hal/rtl8188e/usb/usb_halinit.c:1522/1523 PKT lifetime (TX_MCAST2UNI)
      hal/rtl8188e/usb/usb_halinit.c:1562 REG_BAR_MODE_CTRL
      hal/rtl8188e/usb/usb_halinit.c:1566 REG_HWSEQ_CTRL

    Prints one line per vendor function so a hardware log can be diffed
    against the vendor source.  Returns a list of (name, detail) skips.
    """
    skips = []

    # --- _InitQueueReservedPage -------------------------------------------
    wrb(dev, REG_RQPN_NPQ, RQPN_NPQ_PAGES)
    wr(dev, REG_RQPN, 4, RQPN_VALUE)
    print("  _InitQueueReservedPage  RQPN_NPQ=0x%02X RQPN=0x%08X "
          "(HPQ=%d LPQ=%d NPQ=%d PUBQ=%d)"
          % (RQPN_NPQ_PAGES, RQPN_VALUE, RQPN_HPQ_PAGES, RQPN_LPQ_PAGES,
             RQPN_NPQ_PAGES, RQPN_PUBQ_PAGES))

    # --- _InitQueuePriority (2 bulk OUT pipes, wifi_spec = 0) -------------
    cur = rd(dev, REG_TRXDMA_CTRL, 2)
    new = (cur & 0x7) | TRXDMA_CTRL_MAPS
    wr(dev, REG_TRXDMA_CTRL, 2, new)
    print("  _InitQueuePriority      TRXDMA_CTRL=0x%04X (was 0x%04X)"
          % (new, cur))

    # --- _InitPageBoundary ------------------------------------------------
    wr(dev, REG_TRXFF_BNDY + 2, 2, RX_PAGE_BOUNDARY)
    print("  _InitPageBoundary       0x%04X=0x%04X (RX end = 0x%X-1)"
          % (REG_TRXFF_BNDY + 2, RX_PAGE_BOUNDARY, MAX_RX_DMA_BUFFER_SIZE))

    # --- _InitTransferPageSize -------------------------------------------
    # _PSRX(PBP_128) | _PSTX(PBP_128) = 0x1 | 0x10
    wrb(dev, REG_PBP, 0x11)
    print("  _InitTransferPageSize   PBP=0x11 (RX/TX page = 128B)")

    # --- _InitTxBufferBoundary(TX_PAGE_BOUNDARY) ---------------------------
    for reg in (REG_BCNQ_BDNY, REG_MGQ_BDNY, REG_WMAC_LBK_BF_HD,
                REG_TRXFF_BNDY, REG_TDECTRL + 1):
        wrb(dev, reg, TX_PAGE_BOUNDARY)
    print("  _InitTxBufferBoundary   0x0424/0x0425/0x045D/0x0114/0x0209=0x%02X"
          % TX_PAGE_BOUNDARY)

    # --- InitLLTTable(TX_PAGE_BOUNDARY) -----------------------------------
    rc = init_llt(dev, TX_PAGE_BOUNDARY)
    print("  InitLLTTable(0x%02X)    %s (last entry %d)"
          % (TX_PAGE_BOUNDARY, "ok" if rc == 0 else "FAILED", LLT_LAST_TX_ENTRY))
    if rc != 0:
        skips.append(("InitLLTTable", "poll timeout"))

    # --- _InitDriverInfoSize(DRVINFO_SZ = 4) ------------------------------
    wrb(dev, REG_RX_DRVINFO_SZ, 4)
    print("  _InitDriverInfoSize     RX_DRVINFO_SZ=4")

    # --- _InitInterrupt ----------------------------------------------------
    wr(dev, REG_HISR, 4, 0xFFFFFFFF)         # write-1-to-clear
    wr(dev, REG_HIMR, 4, HIMR_VALUE)
    wr(dev, REG_HIMRE, 4, HIMRE_VALUE)
    # CONFIG_SUPPORT_USB_INT: high speed -> INT_BULK_SEL (BIT4), C2H on bulk EP
    wrb(dev, REG_USB_SPECIAL_OPTION,
        rdb(dev, REG_USB_SPECIAL_OPTION) | 0x10)
    print("  _InitInterrupt          HISR=FFFFFFFF HIMR=0x%08X HIMRE=0x%08X "
          "USB_SPECIAL_OPTION|=0x10" % (HIMR_VALUE, HIMRE_VALUE))

    # --- _InitNetworkType (NT_LINK_AP) ------------------------------------
    cur = rd(dev, REG_CR, 4)
    new = (cur & ~MASK_NETTYPE) | NETTYPE_LINK_AP
    wr(dev, REG_CR, 4, new)
    print("  _InitNetworkType        CR32=0x%08X -> 0x%08X (nettype=AP, "
          "0x0102=0x%02X)" % (cur, new, (new >> 16) & 0xFF))

    # --- InitBeaconParameters_8188e ---------------------------------------
    wr(dev, REG_BCN_CTRL, 2, 0x1010)
    wrb(dev, REG_TBTT_PROHIBIT, TBTT_PROHIBIT_SETUP_TIME)
    wrb(dev, REG_TBTT_PROHIBIT + 1, TBTT_PROHIBIT_HOLD_TIME_STOP_BCN & 0xFF)
    wrb(dev, REG_TBTT_PROHIBIT + 2,
        (rdb(dev, REG_TBTT_PROHIBIT + 2) & 0xF0)
        | (TBTT_PROHIBIT_HOLD_TIME_STOP_BCN >> 8))
    wrb(dev, REG_DRVERLYINT, DRIVER_EARLY_INT_TIME)
    wrb(dev, REG_BCNDMATIM, BCN_DMA_ATIME_INT_TIME)
    wr(dev, REG_BCNTCFG, 2, 0x660F)
    print("  _InitBeaconParameters   BCN_CTRL=0x1010 TBTT_PROHIBIT=0x%02X/0x%02X "
          "DRVERLYINT=%d BCNDMATIM=%d BCNTCFG=0x660F"
          % (TBTT_PROHIBIT_SETUP_TIME, TBTT_PROHIBIT_HOLD_TIME_STOP_BCN,
             DRIVER_EARLY_INT_TIME, BCN_DMA_ATIME_INT_TIME))

    # --- _InitBeaconMaxError(Adapter, _TRUE): empty body in the vendor tree,
    #     it has no register access at all.
    skips.append(("_InitBeaconMaxError",
                  "vendor body is empty (usb_halinit.c:686-692), no register"))

    # --- _InitHardwareDropIncorrectBulkOut --------------------------------
    wr(dev, REG_TXDMA_OFFSET_CHK, 4, rd(dev, REG_TXDMA_OFFSET_CHK, 4) | DROP_DATA_EN)
    print("  _InitHardwareDropIncorrectBulkOut  0x020C |= BIT9")

    # --- REG_MACID_NO_LINK_0/1 --------------------------------------------
    wr(dev, REG_MACID_NO_LINK_0, 4, 0xFFFFFFFF)
    wr(dev, REG_MACID_NO_LINK_1, 4, 0xFFFFFFFF)
    print("  REG_MACID_NO_LINK_0/1   0x0484/0x0488=0xFFFFFFFF")

    # --- CONFIG_TX_MCAST2UNI: packet lifetime 0x0400 (unit 256us) ---------
    wr(dev, REG_PKT_VO_VI_LIFE_TIME, 2, 0x0400)
    wr(dev, REG_PKT_BE_BK_LIFE_TIME, 2, 0x0400)
    print("  PKT_VO_VI/BE_BK_LIFE   0x04C0/0x04C2=0x0400")

    # --- Disable BAR + enable HW sequence number --------------------------
    wr(dev, REG_BAR_MODE_CTRL, 4, 0x0201FFFF)
    wrb(dev, REG_HWSEQ_CTRL, 0xFF)
    print("  BAR_MODE_CTRL/HWSEQ_CTRL  0x04CC=0x0201FFFF 0x0423=0xFF")

    return skips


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
            # _InitQueueReservedPage / _InitQueuePriority / _InitPageBoundary /
            # _InitTransferPageSize, the pre-firmware half of the vendor order
            # (usb_halinit.c:1362-1365).  The post-firmware re-apply with the
            # same values is the "bookkeep" stage.
            wrb(dev, REG_RQPN_NPQ, RQPN_NPQ_PAGES)
            wr(dev, REG_RQPN, 4, RQPN_VALUE)
            wr(dev, REG_TRXDMA_CTRL, 2,
               (rd(dev, REG_TRXDMA_CTRL, 2) & 7) | TRXDMA_CTRL_MAPS)
            wr(dev, REG_TRXFF_BNDY + 2, 2, RX_PAGE_BOUNDARY)
            wrb(dev, REG_PBP, 0x11)             # _PSRX(PBP_128)|_PSTX(PBP_128)
            for r in (REG_BCNQ_BDNY, REG_MGQ_BDNY, REG_WMAC_LBK_BF_HD,
                      REG_TRXFF_BNDY):
                wrb(dev, r, TX_PAGE_BOUNDARY)
            wrb(dev, REG_TDECTRL + 1, TX_PAGE_BOUNDARY)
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

        elif stage == "bbturnon":
            # _BBTurnOnBlock (usb_halinit.c:1038-1049): "Set CCK and OFDM Block ON"
            #   phy_set_bb_reg(rFPGA0_RFMOD(0x800), bCCKEn(0x1000000), 1)
            #   phy_set_bb_reg(rFPGA0_RFMOD(0x800), bOFDMEn(0x2000000), 1)
            # tables/bb_phy.bin leaves 0x800 = 0x80040000 (both bits clear), so
            # without this stage the CCK/OFDM engines stay off: zero PPDU and no
            # radiation even though the whole digital chain is correct.
            cur = rd(dev, 0x800, 4)
            wr(dev, 0x800, 4, cur | 0x1000000 | 0x2000000)
            now = rd(dev, 0x800, 4)
            print("  rFPGA0_RFMOD=0x%08X bCCKEn=%d bOFDMEn=%d"
                  % (now, (now >> 24) & 1, (now >> 25) & 1))
            health(dev, "bbturnon")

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
            wr(dev, 0x0608, 4, 0x7000600F)                 # vendor ReceiveConfig, CBSSID_* cleared for monitor
            # USB RX DMA aggregation (working driver: USB_RX_AGG_DMA)
            wrb(dev, 0x010C, rdb(dev, 0x010C) | 0x04)      # RXDMA_AGG_EN = BIT2
            wrb(dev, 0xFE55, rdb(dev, 0xFE55) & ~0x08)     # USB_AGG_EN off
            wrb(dev, 0x0280, 48)                           # UsbRxAggPageCount
            wrb(dev, 0x0281, 0x04)                         # UsbRxAggPageTimeout
            print("  rxset done")
            health(dev, "rxset")

        elif stage == "bookkeep":
            for name, why in bookkeep(dev):
                print("  [skip] %-28s %s" % (name, why))
            health(dev, "bookkeep")

        elif stage == "llt":
            # standalone use only; the chain runs InitLLTTable inside
            # "bookkeep" so that it happens after _InitTxBufferBoundary.
            rc = init_llt(dev, TX_PAGE_BOUNDARY)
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
            # After power-on the EFUSE autoload has already put the calibrated
            # TX power into these registers; the BB tables overwrite them, so
            # snapshot them here and restore them in the "papply" stage.
            regs = [0xE00, 0xE04, 0xE08, 0xE10, 0xE14, 0xE18, 0xE1C,
                    0x830, 0x834, 0x838, 0x83C, 0x848]
            vals = {("%03X" % r): rd(dev, r, 4) for r in regs}
            (tdir / "txpower.json").write_text(__import__("json").dumps(vals))
            # binary twin for the C implementation: 8-byte (addr, value) pairs,
            # same layout as the other tables, replayed by rtl_restore_txpower()
            with open(tdir / "txpower.bin", "wb") as fh:
                for r in regs:
                    fh.write(struct.pack("<2I", r, vals["%03X" % r]))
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
            # --- _InitWMACSetting, monitor variant ---
            # The vendor value 0x700060CE has RCR_CBSSID_BCN (BIT7) and
            # RCR_CBSSID_DATA (BIT6) set: the MAC then drops every beacon and
            # probe response whose BSSID does not match a configured one --
            # i.e. all of them, because we never join a BSS. Clearing those
            # two bits is what finally makes real 802.11 frames reach DMA
            # (measured: 524 beacons + 132 probe requests in 15 s on ch1).
            # AAP (BIT0) is kept so unicast traffic between other stations
            # (the WPA handshake we want to capture) is seen as well.
            wr(dev, 0x0608, 4, 0x7000600F)
            wr(dev, 0x0620, 4, 0xFFFFFFFF)
            wr(dev, 0x0624, 4, 0xFFFFFFFF)
            # --- _InitAdaptiveCtrl: RRSR = CCK 1M only, SIFS, retry limit ---
            wr(dev, 0x0440, 4, 0x000FFFF1)
            wr(dev, 0x0428, 2, 0x100A)          # REG_SPEC_SIFS
            # REG_RL = _LRL(RL_VAL_STA)|_SRL(RL_VAL_STA), RL_VAL_STA = 0x30
            # (hal_com_reg.h:1491) -> 0x3030, not 0x0707
            wr(dev, 0x042A, 2, 0x3030)
            # --- _InitEDCA ---
            wr(dev, 0x063A, 2, 0x100A)          # REG_MAC_SPEC_SIFS
            wr(dev, 0x0514, 2, 0x100A)          # REG_SIFS_CTX
            wr(dev, 0x0516, 2, 0x100A)          # REG_SIFS_TRX
            wr(dev, 0x0500, 4, 0x002FA226)      # EDCA VO
            wr(dev, 0x0504, 4, 0x005EA324)      # EDCA VI
            wr(dev, 0x0508, 4, 0x005EA42B)      # EDCA BE
            wr(dev, 0x050C, 4, 0x0000A44F)      # EDCA BK
            # --- enable MACTXEN/MACRXEN ---
            # vendor: value16 = read16(REG_CR) | (MACTXEN|MACRXEN); then
            # rtw_write8(REG_CR, value16) -- an 8-bit store, so the write is
            # w1 at 0x0100 (usb_halinit.c:1458-1460).
            wrb(dev, REG_CR, rdb(dev, REG_CR) | 0x00C0)
            # REG_MACID_NO_LINK_0/1 moved to the "bookkeep" stage (vendor
            # writes them after _InitHardwareDropIncorrectBulkOut).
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
