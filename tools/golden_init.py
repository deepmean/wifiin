#!/usr/bin/env python3
"""Vendor golden init sequence for RTL8188EUS, extracted from the Realtek
reference driver (aircrack-ng rtl8188eus) as data.

Source of truth: rtl8188eu_hal_init() in
ref/rtl8188eus/hal/rtl8188e/usb/usb_halinit.c (starts line 1215).
Every entry below carries a real file:line from that tree; nothing was
invented.  Addresses were resolved from include/hal_com_reg.h,
include/rtl8188e_spec.h and include/Hal8188EPhyReg.h.

Entry schema (module-level list GOLDEN):

    stage    vendor function name (see STAGE_ORDER)
    kind     "write"  absolute write of val at reg/width
             "rmw"    read-modify-write; (written & mask) must equal (val & mask)
             "poll"   a read whose value is checked
             "table"  a block replayed from a register table (not enumerated)
             "delay"  a sleep (none occur in this init path)
    reg      register address, or None for "table" ops
    width    access width in bytes (1, 2 or 4)
    mask     bit mask compared for "rmw"/"poll", else None
    val      value written / polled for, or None when the vendor value is
             computed at runtime (then only presence + width are checked)
    required True for unconditional vendor ops, False for ops the vendor
             performs only under a condition (the condition is in "note")
    src      "file:line" in the reference tree
    note     short ASCII note

"table" ops carry two extra keys used by tools/seq_diff.py:

    range       [lo, hi] register window the table writes into, or
    ranges      [[lo, hi], ...] when the table spans several windows
    stage_hint  trace stage name the table replay is expected in (optional)

ASCII only.
"""

REF = "ref/rtl8188eus/"


def _op(stage, kind, reg, width, mask=None, val=None, required=True,
        src="", note="", **extra):
    d = {"stage": stage, "kind": kind, "reg": reg, "width": width,
         "mask": mask, "val": val, "required": required,
         "src": REF + src, "note": note}
    d.update(extra)
    return d


# Vendor stage order, exactly as rtl8188eu_hal_init() calls the helpers
# (usb_halinit.c:1334-1633).  Stages with no register access of their own
# (_InitRFType, _InitBeaconMaxError, _InitHWLed) are listed here but carry
# no GOLDEN entries.
STAGE_ORDER = [
    "_InitPowerOn_8188EU",
    "_InitRFType",
    "_InitQueueReservedPage",
    "_InitQueuePriority",
    "_InitPageBoundary",
    "_InitTransferPageSize",
    "rtl8188e_FirmwareDownload",
    "PHY_MACConfig8188E",
    "PHY_BBConfig8188E",
    "PHY_RFConfig8188E",
    "rtl8188e_iol_efuse_patch",
    "_InitTxBufferBoundary",
    "InitLLTTable",
    "_InitDriverInfoSize",
    "_InitInterrupt",
    "_InitNetworkType",
    "_InitWMACSetting",
    "_InitAdaptiveCtrl",
    "_InitEDCA",
    "_InitRetryFunction",
    "InitUsbAggregationSetting",
    "InitBeaconParameters_8188e",
    "_InitBeaconMaxError",
    "_InitHardwareDropIncorrectBulkOut",
    "_InitRDGSetting",
    "_BBTurnOnBlock",
    "invalidate_cam_all",
    "PHY_SetTxPowerLevel8188E",
    "_InitAntenna_Selection",
    "PHY_SetRFEReg_8188E",
    "rtl8188eu_hal_init",
]

# Inline code that lives directly in rtl8188eu_hal_init() (not in a helper)
# is filed under the stage name "rtl8188eu_hal_init".

GOLDEN = [

    # ---------------------------------------------------------------
    # 1. _InitPowerOn_8188EU  (hal_power_on, usb_halinit.c:2364 / :1334)
    # ---------------------------------------------------------------
    # Rtl8188E_NIC_PWR_ON_FLOW, include/Hal8188EPwrSeq.h:56-66.  The parser
    # (hal/HalPwrSeqCmd.c:97-103) does an 8-bit read-modify-write at the byte
    # offset, so these are byte-wide rmw/poll ops.
    _op("_InitPowerOn_8188EU", "poll", 0x0006, 1, mask=0x02, val=0x02,
        src="include/Hal8188EPwrSeq.h:59",
        note="wait till REG_APS_FSMCO 0x04[17]=1 (power ready)"),
    _op("_InitPowerOn_8188EU", "rmw", 0x0002, 1, mask=0x03, val=0x00,
        src="include/Hal8188EPwrSeq.h:60",
        note="REG_SYS_FUNC_EN[1:0]=0 reset BB"),
    _op("_InitPowerOn_8188EU", "rmw", 0x0026, 1, mask=0x80, val=0x80,
        src="include/Hal8188EPwrSeq.h:61",
        note="REG_AFE_XTAL_CTRL+2 bit7 = 0x24[23] schmitt trigger"),
    _op("_InitPowerOn_8188EU", "rmw", 0x0005, 1, mask=0x80, val=0x00,
        src="include/Hal8188EPwrSeq.h:62",
        note="REG_APS_FSMCO 0x04[15]=0 disable HWPDN"),
    _op("_InitPowerOn_8188EU", "rmw", 0x0005, 1, mask=0x18, val=0x00,
        src="include/Hal8188EPwrSeq.h:63",
        note="REG_APS_FSMCO 0x04[12:11]=0 disable WL suspend"),
    _op("_InitPowerOn_8188EU", "rmw", 0x0005, 1, mask=0x01, val=0x01,
        src="include/Hal8188EPwrSeq.h:64",
        note="REG_APS_FSMCO 0x04[8]=1"),
    _op("_InitPowerOn_8188EU", "poll", 0x0005, 1, mask=0x01, val=0x00,
        src="include/Hal8188EPwrSeq.h:65",
        note="wait till REG_APS_FSMCO 0x04[8]=0"),
    _op("_InitPowerOn_8188EU", "rmw", 0x0023, 1, mask=0x10, val=0x00,
        src="include/Hal8188EPwrSeq.h:66",
        note="REG_LDOA15_CTRL+3 bit4=0 LDO normal mode"),
    _op("_InitPowerOn_8188EU", "write", 0x0100, 2, val=0x0000,
        src="hal/rtl8188e/usb/usb_halinit.c:142",
        note="REG_CR=0 before enabling DMA blocks"),
    _op("_InitPowerOn_8188EU", "rmw", 0x0100, 2, mask=0x063F, val=0x063F,
        src="hal/rtl8188e/usb/usb_halinit.c:146",
        note="REG_CR |= HCI_TXDMA|HCI_RXDMA|TXDMA|RXDMA|PROTOCOL|SCHEDULE|ENSEC|CALTMR (0x63F)"),

    # ---------------------------------------------------------------
    # 2. _InitRFType: sets pHalData->rf_chip only, no register access.
    # ---------------------------------------------------------------

    # ---------------------------------------------------------------
    # 3. _InitQueueReservedPage  (usb_halinit.c:304, called :1362)
    # ---------------------------------------------------------------
    _op("_InitQueueReservedPage", "write", 0x0214, 1, val=None,
        src="hal/rtl8188e/usb/usb_halinit.c:342",
        note="REG_RQPN_NPQ=_NPQ(numNQ); numNQ from OutEpQueueSel/wifi_spec (runtime)"),
    _op("_InitQueueReservedPage", "write", 0x0200, 4, val=None,
        src="hal/rtl8188e/usb/usb_halinit.c:348",
        note="REG_RQPN=_HPQ|_LPQ|_PUBQ|LD_RQPN (runtime, depends on OUT EP count)"),

    # ---------------------------------------------------------------
    # 4. _InitQueuePriority  (usb_halinit.c:527, called :1363)
    # ---------------------------------------------------------------
    _op("_InitQueuePriority", "rmw", 0x010C, 2, mask=0xFFF8, val=None,
        src="hal/rtl8188e/usb/usb_halinit.c:406",
        note="REG_TRXDMA_CTRL queue map via _InitNormalChipRegPriority; bits depend on OutEpNumber"),

    # ---------------------------------------------------------------
    # 5. _InitPageBoundary  (usb_halinit.c:371, called :1364)
    # ---------------------------------------------------------------
    _op("_InitPageBoundary", "write", 0x0116, 2, val=0x25FF,
        src="hal/rtl8188e/usb/usb_halinit.c:391",
        note="REG_TRXFF_BNDY+2 = MAX_RX_DMA_BUFFER_SIZE_88E-1 = 0x2800-0x200-1"),

    # ---------------------------------------------------------------
    # 6. _InitTransferPageSize  (rtl8188e_hal_init.c:3466, called :1365)
    # ---------------------------------------------------------------
    _op("_InitTransferPageSize", "write", 0x0104, 1, val=0x11,
        src="hal/rtl8188e/rtl8188e_hal_init.c:3472",
        note="REG_PBP = _PSRX(PBP_128)|_PSTX(PBP_128) = 0x01|0x10"),

    # ---------------------------------------------------------------
    # 7. rtl8188e_FirmwareDownload  (rtl8188e_hal_init.c:859, called :1375)
    # ---------------------------------------------------------------
    _op("rtl8188e_FirmwareDownload", "poll", 0x0080, 1, mask=0x80, val=0x80,
        required=False, src="hal/rtl8188e/rtl8188e_hal_init.c:990",
        note="only when 8051 already runs RAM code (RAM_DL_SEL set)"),
    _op("rtl8188e_FirmwareDownload", "write", 0x0080, 1, val=0x00,
        required=False, src="hal/rtl8188e/rtl8188e_hal_init.c:991",
        note="only when RAM_DL_SEL set: clear REG_MCUFWDL then reset 8051"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x001C, 1, mask=0x02, val=0x00,
        required=False, src="hal/rtl8188e/rtl8188e_hal_init.c:750",
        note="_8051Reset88E (only when RAM_DL_SEL set): REG_RSV_CTRL clear BIT1"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x001D, 1, mask=0x08, val=0x00,
        required=False, src="hal/rtl8188e/rtl8188e_hal_init.c:753",
        note="_8051Reset88E (only when RAM_DL_SEL set): REG_RSV_CTRL+1 clear BIT3"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x0003, 1, mask=0x04, val=0x00,
        required=False, src="hal/rtl8188e/rtl8188e_hal_init.c:770",
        note="_8051Reset88E (only when RAM_DL_SEL set): REG_SYS_FUNC_EN+1 clear FEN_CPUEN"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x001C, 1, mask=0x02, val=0x00,
        required=False, src="hal/rtl8188e/rtl8188e_hal_init.c:756",
        note="_8051Reset88E (only when RAM_DL_SEL set): REG_RSV_CTRL clear BIT1 again"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x001D, 1, mask=0x08, val=0x08,
        required=False, src="hal/rtl8188e/rtl8188e_hal_init.c:759",
        note="_8051Reset88E (only when RAM_DL_SEL set): REG_RSV_CTRL+1 set BIT3"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x0003, 1, mask=0x04, val=0x04,
        required=False, src="hal/rtl8188e/rtl8188e_hal_init.c:772",
        note="_8051Reset88E (only when RAM_DL_SEL set): release 8051 (FEN_CPUEN)"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x0080, 1, mask=0x01, val=0x01,
        src="hal/rtl8188e/rtl8188e_hal_init.c:549",
        note="_FWDownloadEnable(TRUE): REG_MCUFWDL |= MCUFWDL_EN"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x0082, 1, mask=0x08, val=0x00,
        src="hal/rtl8188e/rtl8188e_hal_init.c:553",
        note="_FWDownloadEnable(TRUE): REG_MCUFWDL+2 clear BIT3"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x0080, 1, mask=0x04, val=0x04,
        src="hal/rtl8188e/rtl8188e_hal_init.c:1000",
        note="reset FWDL checksum report (FWDL_ChkSum_rpt) before each attempt"),
    _op("rtl8188e_FirmwareDownload", "table", None, 1,
        src="hal/rtl8188e/rtl8188e_hal_init.c:676",
        note="_PageWrite page select: REG_MCUFWDL+2 bits[2:0]=page, once per 4 KiB page",
        range=[0x0082, 0x0082], stage_hint="fw"),
    _op("rtl8188e_FirmwareDownload", "table", None, 4,
        src="hal/rtl8188e/rtl8188e_hal_init.c:598",
        note="firmware payload blocks into FW_8188E_START_ADDRESS window (196-byte USB blocks)",
        range=[0x1000, 0x1FFF], stage_hint="fw"),
    _op("rtl8188e_FirmwareDownload", "poll", 0x0080, 4, mask=0x04, val=0x04,
        src="hal/rtl8188e/rtl8188e_hal_init.c:787",
        note="polling_fwdl_chksum: wait FWDL_ChkSum_rpt (BIT2)"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x0080, 1, mask=0x01, val=0x00,
        src="hal/rtl8188e/rtl8188e_hal_init.c:558",
        note="_FWDownloadEnable(FALSE): clear MCUFWDL_EN"),
    _op("rtl8188e_FirmwareDownload", "write", 0x0081, 1, val=0x00,
        src="hal/rtl8188e/rtl8188e_hal_init.c:561",
        note="_FWDownloadEnable(FALSE): REG_WOL_EVENT=0"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x0080, 4, mask=0x42, val=0x02,
        src="hal/rtl8188e/rtl8188e_hal_init.c:818",
        note="_FWFreeToGo: (v|MCUFWDL_RDY)&~WINTINI_RDY"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x001C, 1, mask=0x02, val=0x00,
        src="hal/rtl8188e/rtl8188e_hal_init.c:750",
        note="_8051Reset88E from _FWFreeToGo: REG_RSV_CTRL clear BIT1"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x001D, 1, mask=0x08, val=0x00,
        src="hal/rtl8188e/rtl8188e_hal_init.c:753",
        note="_8051Reset88E from _FWFreeToGo: REG_RSV_CTRL+1 clear BIT3"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x0003, 1, mask=0x04, val=0x00,
        src="hal/rtl8188e/rtl8188e_hal_init.c:770",
        note="_8051Reset88E from _FWFreeToGo: hold 8051 in reset (FEN_CPUEN=0)"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x001C, 1, mask=0x02, val=0x00,
        src="hal/rtl8188e/rtl8188e_hal_init.c:756",
        note="_8051Reset88E from _FWFreeToGo: REG_RSV_CTRL clear BIT1 again"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x001D, 1, mask=0x08, val=0x08,
        src="hal/rtl8188e/rtl8188e_hal_init.c:759",
        note="_8051Reset88E from _FWFreeToGo: REG_RSV_CTRL+1 set BIT3"),
    _op("rtl8188e_FirmwareDownload", "rmw", 0x0003, 1, mask=0x04, val=0x04,
        src="hal/rtl8188e/rtl8188e_hal_init.c:772",
        note="_8051Reset88E from _FWFreeToGo: release 8051 (FEN_CPUEN=1)"),
    _op("rtl8188e_FirmwareDownload", "poll", 0x0080, 4, mask=0x40, val=0x40,
        src="hal/rtl8188e/rtl8188e_hal_init.c:825",
        note="_FWFreeToGo: wait WINTINI_RDY (BIT6)"),
    _op("rtl8188e_FirmwareDownload", "write", 0x01CC, 1, val=0x0F,
        src="hal/rtl8188e/rtl8188e_hal_init.c:1043",
        note="rtl8188e_InitializeFirmwareVars: REG_HMETFR=0x0f (H2C init)"),

    # ---------------------------------------------------------------
    # 8. PHY_MACConfig8188E  (rtl8188e_phycfg.c:758, called :1393)
    # ---------------------------------------------------------------
    _op("PHY_MACConfig8188E", "table", None, 1,
        src="hal/phydm/rtl8188e/halhwimg8188e_mac.c:117",
        note="array_mp_8188e_mac_reg: 96 byte writes (odm_config_mac_8188e, phydm_regconfig8188e.c:107)",
        range=[0x026, 0x70B], stage_hint="mac"),
    _op("PHY_MACConfig8188E", "write", 0x04CA, 2, val=0x0707,
        src="hal/rtl8188e/rtl8188e_phycfg.c:784",
        note="REG_MAX_AGGR_NUM = MAX_AGGR_NUM<<8 | MAX_AGGR_NUM (0x07)"),

    # ---------------------------------------------------------------
    # 9. PHY_BBConfig8188E  (rtl8188e_phycfg.c:964, called :1405)
    # ---------------------------------------------------------------
    _op("PHY_BBConfig8188E", "rmw", 0x0002, 2, mask=0x2003, val=0x2003,
        src="hal/rtl8188e/rtl8188e_phycfg.c:979",
        note="REG_SYS_FUNC_EN |= BIT13|BIT0|BIT1 (enable BB and RF)"),
    _op("PHY_BBConfig8188E", "write", 0x001F, 1, val=0x07,
        src="hal/rtl8188e/rtl8188e_phycfg.c:985",
        note="REG_RF_CTRL = RF_EN|RF_RSTB|RF_SDMRSTB"),
    _op("PHY_BBConfig8188E", "write", 0x0002, 1, val=0x17,
        src="hal/rtl8188e/rtl8188e_phycfg.c:988",
        note="REG_SYS_FUNC_EN = FEN_USBA|FEN_USBD|FEN_BB_GLB_RSTn|FEN_BBRSTB (USB build)"),
    _op("PHY_BBConfig8188E", "table", None, 4,
        src="hal/phydm/rtl8188e/halhwimg8188e_bb.c:1115",
        note="array_mp_8188e_phy_reg: 361 BB RMW entries (odm_config_bb_phy_8188e, phydm_regconfig8188e.c:212)",
        range=[0x800, 0xF4C], stage_hint="bb"),
    _op("PHY_BBConfig8188E", "table", None, 4,
        src="hal/phydm/rtl8188e/halhwimg8188e_bb.c:117",
        note="array_mp_8188e_agc_tab: 867 BB RMW entries (odm_config_bb_agc_8188e, phydm_regconfig8188e.c:119)",
        range=[0xC50, 0xC78], stage_hint="bb"),
    _op("PHY_BBConfig8188E", "rmw", 0x0024, 4, mask=0x007FF800, val=None,
        src="hal/hal_com.c:12166",
        note="hal_set_crystal_cap (rtl8188e_phycfg.c:1023): REG_AFE_XTAL_CTRL, value from EFUSE crystal_cap"),

    # ---------------------------------------------------------------
    # 10. PHY_RFConfig8188E  (rtl8188e_phycfg.c:1031, called :1415)
    #     -> PHY_RF6052_Config8188E (rtl8188e_rf6052.c:285)
    #     -> phy_RF6052_Config_ParaFile
    # ---------------------------------------------------------------
    _op("PHY_RFConfig8188E", "poll", 0x870, 4, mask=0x10, val=None,
        src="hal/rtl8188e/rtl8188e_rf6052.c:183",
        note="save RF_ENV state of rFPGA0_XAB_RFInterfaceSW (path A)"),
    _op("PHY_RFConfig8188E", "rmw", 0x860, 4, mask=0x100000, val=0x100000,
        src="hal/rtl8188e/rtl8188e_rf6052.c:195",
        note="rfintfe (rFPGA0_XA_RFInterfaceOE) bRFSI_RFENV<<16 = 1, enable RF_ENV"),
    _op("PHY_RFConfig8188E", "rmw", 0x860, 4, mask=0x10, val=0x10,
        src="hal/rtl8188e/rtl8188e_rf6052.c:199",
        note="rfintfo (rFPGA0_XA_RFInterfaceOE) bRFSI_RFENV = 1, RF_ENV output high"),
    _op("PHY_RFConfig8188E", "rmw", 0x824, 4, mask=0x400, val=0x00000000,
        src="hal/rtl8188e/rtl8188e_rf6052.c:203",
        note="rFPGA0_XA_HSSIParameter2 b3WireAddressLength = 0"),
    _op("PHY_RFConfig8188E", "rmw", 0x824, 4, mask=0x800, val=0x00000000,
        src="hal/rtl8188e/rtl8188e_rf6052.c:206",
        note="rFPGA0_XA_HSSIParameter2 b3WireDataLength = 0"),
    _op("PHY_RFConfig8188E", "table", None, 4,
        src="hal/phydm/rtl8188e/halhwimg8188e_rf.c:117",
        note="array_mp_8188e_radioa: 452 RF entries via odm_set_rf_reg (phydm_regconfig8188e.c:61), 3-wire on 0x840",
        range=[0x840, 0x8A4], stage_hint="rf"),
    _op("PHY_RFConfig8188E", "rmw", 0x870, 4, mask=0x10, val=None,
        src="hal/rtl8188e/rtl8188e_rf6052.c:246",
        note="restore RF_ENV control type (saved value)"),

    # ---------------------------------------------------------------
    # 11. rtl8188e_iol_efuse_patch  (rtl8188e_hal_init.c:419, called :1424)
    #     IOL offload path, only when registrypriv.fw_iol enables it.
    # ---------------------------------------------------------------
    _op("rtl8188e_iol_efuse_patch", "rmw", 0x00F0, 1, mask=0x80, val=0x80,
        required=False, src="hal/rtl8188e/rtl8188e_hal_init.c:34",
        note="only when rtw_IOL_applied() (registry fw_iol): REG_SYS_CFG |= SW_OFFLOAD_EN"),
    _op("rtl8188e_iol_efuse_patch", "rmw", 0x0088, 1, mask=0x0F, val=None,
        required=False, src="hal/rtl8188e/rtl8188e_hal_init.c:60",
        note="only when rtw_IOL_applied(): REG_HMEBOX_E0 |= IOL command id, then poll"),

    # ---------------------------------------------------------------
    # 12. _InitTxBufferBoundary  (usb_halinit.c:352, called :1431)
    #     txpktbuf_bndy = TX_PAGE_BOUNDARY_88E = 0xAF-0x08+1 = 0xA8
    # ---------------------------------------------------------------
    _op("_InitTxBufferBoundary", "write", 0x0424, 1, val=0xA8,
        src="hal/rtl8188e/usb/usb_halinit.c:362",
        note="REG_BCNQ_BDNY = txpktbuf_bndy (TX_PAGE_BOUNDARY_88E = 0xA8)"),
    _op("_InitTxBufferBoundary", "write", 0x0425, 1, val=0xA8,
        src="hal/rtl8188e/usb/usb_halinit.c:363",
        note="REG_MGQ_BDNY = txpktbuf_bndy"),
    _op("_InitTxBufferBoundary", "write", 0x045D, 1, val=0xA8,
        src="hal/rtl8188e/usb/usb_halinit.c:364",
        note="REG_WMAC_LBK_BF_HD = txpktbuf_bndy"),
    _op("_InitTxBufferBoundary", "write", 0x0114, 1, val=0xA8,
        src="hal/rtl8188e/usb/usb_halinit.c:365",
        note="REG_TRXFF_BNDY = txpktbuf_bndy"),
    _op("_InitTxBufferBoundary", "write", 0x0209, 1, val=0xA8,
        src="hal/rtl8188e/usb/usb_halinit.c:366",
        note="REG_TDECTRL+1 = txpktbuf_bndy"),

    # ---------------------------------------------------------------
    # 13. InitLLTTable  (rtl8188e_hal_init.c:2860, called :1434)
    # ---------------------------------------------------------------
    _op("InitLLTTable", "table", None, 4,
        src="hal/rtl8188e/rtl8188e_hal_init.c:2821",
        note="_LLTWrite: REG_LLT_INIT = addr<<8|data|op(1)<<30, one write per LLT entry",
        range=[0x01E0, 0x01E0], stage_hint="llt"),
    _op("InitLLTTable", "poll", 0x01E0, 4, mask=0xC0000000, val=0x00000000,
        src="hal/rtl8188e/rtl8188e_hal_init.c:2825",
        note="poll _LLT_OP_VALUE == _LLT_NO_ACTIVE after every LLT entry"),

    # ---------------------------------------------------------------
    # 14. _InitDriverInfoSize  (usb_halinit.c:582, called :1441)
    # ---------------------------------------------------------------
    _op("_InitDriverInfoSize", "write", 0x060F, 1, val=0x04,
        src="hal/rtl8188e/usb/usb_halinit.c:587",
        note="REG_RX_DRVINFO_SZ = DRVINFO_SZ (4)"),

    # ---------------------------------------------------------------
    # 15. _InitInterrupt  (usb_halinit.c:257, called :1443)
    # ---------------------------------------------------------------
    _op("_InitInterrupt", "write", 0x00B4, 4, val=0xFFFFFFFF,
        src="hal/rtl8188e/usb/usb_halinit.c:271",
        note="REG_HISR_88E write-one-to-clear"),
    _op("_InitInterrupt", "write", 0x00B0, 4, val=0x24000300,
        src="hal/rtl8188e/usb/usb_halinit.c:274",
        note="REG_HIMR_88E = IMR_PSTIMEOUT|BIT26 TBDER|IMR_CPWM2|IMR_CPWM"),
    _op("_InitInterrupt", "write", 0x00B8, 4, val=0x00000F00,
        src="hal/rtl8188e/usb/usb_halinit.c:278",
        note="REG_HIMRE_88E = IMR_TXERR|IMR_RXERR|IMR_TXFOVW|IMR_RXFOVW"),
    _op("_InitInterrupt", "rmw", 0xFE55, 1, mask=0x10, val=None,
        src="hal/rtl8188e/usb/usb_halinit.c:296",
        note="REG_USB_SPECIAL_OPTION INT_BULK_SEL; value depends on USB speed (CONFIG_SUPPORT_USB_INT)"),

    # ---------------------------------------------------------------
    # 16. _InitNetworkType  (usb_halinit.c:565, called :1444)
    # ---------------------------------------------------------------
    _op("_InitNetworkType", "rmw", 0x0100, 4, mask=0x30000, val=0x20000,
        src="hal/rtl8188e/usb/usb_halinit.c:576",
        note="REG_CR nettype = _NETTYPE(NT_LINK_AP) = 2<<16"),

    # ---------------------------------------------------------------
    # 17. _InitWMACSetting  (usb_halinit.c:590, called :1445)
    # ---------------------------------------------------------------
    _op("_InitWMACSetting", "write", 0x0608, 4, val=0x700060CE,
        src="hal/rtl8188e/usb/usb_halinit.c:604",
        note="REG_RCR via HW_VAR_RCR (hal_com.c:2873); RTL8188E_RX_PACKET_INCLUDE_CRC=0 so no ACRC32"),
    _op("_InitWMACSetting", "write", 0x0620, 4, val=0xFFFFFFFF,
        src="hal/rtl8188e/usb/usb_halinit.c:612",
        note="REG_MAR = all ones (accept all multicast)"),
    _op("_InitWMACSetting", "write", 0x0624, 4, val=0xFFFFFFFF,
        src="hal/rtl8188e/usb/usb_halinit.c:613",
        note="REG_MAR+4 = all ones"),

    # ---------------------------------------------------------------
    # 18. _InitAdaptiveCtrl  (usb_halinit.c:635, called :1446)
    # ---------------------------------------------------------------
    _op("_InitAdaptiveCtrl", "rmw", 0x0440, 4, mask=0xFFFFF, val=0x0FFFF1,
        src="hal/rtl8188e/usb/usb_halinit.c:647",
        note="REG_RRSR &= ~RATE_BITMAP_ALL; |= RATE_RRSR_CCK_ONLY_1M"),
    _op("_InitAdaptiveCtrl", "write", 0x0428, 2, val=0x1010,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:654",
        note="REG_SPEC_SIFS = _SPEC_SIFS_CCK(0x10)|_SPEC_SIFS_OFDM(0x10); superseded by _InitEDCA 0x100a"),
    _op("_InitAdaptiveCtrl", "write", 0x042A, 2, val=0x3030,
        src="hal/rtl8188e/usb/usb_halinit.c:658",
        note="REG_RL = _LRL(RL_VAL_STA)|_SRL(RL_VAL_STA), RL_VAL_STA=0x30"),

    # ---------------------------------------------------------------
    # 19. _InitEDCA  (usb_halinit.c:662, called :1447)
    # ---------------------------------------------------------------
    _op("_InitEDCA", "write", 0x0428, 2, val=0x100A,
        src="hal/rtl8188e/usb/usb_halinit.c:668", note="REG_SPEC_SIFS"),
    _op("_InitEDCA", "write", 0x063A, 2, val=0x100A,
        src="hal/rtl8188e/usb/usb_halinit.c:669", note="REG_MAC_SPEC_SIFS"),
    _op("_InitEDCA", "write", 0x0514, 2, val=0x100A,
        src="hal/rtl8188e/usb/usb_halinit.c:672", note="REG_SIFS_CTX (SIFS for CCK)"),
    _op("_InitEDCA", "write", 0x0516, 2, val=0x100A,
        src="hal/rtl8188e/usb/usb_halinit.c:675", note="REG_SIFS_TRX (SIFS for OFDM)"),
    _op("_InitEDCA", "write", 0x0508, 4, val=0x005EA42B,
        src="hal/rtl8188e/usb/usb_halinit.c:678", note="REG_EDCA_BE_PARAM"),
    _op("_InitEDCA", "write", 0x050C, 4, val=0x0000A44F,
        src="hal/rtl8188e/usb/usb_halinit.c:679", note="REG_EDCA_BK_PARAM"),
    _op("_InitEDCA", "write", 0x0504, 4, val=0x005EA324,
        src="hal/rtl8188e/usb/usb_halinit.c:680", note="REG_EDCA_VI_PARAM"),
    _op("_InitEDCA", "write", 0x0500, 4, val=0x002FA226,
        src="hal/rtl8188e/usb/usb_halinit.c:681", note="REG_EDCA_VO_PARAM"),

    # ---------------------------------------------------------------
    # 20. _InitRetryFunction  (usb_halinit.c:720, called :1448)
    # ---------------------------------------------------------------
    _op("_InitRetryFunction", "rmw", 0x0420, 1, mask=0x80, val=0x80,
        src="hal/rtl8188e/usb/usb_halinit.c:729",
        note="REG_FWHW_TXQ_CTRL |= EN_AMPDU_RTY_NEW"),
    _op("_InitRetryFunction", "write", 0x0640, 1, val=0x40,
        src="hal/rtl8188e/usb/usb_halinit.c:732", note="REG_ACKTO = 0x40"),

    # ---------------------------------------------------------------
    # 21. InitUsbAggregationSetting  (usb_halinit.c:873, called :1449)
    # ---------------------------------------------------------------
    _op("InitUsbAggregationSetting", "rmw", 0x0208, 4, mask=0x000000F0, val=0x00000010,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:768",
        note="usb_AggSettingTxUpdate: REG_TDECTRL BLK_DESC_NUM=UsbTxAggDescNum(1); only when UsbTxAggMode"),
    _op("InitUsbAggregationSetting", "rmw", 0x010C, 1, mask=0x04, val=0x04,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:824",
        note="usb_AggSettingRxUpdate: REG_TRXDMA_CTRL |= RXDMA_AGG_EN when rxagg_mode=RX_AGG_DMA (registry default)"),
    _op("InitUsbAggregationSetting", "rmw", 0xFE55, 1, mask=0x08, val=0x00,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:825",
        note="usb_AggSettingRxUpdate: REG_USB_SPECIAL_OPTION &= ~USB_AGG_EN when rxagg_mode=RX_AGG_DMA"),
    _op("InitUsbAggregationSetting", "write", 0x0280, 1, val=0x30,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:829",
        note="REG_RXDMA_AGG_PG_TH = rxagg_dma_size (48) when rxagg_mode=RX_AGG_DMA"),
    _op("InitUsbAggregationSetting", "write", 0x0281, 1, val=0x04,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:830",
        note="REG_RXDMA_AGG_PG_TH+1 = rxagg_dma_timeout (0x4) when rxagg_mode=RX_AGG_DMA"),
    _op("InitUsbAggregationSetting", "write", 0xFE5D, 1, val=0x10,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:833",
        note="REG_USB_AGG_TH = rxagg_usb_size (16) only when rxagg_mode=RX_AGG_USB"),
    _op("InitUsbAggregationSetting", "write", 0xFE5C, 1, val=0x06,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:834",
        note="REG_USB_AGG_TO = rxagg_usb_timeout (6) only when rxagg_mode=RX_AGG_USB"),

    # ---------------------------------------------------------------
    # 22. InitBeaconParameters_8188e  (rtl8188e_hal_init.c:2585, called :1450)
    # ---------------------------------------------------------------
    _op("InitBeaconParameters_8188e", "write", 0x0550, 2, val=0x1010,
        src="hal/rtl8188e/rtl8188e_hal_init.c:2589", note="REG_BCN_CTRL"),
    _op("InitBeaconParameters_8188e", "write", 0x0540, 1, val=0x04,
        src="hal/rtl8188e/rtl8188e_hal_init.c:2592",
        note="REG_TBTT_PROHIBIT = TBTT_PROHIBIT_SETUP_TIME (0x04)"),
    _op("InitBeaconParameters_8188e", "write", 0x0541, 1, val=0x64,
        src="hal/rtl8188e/rtl8188e_hal_init.c:2595",
        note="REG_TBTT_PROHIBIT+1 = TBTT_PROHIBIT_HOLD_TIME_STOP_BCN & 0xFF (0x64)"),
    _op("InitBeaconParameters_8188e", "rmw", 0x0542, 1, mask=0x0F, val=0x00,
        src="hal/rtl8188e/rtl8188e_hal_init.c:2596",
        note="REG_TBTT_PROHIBIT+2 low nibble = hold time high bits (0)"),
    _op("InitBeaconParameters_8188e", "write", 0x0558, 1, val=0x05,
        src="hal/rtl8188e/rtl8188e_hal_init.c:2599",
        note="REG_DRVERLYINT = DRIVER_EARLY_INT_TIME_8188E (5 ms)"),
    _op("InitBeaconParameters_8188e", "write", 0x0559, 1, val=0x02,
        src="hal/rtl8188e/rtl8188e_hal_init.c:2600",
        note="REG_BCNDMATIM = BCN_DMA_ATIME_INT_TIME_8188E (2 ms)"),
    _op("InitBeaconParameters_8188e", "write", 0x0510, 2, val=0x660F,
        src="hal/rtl8188e/rtl8188e_hal_init.c:2604", note="REG_BCNTCFG = 0x660F"),

    # ---------------------------------------------------------------
    # 23. _InitBeaconMaxError: empty function, no register access.
    # ---------------------------------------------------------------

    # ---------------------------------------------------------------
    # 24. inline in rtl8188eu_hal_init  (usb_halinit.c:1458-1483)
    # ---------------------------------------------------------------
    _op("rtl8188eu_hal_init", "rmw", 0x0100, 1, mask=0xC0, val=0xC0,
        src="hal/rtl8188e/usb/usb_halinit.c:1460",
        note="read16(REG_CR) |= MACTXEN|MACRXEN then write8: enable MACTXEN/MACRXEN block"),
    _op("rtl8188eu_hal_init", "rmw", 0x04EC, 1, mask=0x03, val=0x03,
        src="hal/rtl8188e/usb/usb_halinit.c:1470",
        note="REG_TX_RPT_CTRL |= BIT1|BIT0 (enable TX report + timer)"),
    _op("rtl8188eu_hal_init", "write", 0x04ED, 1, val=0x02,
        src="hal/rtl8188e/usb/usb_halinit.c:1475",
        note="REG_TX_RPT_CTRL+1 = 2 (max RPT MACID); taken because fw_ractrl is FALSE in this build"),
    _op("rtl8188eu_hal_init", "write", 0x04F0, 2, val=0xCDF0,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:1477",
        note="REG_TX_RPT_TIME = 0xCdf0; superseded by the 0x3DF0 write at :1601"),
    _op("rtl8188eu_hal_init", "write", 0x04ED, 1, val=0x00,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:1482",
        note="else branch (fw_ractrl TRUE, I-cut series only): disable tx rpt"),

    # ---------------------------------------------------------------
    # 25. _InitHardwareDropIncorrectBulkOut  (usb_halinit.c:553, called :1462)
    # ---------------------------------------------------------------
    _op("_InitHardwareDropIncorrectBulkOut", "rmw", 0x020C, 4, mask=0x200, val=0x200,
        src="hal/rtl8188e/usb/usb_halinit.c:561",
        note="REG_TXDMA_OFFSET_CHK |= DROP_DATA_EN (ENABLE_USB_DROP_INCORRECT_OUT)"),

    # ---------------------------------------------------------------
    # 26. _InitRDGSetting  (usb_halinit.c:710, called :1466)
    # ---------------------------------------------------------------
    _op("_InitRDGSetting", "write", 0x0524, 1, val=0xFF,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:715",
        note="only when pHalData->bRDGEnable (registry)"),
    _op("_InitRDGSetting", "write", 0x0544, 2, val=0x0200,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:716",
        note="only when pHalData->bRDGEnable (registry)"),
    _op("_InitRDGSetting", "write", 0x0463, 1, val=0x05,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:717",
        note="only when pHalData->bRDGEnable (registry)"),

    # ---------------------------------------------------------------
    # 27. inline in rtl8188eu_hal_init  (usb_halinit.c:1511-1528)
    # ---------------------------------------------------------------
    _op("rtl8188eu_hal_init", "write", 0x0484, 4, val=0xFFFFFFFF,
        src="hal/rtl8188e/usb/usb_halinit.c:1511", note="REG_MACID_NO_LINK_0"),
    _op("rtl8188eu_hal_init", "write", 0x0488, 4, val=0xFFFFFFFF,
        src="hal/rtl8188e/usb/usb_halinit.c:1512", note="REG_MACID_NO_LINK_1"),
    _op("rtl8188eu_hal_init", "write", 0x04C0, 2, val=0x0400,
        src="hal/rtl8188e/usb/usb_halinit.c:1522",
        note="REG_PKT_VO_VI_LIFE_TIME = 0x0400 (CONFIG_TX_MCAST2UNI branch, 256 ms)"),
    _op("rtl8188eu_hal_init", "write", 0x04C2, 2, val=0x0400,
        src="hal/rtl8188e/usb/usb_halinit.c:1523",
        note="REG_PKT_BE_BK_LIFE_TIME = 0x0400 (CONFIG_TX_MCAST2UNI branch)"),

    # ---------------------------------------------------------------
    # 28. _BBTurnOnBlock  (usb_halinit.c:1039, called :1543)
    # ---------------------------------------------------------------
    _op("_BBTurnOnBlock", "rmw", 0x0800, 4, mask=0x1000000, val=0x1000000,
        src="hal/rtl8188e/usb/usb_halinit.c:1047",
        note="rFPGA0_RFMOD bCCKEn = 1"),
    _op("_BBTurnOnBlock", "rmw", 0x0800, 4, mask=0x2000000, val=0x2000000,
        src="hal/rtl8188e/usb/usb_halinit.c:1048",
        note="rFPGA0_RFMOD bOFDMEn = 1"),

    # ---------------------------------------------------------------
    # 29. invalidate_cam_all  (rtw_wlan_util.c:753, called usb_halinit.c:1547)
    # ---------------------------------------------------------------
    _op("invalidate_cam_all", "write", 0x0670, 4, val=0xC0000000,
        src="hal/rtl8188e/rtl8188e_hal_init.c:4065",
        note="REG_CAMCMD (RWCAM) = BIT31|BIT30, clear all CAM entries"),

    # ---------------------------------------------------------------
    # 30. PHY_SetTxPowerLevel8188E  (rtl8188e_phycfg.c:1166, called :1551)
    # ---------------------------------------------------------------
    _op("PHY_SetTxPowerLevel8188E", "table", None, 4,
        required=False, src="hal/rtl8188e/rtl8188e_phycfg.c:1173",
        note="per-rate TxAGC RMW on path A (rTxAGC_A_* 0xE00..0xE1C, rTxAGC_B_CCK11_A_CCK2_11 0x86C); EFUSE-derived values",
        ranges=[[0xE00, 0xE1C], [0x86C, 0x86C]]),

    # ---------------------------------------------------------------
    # 31. _InitAntenna_Selection  (usb_halinit.c:1085, called :1556)
    # ---------------------------------------------------------------
    _op("_InitAntenna_Selection", "rmw", 0x004C, 4, mask=0x800000, val=0x800000,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:1095",
        note="only when AntDivCfg != 0 (CONFIG_ANTENNA_DIVERSITY is off in this build)"),
    _op("_InitAntenna_Selection", "rmw", 0x0878, 4, mask=0x2000, val=0x2000,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:1096",
        note="only when AntDivCfg != 0: rFPGA0_XAB_RFParameter BIT13 = 1"),

    # ---------------------------------------------------------------
    # 32. inline in rtl8188eu_hal_init  (usb_halinit.c:1562-1566)
    # ---------------------------------------------------------------
    _op("rtl8188eu_hal_init", "write", 0x04CC, 4, val=0x0201FFFF,
        src="hal/rtl8188e/usb/usb_halinit.c:1562", note="REG_BAR_MODE_CTRL = 0x0201ffff"),
    _op("rtl8188eu_hal_init", "write", 0x0423, 1, val=0xFF,
        src="hal/rtl8188e/usb/usb_halinit.c:1566", note="REG_HWSEQ_CTRL = 0xFF (HW SEQ enabled)"),

    # ---------------------------------------------------------------
    # 33. PHY_SetRFEReg_8188E  (rtl8188e_phycfg.c:1992, called :1568)
    # ---------------------------------------------------------------
    _op("PHY_SetRFEReg_8188E", "rmw", 0x0040, 4, mask=0x0C, val=0x0C,
        required=False, src="hal/rtl8188e/rtl8188e_phycfg.c:2007",
        note="only when ExternalPA_2G or ExternalLNA_2G != 0 (EFUSE/board type)"),
    _op("PHY_SetRFEReg_8188E", "rmw", 0x0EE8, 4, mask=0x10000000, val=0x10000000,
        required=False, src="hal/rtl8188e/rtl8188e_phycfg.c:2008",
        note="only when ExternalPA_2G or ExternalLNA_2G != 0 (EFUSE/board type)"),
    _op("PHY_SetRFEReg_8188E", "rmw", 0x087C, 4, mask=0x01, val=0x00,
        required=False, src="hal/rtl8188e/rtl8188e_phycfg.c:2009",
        note="only when ExternalPA_2G or ExternalLNA_2G != 0 (EFUSE/board type)"),

    # ---------------------------------------------------------------
    # 34. inline in rtl8188eu_hal_init  (usb_halinit.c:1570-1574)
    # ---------------------------------------------------------------
    _op("rtl8188eu_hal_init", "write", 0x0460, 2, val=0x0000,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:1571",
        note="only when registry wifi_spec is set"),
    _op("rtl8188eu_hal_init", "write", 0x0652, 1, val=0x00,
        required=False, src="hal/rtl8188e/usb/usb_halinit.c:1573",
        note="only when registry wifi_spec is set: REG_NAV_UPPER"),

    # ---------------------------------------------------------------
    # 35. inline in rtl8188eu_hal_init  (usb_halinit.c:1597-1609)
    # ---------------------------------------------------------------
    _op("rtl8188eu_hal_init", "write", 0x0421, 1, val=0x0F,
        src="hal/rtl8188e/usb/usb_halinit.c:1599",
        note="REG_FWHW_TXQ_CTRL+1 = 0x0F enable Tx report (fw_ractrl FALSE in this build)"),
    _op("rtl8188eu_hal_init", "write", 0x04F0, 2, val=0x3DF0,
        src="hal/rtl8188e/usb/usb_halinit.c:1601",
        note="REG_TX_RPT_TIME = 0x3DF0 (32 us unit)"),
    _op("rtl8188eu_hal_init", "write", 0x04D3, 1, val=0x01,
        src="hal/rtl8188e/usb/usb_halinit.c:1605",
        note="REG_EARLY_MODE_CONTROL+3 = 0x01 (Pretx_en for WEP/TKIP)"),
    _op("rtl8188eu_hal_init", "rmw", 0x020C, 2, mask=0x0200, val=0x0200,
        src="hal/rtl8188e/usb/usb_halinit.c:1609",
        note="REG_TXDMA_OFFSET_CHK |= DROP_DATA_EN (16-bit access here)"),

    # ---------------------------------------------------------------
    # 36. inline in rtl8188eu_hal_init  (usb_halinit.c:1629-1633)
    # ---------------------------------------------------------------
    _op("rtl8188eu_hal_init", "write", 0xFE58, 1, val=0x00,
        src="hal/rtl8188e/usb/usb_halinit.c:1629", note="REG_USB_HRPWM = 0"),
    _op("rtl8188eu_hal_init", "rmw", 0x0420, 4, mask=0x1000, val=0x1000,
        src="hal/rtl8188e/usb/usb_halinit.c:1633",
        note="REG_FWHW_TXQ_CTRL |= BIT12 (CONFIG_XMIT_ACK: ack for xmit mgmt frames)"),
]


def stages():
    """Ordered list of vendor stages that actually carry ops."""
    seen = []
    for e in GOLDEN:
        if e["stage"] not in seen:
            seen.append(e["stage"])
    return seen


def summary():
    """(stage, total, required, optional) rows in vendor order."""
    rows = []
    for st in stages():
        ops = [e for e in GOLDEN if e["stage"] == st]
        req = sum(1 for e in ops if e["required"])
        rows.append((st, len(ops), req, len(ops) - req))
    return rows


if __name__ == "__main__":
    print("golden ops: %d (required %d, optional %d)"
          % (len(GOLDEN), sum(1 for e in GOLDEN if e["required"]),
             sum(1 for e in GOLDEN if not e["required"])))
    for st, n, r, o in summary():
        print("  %-32s %3d ops (%d required, %d optional)" % (st, n, r, o))
