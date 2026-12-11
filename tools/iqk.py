#!/usr/bin/env python3
"""RTL8188E path-A IQK (TX IQK + RX IQK), 1T1R.  ASCII only.

Port of hal/HalPhyRf_8188e.c from ref/rtl8188eu-classic (path A, is2t = false,
mp_mode = 0 so retryCount = 2):

    phy_PathA_IQK_8188E         -> patha_tx_iqk()
    phy_PathA_RxIQK             -> patha_rx_iqk()
    phy_IQCalibrate_8188E       -> iqk_one_pass()
    phy_SimularityCompare_8188E -> simularity_compare()
    patha_fill_iqk              -> patha_fill_iqk()
    PHY_IQCalibrate_8188E       -> iqk()

usage:
    python iqk.py <channel>             run against the device (channel must
                                        already be set, vendor does IQK after
                                        the channel switch)
    python iqk.py <channel> --selftest  offline self test, fake device only

exit status: 0 = ran and a result was applied, 1 = ran but nothing applied,
2 = usage / device open error, 3 = USB error.

Device access goes only through winusb_probe.control()/open_device(),
rf_rw.rf_write() and the phy_stage rd/wr/wrb/rdb helpers.  Every register write
below is a write the vendor IQK code performs; nothing else is touched.

Two deliberate deviations, both reported to the lead:
  1. ODM_SetBBReg() masks the shifted data with BitMask.  The classic tree
     (hal/rtl8188e_phycfg.c:126) does NOT mask, so a negative TX IQK result
     would spill into 0xc80[23:8] (TX IQ imbalance B/C + OFDM swing table).
     The newer tree (ref/rtl8188eus hal/rtl8188e/rtl8188e_phycfg.c:401) masks
     and that is what is ported here.
  2. The debug-only read of rTx_IQK inside an ODM_RT_TRACE() call is not
     ported (no register access behind a disabled trace).
"""

import re
import sys
import time
from pathlib import Path

import phy_stage
import rf_rw
import winusb_probe

# ---------------------------------------------------------------------------
# vendor constants (Hal8188EPhyReg.h / rtl8188e_spec.h, same in both trees)
# ---------------------------------------------------------------------------
R_FPGA0_RFMOD = 0x0800
R_FPGA0_XA_HSSI_PARAMETER1 = 0x0820
R_FPGA0_XB_HSSI_PARAMETER1 = 0x0828
R_FPGA0_XA_LSSI_PARAMETER = 0x0840      # == BB_LSSI: RF 3-wire write port, path A
R_FPGA0_XCD_SWITCH_CONTROL = 0x085C
R_FPGA0_XA_RF_INTERFACE_OE = 0x0860
R_FPGA0_XB_RF_INTERFACE_OE = 0x0864
R_FPGA0_XAB_RF_INTERFACE_SW = 0x0870
R_FPGA0_XCD_RF_INTERFACE_SW = 0x0874
R_CONFIG_ANT_A = 0x0B68
R_CONFIG_ANT_B = 0x0B6C
R_OFDM0_TRX_PATH_ENABLE = 0x0C04
R_OFDM0_TR_MUX_PAR = 0x0C08
R_OFDM0_XA_RX_IQ_IMBALANCE = 0x0C14
R_OFDM0_XB_RX_IQ_IMBALANCE = 0x0C1C
R_OFDM0_ECCA_THRESHOLD = 0x0C4C
R_OFDM0_AGC_RSSI_TABLE = 0x0C78
R_OFDM0_XA_TX_IQ_IMBALANCE = 0x0C80
R_OFDM0_XB_TX_IQ_IMBALANCE = 0x0C88
R_OFDM0_XC_TX_AFE = 0x0C94
R_OFDM0_XD_TX_AFE = 0x0C9C
R_OFDM0_RX_IQ_EXT_ANTA = 0x0CA0
R_FPGA0_IQK = 0x0E28
R_TX_IQK_TONE_A = 0x0E30
R_RX_IQK_TONE_A = 0x0E34
R_TX_IQK_PI_A = 0x0E38
R_RX_IQK_PI_A = 0x0E3C
R_TX_IQK = 0x0E40
R_RX_IQK = 0x0E44
R_IQK_AGC_PTS = 0x0E48
R_IQK_AGC_RSP = 0x0E4C
R_BLUE_TOOTH = 0x0E6C
R_RX_WAIT_CCA = 0x0E70
R_TX_CCK_RFON = 0x0E74
R_TX_CCK_BBON = 0x0E78
R_TX_OFDM_RFON = 0x0E7C
R_TX_OFDM_BBON = 0x0E80
R_TX_TO_RX = 0x0E84
R_TX_TO_TX = 0x0E88
R_RX_CCK = 0x0E8C
R_TX_POWER_BEFORE_IQK_A = 0x0E94
R_TX_POWER_AFTER_IQK_A = 0x0E9C
R_RX_POWER_BEFORE_IQK_A_2 = 0x0EA4
R_RX_POWER_AFTER_IQK_A_2 = 0x0EAC
R_RX_OFDM = 0x0ED0
R_RX_WAIT_RIFS = 0x0ED4
R_RX_TO_RX = 0x0ED8
R_STANDBY = 0x0EDC
R_SLEEP = 0x0EE0
R_PMPD_ANAEN = 0x0EEC

REG_TXPAUSE = 0x0522
REG_BCN_CTRL = 0x0550
REG_BCN_CTRL_1 = 0x0551
REG_GPIO_MUXCFG = 0x0040

RF_WE_LUT = 0xEF
RF_RCK_OS = 0x30
RF_TXPA_G1 = 0x31
RF_TXPA_G2 = 0x32
RF_0XDF = 0xDF
RF_0X56 = 0x56

MAX_TOLERANCE = 5            # HalPhyRf_8188e.c
IQK_DELAY_TIME_88E = 10      # ms, include/HalPhyRf_8188e.h
IQK_RETRY_COUNT = 2          # retryCount for mp_mode != 1
IQK_ADDA_REG_NUM = 16
IQK_MAC_REG_NUM = 4
IQK_BB_REG_NUM = 9
IQK_MATRIX_REG_NUM = 8
IQK_MATRIX_SETTINGS_NUM = 1 + 24 + 21

# phy_IQCalibrate_8188E(): ADDA_REG / IQK_MAC_REG / IQK_BB_REG_92C
ADDA_REG = [
    R_FPGA0_XCD_SWITCH_CONTROL, R_BLUE_TOOTH,
    R_RX_WAIT_CCA, R_TX_CCK_RFON,
    R_TX_CCK_BBON, R_TX_OFDM_RFON,
    R_TX_OFDM_BBON, R_TX_TO_RX,
    R_TX_TO_TX, R_RX_CCK,
    R_RX_OFDM, R_RX_WAIT_RIFS,
    R_RX_TO_RX, R_STANDBY,
    R_SLEEP, R_PMPD_ANAEN,
]
IQK_MAC_REG = [REG_TXPAUSE, REG_BCN_CTRL, REG_BCN_CTRL_1, REG_GPIO_MUXCFG]
IQK_BB_REG = [
    R_OFDM0_TRX_PATH_ENABLE, R_OFDM0_TR_MUX_PAR,
    R_FPGA0_XCD_RF_INTERFACE_SW, R_CONFIG_ANT_A, R_CONFIG_ANT_B,
    R_FPGA0_XAB_RF_INTERFACE_SW, R_FPGA0_XA_RF_INTERFACE_OE,
    R_FPGA0_XB_RF_INTERFACE_OE, R_FPGA0_RFMOD,
]
# PHY_IQCalibrate_8188E(): IQK_BB_REG_92C saved into IQK_BB_backup_recover
IQK_BB_REG_RECOVER = [
    R_OFDM0_XA_RX_IQ_IMBALANCE, R_OFDM0_XB_RX_IQ_IMBALANCE,
    R_OFDM0_ECCA_THRESHOLD, R_OFDM0_AGC_RSSI_TABLE,
    R_OFDM0_XA_TX_IQ_IMBALANCE, R_OFDM0_XB_TX_IQ_IMBALANCE,
    R_OFDM0_XC_TX_AFE, R_OFDM0_XD_TX_AFE,
    R_OFDM0_RX_IQ_EXT_ANTA,
]

# ODM_GetRightChnlPlaceforIQK(): ODM_TARGET_CHNL_NUM_2G_5G (59) entries
IQK_CHANNEL_ALL = [
    1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14,
    36, 38, 40, 42, 44, 46, 48, 50, 52, 54, 56, 58, 60, 62, 64,
    100, 102, 104, 106, 108, 110, 112, 114, 116, 118, 120, 122,
    124, 126, 128, 130, 132, 134, 136, 138, 140, 149, 151, 153,
    155, 157, 159, 161, 163, 165,
]

# every address the vendor IQK code writes (selftest asserts the port stays
# inside this set)
ALLOWED_WRITES = set(ADDA_REG) | set(IQK_MAC_REG) | set(IQK_BB_REG) | {
    R_FPGA0_XA_HSSI_PARAMETER1, R_FPGA0_XB_HSSI_PARAMETER1,
    R_FPGA0_XA_LSSI_PARAMETER, R_FPGA0_XA_RF_INTERFACE_OE,
    R_FPGA0_XB_RF_INTERFACE_OE, R_FPGA0_XAB_RF_INTERFACE_SW,
    R_FPGA0_XCD_RF_INTERFACE_SW, R_CONFIG_ANT_A,
    R_OFDM0_TRX_PATH_ENABLE, R_OFDM0_TR_MUX_PAR,
    R_OFDM0_XA_RX_IQ_IMBALANCE, R_OFDM0_ECCA_THRESHOLD,
    R_OFDM0_XA_TX_IQ_IMBALANCE, R_OFDM0_XC_TX_AFE,
    R_OFDM0_RX_IQ_EXT_ANTA, R_FPGA0_IQK, R_TX_IQK_TONE_A,
    R_RX_IQK_TONE_A, R_TX_IQK_PI_A, R_RX_IQK_PI_A, R_TX_IQK, R_RX_IQK,
    R_IQK_AGC_PTS, R_IQK_AGC_RSP,
}


# ---------------------------------------------------------------------------
# operation recorder (used by --selftest to compare against the vendor source)
# ---------------------------------------------------------------------------
OPS = None        # set to a list to record every register operation
LOG = None        # set to a callable to capture the vendor trace lines
_TAG = []


class _Tag(object):
    def __init__(self, name):
        self.name = name

    def __enter__(self):
        _TAG.append(self.name)

    def __exit__(self, *exc):
        _TAG.pop()
        return False


def tag(name):
    return _Tag(name)


def _rec(kind, reg, mask=None, value=None, const=True):
    if OPS is not None:
        OPS.append({"tag": _TAG[-1] if _TAG else "-", "kind": kind, "reg": reg,
                    "mask": mask, "value": value, "const": const})


def _log(msg):
    if LOG is not None:
        LOG(msg)
    else:
        print("[iqk] " + msg)


# ---------------------------------------------------------------------------
# register access (only the existing helpers)
# ---------------------------------------------------------------------------
def rd(dev, reg):
    """32-bit BB/MAC read (ODM_GetBBReg with bMaskDWord)."""
    v = phy_stage.rd(dev, reg, 4)
    _rec("r32", reg)
    return v


def rd8(dev, reg):
    """1-byte MAC read (ODM_Read1Byte)."""
    v = phy_stage.rdb(dev, reg)
    _rec("r8", reg)
    return v


def wr32(dev, reg, value, const=True):
    """32-bit write (ODM_SetBBReg with bMaskDWord)."""
    phy_stage.wr(dev, reg, 4, value & 0xFFFFFFFF)
    _rec("w32", reg, value=value & 0xFFFFFFFF, const=const)


def wr8(dev, reg, value, const=True):
    """1-byte write (ODM_Write1Byte)."""
    phy_stage.wrb(dev, reg, value & 0xFF)
    _rec("w8", reg, value=value & 0xFF, const=const)


def rf_wr(dev, reg, value):
    """ODM_SetRFReg(RF_PATH_A, reg, bRFRegOffsetMask, value) -> 3-wire write
    through rFPGA0_XA_LSSIParameter (0x840)."""
    rf_rw.rf_write(dev, reg, value)
    _rec("rf", reg, value=value & 0xFFFFF)


def delay_ms(ms):
    """ODM_delay_ms()."""
    _rec("delay", 0, value=ms)
    time.sleep(ms / 1000.0)


def bit_shift(mask):
    """phy_CalculateBitShift(): index of the lowest set bit (32 when mask == 0)."""
    for i in range(32):
        if (mask >> i) & 0x1:
            return i
    return 32


def set_bb(dev, reg, mask, value, const=True):
    """ODM_SetBBReg(): read-modify-write.

    The classic tree computes (orig & ~mask) | (Data << shift); the newer tree
    additionally masks the shifted data with BitMask.  The masked form is used
    here so a value wider than the field can never spill into neighbouring
    fields (see module docstring)."""
    cur = phy_stage.rd(dev, reg, 4)      # internal read, not a separate op
    new = (cur & ~mask & 0xFFFFFFFF) | (((value << bit_shift(mask)) & mask) & 0xFFFFFFFF)
    phy_stage.wr(dev, reg, 4, new)
    _rec("rmw", reg, mask=mask, value=value & 0xFFFFFFFF, const=const)


def s32(v):
    """interpret a 32-bit pattern as signed (the vendor's s32 conversions)."""
    v &= 0xFFFFFFFF
    return v - 0x100000000 if (v & 0x80000000) else v


# ---------------------------------------------------------------------------
# ported vendor code
# ---------------------------------------------------------------------------
class IQKState(object):
    """dm_odm->RFCalibrateInfo fields used by the vendor IQK."""

    def __init__(self):
        self.adda_backup = [0] * IQK_ADDA_REG_NUM
        self.mac_backup = [0] * IQK_MAC_REG_NUM
        self.bb_backup = [0] * IQK_BB_REG_NUM
        self.bRfPiEnable = 0


IQK_STATE = IQKState()
IQK_BB_BACKUP_RECOVER = [0] * IQK_BB_REG_NUM
IQK_MATRIX = {}          # Indexforchannel -> {"value": [8], "done": bool}
IQK_INFO = {"RegE94": 0x100, "RegEB4": 0x100, "RegE9C": 0, "RegEBC": 0}


def _new_result():
    """s32 result[4][8]; last row is the final result."""
    result = [[0] * 8 for _ in range(4)]
    for i in range(8):
        if i in (0, 2, 4, 6):
            result[3][i] = 0x100
    return result


def patha_tx_iqk(dev):
    """phy_PathA_IQK_8188E(): TX IQK.  Returns bit0 (1 = Tx OK)."""
    result = 0x00
    with tag("patha_tx_iqk"):
        # path-A IQK setting
        wr32(dev, R_TX_IQK_TONE_A, 0x10008C1C)
        wr32(dev, R_RX_IQK_TONE_A, 0x30008C1C)
        wr32(dev, R_TX_IQK_PI_A, 0x8214032A)
        wr32(dev, R_RX_IQK_PI_A, 0x28160000)
        # LO calibration setting
        wr32(dev, R_IQK_AGC_RSP, 0x00462911)
        # One shot, path A LOK & IQK
        wr32(dev, R_IQK_AGC_PTS, 0xF9000000)
        wr32(dev, R_IQK_AGC_PTS, 0xF8000000)
        delay_ms(IQK_DELAY_TIME_88E)
        # Check failed
        regeac = rd(dev, R_RX_POWER_AFTER_IQK_A_2)
        regE94 = rd(dev, R_TX_POWER_BEFORE_IQK_A)
        regE9C = rd(dev, R_TX_POWER_AFTER_IQK_A)
        regEA4 = rd(dev, R_RX_POWER_BEFORE_IQK_A_2)   # vendor trace only
    if (not (regeac & (1 << 28)) and
            ((regE94 & 0x03FF0000) >> 16) != 0x142 and
            ((regE9C & 0x03FF0000) >> 16) != 0x42):
        result |= 0x01
    return result


def patha_rx_iqk(dev):
    """phy_PathA_RxIQK(): bit0 = Tx OK, bit1 = Rx OK."""
    result = 0x00
    with tag("patha_rx_iqk"):
        # Get TXIMR setting / modify RXIQK mode table
        wr32(dev, R_FPGA0_IQK, 0x00000000)
        rf_wr(dev, RF_WE_LUT, 0x800A0)
        rf_wr(dev, RF_RCK_OS, 0x30000)
        rf_wr(dev, RF_TXPA_G1, 0x0000F)
        rf_wr(dev, RF_TXPA_G2, 0xF117B)
        # PA, PAD off
        rf_wr(dev, RF_0XDF, 0x980)
        rf_wr(dev, RF_0X56, 0x51000)
        wr32(dev, R_FPGA0_IQK, 0x80800000)
        # IQK setting
        wr32(dev, R_TX_IQK, 0x01007C00)
        wr32(dev, R_RX_IQK, 0x81004800)
        # path-A IQK setting
        wr32(dev, R_TX_IQK_TONE_A, 0x10008C1C)
        wr32(dev, R_RX_IQK_TONE_A, 0x30008C1C)
        wr32(dev, R_TX_IQK_PI_A, 0x82160C1F)
        wr32(dev, R_RX_IQK_PI_A, 0x28160000)
        # LO calibration setting
        wr32(dev, R_IQK_AGC_RSP, 0x0046A911)
        # One shot, path A LOK & IQK
        wr32(dev, R_IQK_AGC_PTS, 0xF9000000)
        wr32(dev, R_IQK_AGC_PTS, 0xF8000000)
        delay_ms(IQK_DELAY_TIME_88E)
        # Check failed
        regeac = rd(dev, R_RX_POWER_AFTER_IQK_A_2)
        regE94 = rd(dev, R_TX_POWER_BEFORE_IQK_A)
        regE9C = rd(dev, R_TX_POWER_AFTER_IQK_A)

    if (not (regeac & (1 << 28)) and
            ((regE94 & 0x03FF0000) >> 16) != 0x142 and
            ((regE9C & 0x03FF0000) >> 16) != 0x42):
        result |= 0x01
    else:
        return result                    # if Tx not OK, ignore Rx

    u4tmp = 0x80007C00 | (regE94 & 0x3FF0000) | ((regE9C & 0x3FF0000) >> 16)
    with tag("patha_rx_iqk"):
        wr32(dev, R_TX_IQK, u4tmp, const=False)
        # RX IQK / modify RXIQK mode table 2
        wr32(dev, R_FPGA0_IQK, 0x00000000)
        rf_wr(dev, RF_WE_LUT, 0x800A0)
        rf_wr(dev, RF_RCK_OS, 0x30000)
        rf_wr(dev, RF_TXPA_G1, 0x0000F)
        rf_wr(dev, RF_TXPA_G2, 0xF7FFA)
        wr32(dev, R_FPGA0_IQK, 0x80800000)
        # IQK setting
        wr32(dev, R_RX_IQK, 0x01004800)
        # path-A IQK setting
        wr32(dev, R_TX_IQK_TONE_A, 0x38008C1C)
        wr32(dev, R_RX_IQK_TONE_A, 0x18008C1C)
        wr32(dev, R_TX_IQK_PI_A, 0x82160C05)
        wr32(dev, R_RX_IQK_PI_A, 0x28160C1F)
        # LO calibration setting
        wr32(dev, R_IQK_AGC_RSP, 0x0046A911)
        # One shot, path A LOK & IQK
        wr32(dev, R_IQK_AGC_PTS, 0xF9000000)
        wr32(dev, R_IQK_AGC_PTS, 0xF8000000)
        delay_ms(IQK_DELAY_TIME_88E)
        # Check failed
        regeac = rd(dev, R_RX_POWER_AFTER_IQK_A_2)
        regE94 = rd(dev, R_TX_POWER_BEFORE_IQK_A)
        regE9C = rd(dev, R_TX_POWER_AFTER_IQK_A)
        regEA4 = rd(dev, R_RX_POWER_BEFORE_IQK_A_2)
        # reload RF 0xdf
        wr32(dev, R_FPGA0_IQK, 0x00000000)
        rf_wr(dev, RF_0XDF, 0x180)

    if (not (regeac & (1 << 27)) and
            ((regEA4 & 0x03FF0000) >> 16) != 0x132 and
            ((regeac & 0x03FF0000) >> 16) != 0x36):
        result |= 0x02
    else:
        _log("Path A Rx IQK fail!!")
    return result


def iqk_one_pass(dev, st, result, t):
    """phy_IQCalibrate_8188E(): one IQK pass, fills result[t][0..3]."""
    PathAOK = 0
    with tag("iqk_one_pass"):
        if t == 0:
            # _PHY_SaveADDARegisters(ADDA_REG, ADDA_backup, 16)
            for i in range(IQK_ADDA_REG_NUM):
                st.adda_backup[i] = rd(dev, ADDA_REG[i])
            # _PHY_SaveMACRegisters(IQK_MAC_REG, IQK_MAC_backup)
            for i in range(IQK_MAC_REG_NUM - 1):
                st.mac_backup[i] = rd8(dev, IQK_MAC_REG[i])
            st.mac_backup[IQK_MAC_REG_NUM - 1] = rd(dev, IQK_MAC_REG[IQK_MAC_REG_NUM - 1])
            # _PHY_SaveADDARegisters(IQK_BB_REG_92C, IQK_BB_backup, 9)
            for i in range(IQK_BB_REG_NUM):
                st.bb_backup[i] = rd(dev, IQK_BB_REG[i])

        # _PHY_PathADDAOn(ADDA_REG, true, is2t = false)
        wr32(dev, ADDA_REG[0], 0x0B1B25A0)
        for i in range(1, IQK_ADDA_REG_NUM):
            wr32(dev, ADDA_REG[i], 0x0BDB25A0)

        if t == 0:
            st.bRfPiEnable = (rd(dev, R_FPGA0_XA_HSSI_PARAMETER1) >> 8) & 0x1
        if not st.bRfPiEnable:
            # _PHY_PIModeSwitch(true): BB to PI mode
            wr32(dev, R_FPGA0_XA_HSSI_PARAMETER1, 0x01000100)
            wr32(dev, R_FPGA0_XB_HSSI_PARAMETER1, 0x01000100)

        # BB setting
        set_bb(dev, R_FPGA0_RFMOD, 1 << 24, 0x00)
        wr32(dev, R_OFDM0_TRX_PATH_ENABLE, 0x03A05600)
        wr32(dev, R_OFDM0_TR_MUX_PAR, 0x000800E4)
        wr32(dev, R_FPGA0_XCD_RF_INTERFACE_SW, 0x22204000)
        set_bb(dev, R_FPGA0_XAB_RF_INTERFACE_SW, 1 << 10, 0x01)
        set_bb(dev, R_FPGA0_XAB_RF_INTERFACE_SW, 1 << 26, 0x01)
        set_bb(dev, R_FPGA0_XA_RF_INTERFACE_OE, 1 << 10, 0x00)
        set_bb(dev, R_FPGA0_XB_RF_INTERFACE_OE, 1 << 10, 0x00)

        # _PHY_MACSettingCalibration()
        wr8(dev, IQK_MAC_REG[0], 0x3F)
        for i in range(1, IQK_MAC_REG_NUM - 1):
            wr8(dev, IQK_MAC_REG[i], st.mac_backup[i] & ~0x08, const=False)
        wr8(dev, IQK_MAC_REG[IQK_MAC_REG_NUM - 1],
            (st.mac_backup[IQK_MAC_REG_NUM - 1] & ~0x20) & 0xFF, const=False)

        # Page B init (AP or IQK)
        wr32(dev, R_CONFIG_ANT_A, 0x0F600000)

        # IQ calibration setting
        wr32(dev, R_FPGA0_IQK, 0x80800000)
        wr32(dev, R_TX_IQK, 0x01007C00)
        wr32(dev, R_RX_IQK, 0x81004800)

    for _ in range(IQK_RETRY_COUNT):
        PathAOK = patha_tx_iqk(dev)
        if PathAOK == 0x01:
            _log("Path A Tx IQK Success!!")
            with tag("iqk_one_pass"):
                result[t][0] = (rd(dev, R_TX_POWER_BEFORE_IQK_A) & 0x3FF0000) >> 16
                result[t][1] = (rd(dev, R_TX_POWER_AFTER_IQK_A) & 0x3FF0000) >> 16
            break

    for _ in range(IQK_RETRY_COUNT):
        PathAOK = patha_rx_iqk(dev)
        if PathAOK == 0x03:
            _log("Path A Rx IQK Success!!")
            with tag("iqk_one_pass"):
                result[t][2] = (rd(dev, R_RX_POWER_BEFORE_IQK_A_2) & 0x3FF0000) >> 16
                result[t][3] = (rd(dev, R_RX_POWER_AFTER_IQK_A_2) & 0x3FF0000) >> 16
            break
        else:
            _log("Path A Rx IQK Fail!!")

    if PathAOK == 0x00:
        _log("Path A IQK failed!!")

    with tag("iqk_one_pass"):
        # Back to BB mode, load original value
        wr32(dev, R_FPGA0_IQK, 0x00000000)

        if t != 0:
            if not st.bRfPiEnable:
                # _PHY_PIModeSwitch(false): back to SI mode
                wr32(dev, R_FPGA0_XA_HSSI_PARAMETER1, 0x01000000)
                wr32(dev, R_FPGA0_XB_HSSI_PARAMETER1, 0x01000000)
            # reload_adda_reg(ADDA_REG, ADDA_backup, 16)
            for i in range(IQK_ADDA_REG_NUM):
                wr32(dev, ADDA_REG[i], st.adda_backup[i], const=False)
            # _PHY_ReloadMACRegisters()
            for i in range(IQK_MAC_REG_NUM - 1):
                wr8(dev, IQK_MAC_REG[i], st.mac_backup[i] & 0xFF, const=False)
            wr32(dev, IQK_MAC_REG[IQK_MAC_REG_NUM - 1],
                 st.mac_backup[IQK_MAC_REG_NUM - 1], const=False)
            # reload_adda_reg(IQK_BB_REG_92C, IQK_BB_backup, 9)
            for i in range(IQK_BB_REG_NUM):
                wr32(dev, IQK_BB_REG[i], st.bb_backup[i], const=False)
            # Restore RX initial gain (vendor writes 0x840 = RF 0x00 <- 0x32ed3)
            wr32(dev, R_FPGA0_XA_LSSI_PARAMETER, 0x00032ED3)
            # load 0xe30 IQC default value
            wr32(dev, R_TX_IQK_TONE_A, 0x01008C00)
            wr32(dev, R_RX_IQK_TONE_A, 0x01008C00)


def simularity_compare(resulta, c1, c2):
    """phy_SimularityCompare_8188E(): 1T1R -> bound = 4."""
    bound = 4
    final_candidate = [0xFF, 0xFF]     # path A, path B
    result = True
    sim_bitmap = 0

    for i in range(bound):
        if i in (1, 3, 5, 7):
            if resulta[c1][i] & 0x00000200:
                tmp1 = s32(resulta[c1][i] | 0xFFFFFC00)
            else:
                tmp1 = resulta[c1][i]
            if resulta[c2][i] & 0x00000200:
                tmp2 = s32(resulta[c2][i] | 0xFFFFFC00)
            else:
                tmp2 = resulta[c2][i]
        else:
            tmp1 = resulta[c1][i]
            tmp2 = resulta[c2][i]

        diff = abs(tmp1 - tmp2)

        if diff > MAX_TOLERANCE:
            if (i == 2 or i == 6) and not sim_bitmap:
                if resulta[c1][i] + resulta[c1][i + 1] == 0:
                    final_candidate[i // 4] = c2
                elif resulta[c2][i] + resulta[c2][i + 1] == 0:
                    final_candidate[i // 4] = c1
                else:
                    sim_bitmap |= (1 << i)
            else:
                sim_bitmap |= (1 << i)

    if sim_bitmap == 0:
        for i in range(bound // 4):
            if final_candidate[i] != 0xFF:
                for j in range(i * 4, (i + 1) * 4 - 2):
                    resulta[3][j] = resulta[final_candidate[i]][j]
                result = False
        return result

    if not (sim_bitmap & 0x03):          # path A TX OK
        for i in range(0, 2):
            resulta[3][i] = resulta[c1][i]
    if not (sim_bitmap & 0x0C):          # path A RX OK
        for i in range(2, 4):
            resulta[3][i] = resulta[c1][i]
    if not (sim_bitmap & 0x30):          # path B TX OK (always zero, 1T1R)
        for i in range(4, 6):
            resulta[3][i] = resulta[c1][i]
    if not (sim_bitmap & 0xC0):          # path B RX OK (always zero, 1T1R)
        for i in range(6, 8):
            resulta[3][i] = resulta[c1][i]
    return False


def patha_fill_iqk(dev, iqkok, result, final_candidate, txonly):
    """patha_fill_iqk(): write the chosen TX/RX IQK result into the BB."""
    if final_candidate == 0xFF:
        return
    if not iqkok:
        return
    with tag("patha_fill_iqk"):
        oldval_0 = (rd(dev, R_OFDM0_XA_TX_IQ_IMBALANCE) >> 22) & 0x3FF

        x = result[final_candidate][0] & 0xFFFFFFFF
        if x & 0x00000200:
            x = (x | 0xFFFFFC00) & 0xFFFFFFFF
        prod = (x * oldval_0) & 0xFFFFFFFF          # u32 arithmetic
        tx0_a = prod >> 8
        set_bb(dev, R_OFDM0_XA_TX_IQ_IMBALANCE, 0x3FF, tx0_a, const=False)
        set_bb(dev, R_OFDM0_ECCA_THRESHOLD, 1 << 31, (prod >> 7) & 0x1, const=False)

        y = result[final_candidate][1]
        if y & 0x00000200:
            y = s32(y | 0xFFFFFC00)
        prod_y = ((y & 0xFFFFFFFF) * oldval_0) & 0xFFFFFFFF
        tx0_c = prod_y >> 8
        set_bb(dev, R_OFDM0_XC_TX_AFE, 0xF0000000, (tx0_c & 0x3C0) >> 6, const=False)
        set_bb(dev, R_OFDM0_XA_TX_IQ_IMBALANCE, 0x003F0000, tx0_c & 0x3F, const=False)
        set_bb(dev, R_OFDM0_ECCA_THRESHOLD, 1 << 29, (prod_y >> 7) & 0x1, const=False)

        if txonly:
            _log("patha_fill_iqk only Tx OK")
            return

        reg = result[final_candidate][2]
        set_bb(dev, R_OFDM0_XA_RX_IQ_IMBALANCE, 0x3FF, reg, const=False)
        reg = result[final_candidate][3] & 0x3F
        set_bb(dev, R_OFDM0_XA_RX_IQ_IMBALANCE, 0xFC00, reg, const=False)
        reg = (result[final_candidate][3] >> 6) & 0xF
        set_bb(dev, R_OFDM0_RX_IQ_EXT_ANTA, 0xF0000000, reg, const=False)


def right_chnl_place_for_iqk(chnl):
    """ODM_GetRightChnlPlaceforIQK()."""
    if chnl > 14:
        for place in range(14, len(IQK_CHANNEL_ALL)):
            if IQK_CHANNEL_ALL[place] == chnl:
                return place - 13
    return 0


def iqk(dev, ch, st=None):
    """PHY_IQCalibrate_8188E(adapt, recovery = false)."""
    st = st if st is not None else IQK_STATE
    result = _new_result()
    final_candidate = 0xFF
    pathaok = False
    pathbok = False
    is12simular = False
    is13simular = False
    is23simular = False

    for i in range(3):
        iqk_one_pass(dev, st, result, i)

        if i == 1:
            is12simular = simularity_compare(result, 0, 1)
            if is12simular:
                final_candidate = 0
                break

        if i == 2:
            is13simular = simularity_compare(result, 0, 2)
            if is13simular:
                final_candidate = 0
                break
            is23simular = simularity_compare(result, 1, 2)
            if is23simular:
                final_candidate = 1
            else:
                final_candidate = 3

    for i in range(4):
        _log("IQK: RegE94=%x RegE9C=%x RegEA4=%x RegEAC=%x "
             "RegEB4=%x RegEBC=%x RegEC4=%x RegECC=%x" % tuple(result[i]))

    RegE94, RegE9C, RegEA4, RegEAC, RegEB4, RegEBC, RegEC4, RegECC = result[3]

    if final_candidate != 0xFF:
        RegE94 = result[final_candidate][0]
        RegE9C = result[final_candidate][1]
        RegEA4 = result[final_candidate][2]
        RegEAC = result[final_candidate][3]
        RegEB4 = result[final_candidate][4]
        RegEBC = result[final_candidate][5]
        RegEC4 = result[final_candidate][6]
        RegECC = result[final_candidate][7]
        IQK_INFO["RegE94"] = RegE94
        IQK_INFO["RegE9C"] = RegE9C
        IQK_INFO["RegEB4"] = RegEB4
        IQK_INFO["RegEBC"] = RegEBC
        pathaok = True
        pathbok = True
    else:
        _log("IQK: FAIL use default value")
        IQK_INFO["RegE94"] = 0x100     # X default value
        IQK_INFO["RegEB4"] = 0x100
        IQK_INFO["RegE9C"] = 0         # Y default value
        IQK_INFO["RegEBC"] = 0

    if RegE94 != 0:
        patha_fill_iqk(dev, pathaok, result, final_candidate, RegEA4 == 0)

    index = right_chnl_place_for_iqk(ch)
    if final_candidate < 4:
        IQK_MATRIX[index] = {"value": list(result[final_candidate]), "done": True}

    # vendor prints this unconditionally, even when nothing was applied
    _log("IQK OK Indexforchannel %d." % index)

    with tag("rtl_iqk"):
        # _PHY_SaveADDARegisters(IQK_BB_REG_92C, IQK_BB_backup_recover, 9)
        for i in range(IQK_BB_REG_NUM):
            IQK_BB_BACKUP_RECOVER[i] = rd(dev, IQK_BB_REG_RECOVER[i])

    applied = (final_candidate != 0xFF and RegE94 != 0)
    if applied and RegEA4 != 0:
        status = "OK"
    elif applied:
        status = "TX-ONLY"
    else:
        status = "FAILED"
    _log("final_candidate=0x%02X pathaok=%d txonly=%d status=%s" %
         (final_candidate, 1 if pathaok else 0, 1 if RegEA4 == 0 else 0, status))
    _log("RegE94=0x%03X RegE9C=0x%03X RegEA4=0x%03X RegEAC=0x%03X (candidate row)"
         % (RegE94, RegE9C, RegEA4, RegEAC))

    return {"ok": applied, "status": status, "final_candidate": final_candidate,
            "pathaok": pathaok, "pathbok": pathbok, "txonly": RegEA4 == 0,
            "index": index, "result": result,
            "RegE94": RegE94, "RegE9C": RegE9C, "RegEA4": RegEA4, "RegEAC": RegEAC}


# ---------------------------------------------------------------------------
# expected register sequences (hand copied from the vendor source; the
# --selftest compares the live trace against these and, when the reference
# tree is present, against the vendor source itself)
# ---------------------------------------------------------------------------
def _expect_pass():
    ops = []
    for r in ADDA_REG:
        ops.append(("r32", r, None, None))
    for r in IQK_MAC_REG[:3]:
        ops.append(("r8", r, None, None))
    ops.append(("r32", IQK_MAC_REG[3], None, None))
    for r in IQK_BB_REG:
        ops.append(("r32", r, None, None))
    ops.append(("w32", ADDA_REG[0], None, 0x0B1B25A0))
    for r in ADDA_REG[1:]:
        ops.append(("w32", r, None, 0x0BDB25A0))
    ops.append(("r32", R_FPGA0_XA_HSSI_PARAMETER1, None, None))
    ops.append(("w32", R_FPGA0_XA_HSSI_PARAMETER1, None, 0x01000100))
    ops.append(("w32", R_FPGA0_XB_HSSI_PARAMETER1, None, 0x01000100))
    ops.append(("rmw", R_FPGA0_RFMOD, 1 << 24, 0x00))
    ops.append(("w32", R_OFDM0_TRX_PATH_ENABLE, None, 0x03A05600))
    ops.append(("w32", R_OFDM0_TR_MUX_PAR, None, 0x000800E4))
    ops.append(("w32", R_FPGA0_XCD_RF_INTERFACE_SW, None, 0x22204000))
    ops.append(("rmw", R_FPGA0_XAB_RF_INTERFACE_SW, 1 << 10, 0x01))
    ops.append(("rmw", R_FPGA0_XAB_RF_INTERFACE_SW, 1 << 26, 0x01))
    ops.append(("rmw", R_FPGA0_XA_RF_INTERFACE_OE, 1 << 10, 0x00))
    ops.append(("rmw", R_FPGA0_XB_RF_INTERFACE_OE, 1 << 10, 0x00))
    ops.append(("w8", IQK_MAC_REG[0], None, 0x3F))
    ops.append(("w8", IQK_MAC_REG[1], None, "x"))
    ops.append(("w8", IQK_MAC_REG[2], None, "x"))
    ops.append(("w8", IQK_MAC_REG[3], None, "x"))
    ops.append(("w32", R_CONFIG_ANT_A, None, 0x0F600000))
    ops.append(("w32", R_FPGA0_IQK, None, 0x80800000))
    ops.append(("w32", R_TX_IQK, None, 0x01007C00))
    ops.append(("w32", R_RX_IQK, None, 0x81004800))
    ops.append(("r32", R_TX_POWER_BEFORE_IQK_A, None, None))
    ops.append(("r32", R_TX_POWER_AFTER_IQK_A, None, None))
    ops.append(("r32", R_RX_POWER_BEFORE_IQK_A_2, None, None))
    ops.append(("r32", R_RX_POWER_AFTER_IQK_A_2, None, None))
    ops.append(("w32", R_FPGA0_IQK, None, 0x00000000))
    ops.append(("w32", R_FPGA0_XA_HSSI_PARAMETER1, None, 0x01000000))
    ops.append(("w32", R_FPGA0_XB_HSSI_PARAMETER1, None, 0x01000000))
    for r in ADDA_REG:
        ops.append(("w32", r, None, "x"))
    for r in IQK_MAC_REG[:3]:
        ops.append(("w8", r, None, "x"))
    ops.append(("w32", IQK_MAC_REG[3], None, "x"))
    for r in IQK_BB_REG:
        ops.append(("w32", r, None, "x"))
    ops.append(("w32", R_FPGA0_XA_LSSI_PARAMETER, None, 0x00032ED3))
    ops.append(("w32", R_TX_IQK_TONE_A, None, 0x01008C00))
    ops.append(("w32", R_RX_IQK_TONE_A, None, 0x01008C00))
    return ops


EXPECT_TX = [
    ("w32", R_TX_IQK_TONE_A, None, 0x10008C1C),
    ("w32", R_RX_IQK_TONE_A, None, 0x30008C1C),
    ("w32", R_TX_IQK_PI_A, None, 0x8214032A),
    ("w32", R_RX_IQK_PI_A, None, 0x28160000),
    ("w32", R_IQK_AGC_RSP, None, 0x00462911),
    ("w32", R_IQK_AGC_PTS, None, 0xF9000000),
    ("w32", R_IQK_AGC_PTS, None, 0xF8000000),
    ("delay", 0, None, IQK_DELAY_TIME_88E),
    ("r32", R_RX_POWER_AFTER_IQK_A_2, None, None),
    ("r32", R_TX_POWER_BEFORE_IQK_A, None, None),
    ("r32", R_TX_POWER_AFTER_IQK_A, None, None),
    ("r32", R_RX_POWER_BEFORE_IQK_A_2, None, None),
]

EXPECT_RX = [
    ("w32", R_FPGA0_IQK, None, 0x00000000),
    ("rf", RF_WE_LUT, None, 0x800A0),
    ("rf", RF_RCK_OS, None, 0x30000),
    ("rf", RF_TXPA_G1, None, 0x0000F),
    ("rf", RF_TXPA_G2, None, 0xF117B),
    ("rf", RF_0XDF, None, 0x980),
    ("rf", RF_0X56, None, 0x51000),
    ("w32", R_FPGA0_IQK, None, 0x80800000),
    ("w32", R_TX_IQK, None, 0x01007C00),
    ("w32", R_RX_IQK, None, 0x81004800),
    ("w32", R_TX_IQK_TONE_A, None, 0x10008C1C),
    ("w32", R_RX_IQK_TONE_A, None, 0x30008C1C),
    ("w32", R_TX_IQK_PI_A, None, 0x82160C1F),
    ("w32", R_RX_IQK_PI_A, None, 0x28160000),
    ("w32", R_IQK_AGC_RSP, None, 0x0046A911),
    ("w32", R_IQK_AGC_PTS, None, 0xF9000000),
    ("w32", R_IQK_AGC_PTS, None, 0xF8000000),
    ("delay", 0, None, IQK_DELAY_TIME_88E),
    ("r32", R_RX_POWER_AFTER_IQK_A_2, None, None),
    ("r32", R_TX_POWER_BEFORE_IQK_A, None, None),
    ("r32", R_TX_POWER_AFTER_IQK_A, None, None),
    ("w32", R_TX_IQK, None, "x"),
    ("w32", R_FPGA0_IQK, None, 0x00000000),
    ("rf", RF_WE_LUT, None, 0x800A0),
    ("rf", RF_RCK_OS, None, 0x30000),
    ("rf", RF_TXPA_G1, None, 0x0000F),
    ("rf", RF_TXPA_G2, None, 0xF7FFA),
    ("w32", R_FPGA0_IQK, None, 0x80800000),
    ("w32", R_RX_IQK, None, 0x01004800),
    ("w32", R_TX_IQK_TONE_A, None, 0x38008C1C),
    ("w32", R_RX_IQK_TONE_A, None, 0x18008C1C),
    ("w32", R_TX_IQK_PI_A, None, 0x82160C05),
    ("w32", R_RX_IQK_PI_A, None, 0x28160C1F),
    ("w32", R_IQK_AGC_RSP, None, 0x0046A911),
    ("w32", R_IQK_AGC_PTS, None, 0xF9000000),
    ("w32", R_IQK_AGC_PTS, None, 0xF8000000),
    ("delay", 0, None, IQK_DELAY_TIME_88E),
    ("r32", R_RX_POWER_AFTER_IQK_A_2, None, None),
    ("r32", R_TX_POWER_BEFORE_IQK_A, None, None),
    ("r32", R_TX_POWER_AFTER_IQK_A, None, None),
    ("r32", R_RX_POWER_BEFORE_IQK_A_2, None, None),
    ("w32", R_FPGA0_IQK, None, 0x00000000),
    ("rf", RF_0XDF, None, 0x180),
]

EXPECT_FILL = [
    ("r32", R_OFDM0_XA_TX_IQ_IMBALANCE, None, None),
    ("rmw", R_OFDM0_XA_TX_IQ_IMBALANCE, 0x3FF, "x"),
    ("rmw", R_OFDM0_ECCA_THRESHOLD, 1 << 31, "x"),
    ("rmw", R_OFDM0_XC_TX_AFE, 0xF0000000, "x"),
    ("rmw", R_OFDM0_XA_TX_IQ_IMBALANCE, 0x003F0000, "x"),
    ("rmw", R_OFDM0_ECCA_THRESHOLD, 1 << 29, "x"),
    ("rmw", R_OFDM0_XA_RX_IQ_IMBALANCE, 0x3FF, "x"),
    ("rmw", R_OFDM0_XA_RX_IQ_IMBALANCE, 0xFC00, "x"),
    ("rmw", R_OFDM0_RX_IQ_EXT_ANTA, 0xF0000000, "x"),
]

EXPECT_TOP = [("r32", r, None, None) for r in IQK_BB_REG_RECOVER]

EXPECT_PASS = _expect_pass()


def op_key(o):
    return (o["kind"], o["reg"], o["mask"], o["value"] if o["const"] else "x")


def ops_equal(got, want):
    return [op_key(o) for o in got] == [tuple(w) for w in want]


def first_diff(got, want):
    g = [op_key(o) for o in got]
    w = [tuple(x) for x in want]
    for i in range(max(len(g), len(w))):
        a = g[i] if i < len(g) else None
        b = w[i] if i < len(w) else None
        if a != b:
            return "index %d: got %s want %s" % (i, a, b)
    return "length %d vs %d" % (len(g), len(w))


# ---------------------------------------------------------------------------
# fake device for --selftest
# ---------------------------------------------------------------------------
# register values the repo's bb_phy.bin leaves behind (realistic start state)
BB_TABLE_INIT = {
    0x0800: 0x80040000, 0x0820: 0x01000100, 0x0828: 0x00000000,
    0x0840: 0x00010000, 0x085C: 0x01000014, 0x0860: 0x66F60110,
    0x0864: 0x061F0649, 0x0870: 0x07000760, 0x0874: 0x25004000,
    0x0C04: 0x03A05611, 0x0C08: 0x000000E4, 0x0C14: 0x40000100,
    0x0C4C: 0x007F037F, 0x0C80: 0x390000E4, 0x0CA0: 0x00000000,
    0x0E28: 0x00000000, 0x0E30: 0x1000DC1F, 0x0E34: 0x10008C1F,
    0x0E38: 0x02140102, 0x0E3C: 0x681604C2, 0x0E40: 0x01007C00,
    0x0E44: 0x01004800, 0x0E48: 0xFB000000, 0x0E4C: 0x000028D1,
    0x0E6C: 0x00C00014, 0x0EEC: 0x01C00014,
}
# 0xc80 = 0x390000E4 -> Oldval_0 = (0xc80 >> 22) & 0x3FF = 0xE4
FAKE_OLDVAL_0 = 0xE4


class FakeDev(object):
    """Byte addressed register model behind winusb_probe.control()."""

    def __init__(self, results=None, pi_enable=False):
        self.mem = {}
        self.rf = {}
        self.ops = []
        self.shots = 0
        self.results = results if results else [{"e94": 0x100, "e9c": 0x000,
                                                 "ea4": 0x100, "eac": 0x000}]
        for addr, val in BB_TABLE_INIT.items():
            self.set32(addr, val)
        self.pi_enable = pi_enable
        if not pi_enable:
            # SI mode: bit8 of 0x820 clear (the vendor's own SI value)
            self.set32(0x0820, 0x01000000)
            self.set32(0x0828, 0x00000000)
        self.initial = dict((a, self.get32(a)) for a in
                            set(ADDA_REG) | set(IQK_MAC_REG) | set(IQK_BB_REG) |
                            {0x0820, 0x0828})

    # -- model -----------------------------------------------------------
    def get8(self, addr):
        return self.mem.get(addr, 0)

    def set8(self, addr, val):
        self.mem[addr] = val & 0xFF

    def get32(self, addr):
        return (self.get8(addr) | (self.get8(addr + 1) << 8) |
                (self.get8(addr + 2) << 16) | (self.get8(addr + 3) << 24))

    def set32(self, addr, val):
        for i in range(4):
            self.set8(addr + i, (val >> (8 * i)) & 0xFF)

    def _pass_index(self):
        return max(0, (self.shots - 1) // 3)

    def _result_word(self, reg):
        idx = min(self._pass_index(), len(self.results) - 1)
        r = self.results[idx]
        mid = {0x0E94: r["e94"], 0x0E9C: r["e9c"],
               0x0EA4: r["ea4"], 0x0EAC: r["eac"]}[reg]
        return ((mid & 0x3FF) << 16) | (r.get("eac_bits", 0) if reg == 0x0EAC else 0)

    # -- winusb_probe.control() replacement ------------------------------
    def control(self, dev, req_type, value, length, data=None, timeout_ms=2000):
        self.ops.append((req_type, value, length, data))
        if req_type == 0xC0:
            if length == 4 and value in (0x0E94, 0x0E9C, 0x0EA4, 0x0EAC):
                v = self._result_word(value)
            elif length == 4:
                v = self.get32(value)
            else:
                v = self.get8(value)
            return (v.to_bytes(4, "little")[:length], 0)
        if req_type == 0x40:
            v = int.from_bytes(data, "little")
            if value == 0x0840:
                self.rf[(v >> 20) & 0xFF] = v & 0xFFFFF
            if value == 0x0E48 and v == 0xF8000000:
                self.shots += 1
            if length == 1:
                self.set8(value, v)
            else:
                self.set32(value, v)
            return (None, 0)
        raise AssertionError("bad request type 0x%02X" % req_type)


def install_fake(fake):
    """Route every device access of the ported code into `fake`."""
    phy_stage.control = fake.control
    rf_rw.control = fake.control
    winusb_probe.open_device = lambda path: (fake, 0)


def _traced(fn):
    global OPS
    old = OPS
    OPS = []
    try:
        out = fn()
    finally:
        ops = OPS
        OPS = old
    return out, ops


def _by_tag(ops, name):
    return [o for o in ops if o["tag"] == name]


# ---------------------------------------------------------------------------
# vendor source cross-check (only when the reference tree is available)
# ---------------------------------------------------------------------------
def _ref_roots():
    here = Path(__file__).resolve()
    cands = []
    env = __import__("os").environ.get("WIFIIN_REF")
    if env:
        cands.append(Path(env))
    cands += [here.parent.parent.parent / "ref", here.parent.parent / "ref",
              Path("C:/llmProj/WifiIn/ref")]
    return cands


def _find_ref(rel):
    for root in _ref_roots():
        p = root / rel
        if p.exists():
            return p
    return None


def _c_defines(text):
    out = {}
    for m in re.finditer(r"#define\s+(\w+)\s+(0x[0-9a-fA-F]+|\d+)", text):
        out[m.group(1)] = int(m.group(2), 0)
    return out


def _strip_comments(src):
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"//[^\n]*", "", src)


def _skip_str(src, i):
    """i points at a quote; return the index just past the literal."""
    q = src[i]
    i += 1
    while i < len(src):
        if src[i] == "\\":
            i += 2
            continue
        if src[i] == q:
            return i + 1
        i += 1
    return i


def _match_pair(src, i, open_ch, close_ch):
    """i points at open_ch; return the index of the matching close_ch."""
    depth = 0
    while i < len(src):
        ch = src[i]
        if ch in "\"'":
            i = _skip_str(src, i)
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _lit(tok):
    """int for a C integer literal, None for an expression."""
    if re.match(r"^(0x[0-9a-fA-F]+|\d+)[uUlL]*$", tok):
        return int(tok.rstrip("uUlL"), 0)
    return None


def _extract_c_function(src, name):
    """Return the body (without the outer braces) of a C function definition."""
    src = _strip_comments(src)
    for m in re.finditer(r"\b%s\s*\(" % re.escape(name), src):
        open_i = src.index("(", m.start())
        close_i = _match_pair(src, open_i, "(", ")")
        if close_i < 0:
            continue
        k = close_i + 1
        while k < len(src) and src[k] in " \t\r\n":
            k += 1
        if k >= len(src) or src[k] != "{":
            continue                      # a call site, not a definition
        end = _match_pair(src, k, "{", "}")
        if end < 0:
            continue
        return src[k + 1:end]
    return None


def _strip_calls(src, name):
    """Remove name(...) calls (balanced parens) plus a trailing semicolon."""
    out = []
    i = 0
    pat = re.compile(r"\b%s\s*\(" % re.escape(name))
    while True:
        m = pat.search(src, i)
        if not m:
            out.append(src[i:])
            break
        out.append(src[i:m.start()])
        open_i = src.index("(", m.start())
        close_i = _match_pair(src, open_i, "(", ")")
        if close_i < 0:
            out.append(src[m.start():])
            break
        i = close_i + 1
        while i < len(src) and src[i] in " \t":
            i += 1
        if i < len(src) and src[i] == ";":
            i += 1
    return "".join(out)


def _vendor_ops(body, names):
    """Ordered (kind, reg, mask, value|"x") ops of a vendor function body."""
    body = _strip_comments(body)
    body = _strip_calls(body, "ODM_RT_TRACE")
    body = _strip_is2t(body)
    ops = []
    pat = re.compile(r"\bODM_(SetBBReg|GetBBReg|SetRFReg|delay_ms)\s*\(")
    pos = 0
    while True:
        m = pat.search(body, pos)
        if not m:
            break
        open_i = body.index("(", m.start())
        close_i = _match_pair(body, open_i, "(", ")")
        if close_i < 0:
            break
        args = _split_args(body[open_i + 1:close_i])
        kind = m.group(1)
        pos = close_i + 1
        if kind == "delay_ms":
            ops.append(("delay", 0, None, names.get(args[0], args[0])))
        elif kind == "SetRFReg":
            reg = _lit(args[2])
            if reg is None:
                reg = names.get(args[2])
            v = _lit(args[4])
            ops.append(("rf", reg, None, v if v is not None else "x"))
        elif kind == "SetBBReg":
            reg = names.get(args[1])
            mask_tok, val_tok = args[2], args[3]
            v = _lit(val_tok)
            v = v if v is not None else "x"
            if mask_tok == "bMaskDWord":
                ops.append(("w32", reg, None, v))
            else:
                mm = re.match(r"^BIT\(?(\d+)\)?$", mask_tok)
                if mm:
                    mask = 1 << int(mm.group(1))
                else:
                    mask = _lit(mask_tok)
                    if mask is None:
                        mask = names.get(mask_tok, mask_tok)
                ops.append(("rmw", reg, mask, v))
        else:                               # GetBBReg
            ops.append(("r32", names.get(args[1]), None, None))
    return ops


def _strip_is2t(body):
    """Drop the `if (is2t) ...` blocks: this port is 1T1R only."""
    out = []
    i = 0
    pat = re.compile(r"\bif\s*\(\s*is2t\s*\)")
    while True:
        m = pat.search(body, i)
        if not m:
            out.append(body[i:])
            break
        out.append(body[i:m.start()])
        j = m.end()
        while j < len(body) and body[j] in " \t\r\n":
            j += 1
        if j < len(body) and body[j] == "{":
            end = _match_pair(body, j, "{", "}")
            j = end + 1 if end >= 0 else len(body)
        else:
            depth = 0
            while j < len(body):
                ch = body[j]
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                elif ch == ";" and depth == 0:
                    j += 1
                    break
                j += 1
        i = j
    return "".join(out)


def check_vendor_source(check, skip):
    """Compare the ported constants/sequences with the vendor C source."""
    iqk_c = _find_ref("rtl8188eu-classic/hal/HalPhyRf_8188e.c")
    reg_h = _find_ref("rtl8188eus/include/Hal8188EPhyReg.h")
    spec_h = _find_ref("rtl8188eu-classic/include/rtl8188e_spec.h")
    rf_h = _find_ref("rtl8188eu-classic/include/HalPhyRf_8188e.h")
    if not (iqk_c and reg_h and spec_h and rf_h):
        skip("vendor source cross-check (reference tree not found)")
        return
    names = {}
    for p in (reg_h, spec_h, rf_h):
        names.update(_c_defines(p.read_text(encoding="latin-1")))
    src = iqk_c.read_text(encoding="latin-1")

    tx = _extract_c_function(src, "phy_PathA_IQK_8188E")
    rx = _extract_c_function(src, "phy_PathA_RxIQK")
    if tx is None or rx is None:
        check(False, "vendor functions phy_PathA_IQK_8188E / phy_PathA_RxIQK found")
        return
    got_tx = _vendor_ops(tx, names)
    got_rx = _vendor_ops(rx, names)
    check(got_tx == [tuple(x) for x in EXPECT_TX],
          "vendor phy_PathA_IQK_8188E op order == ported TX IQK %s" %
          ("" if got_tx == [tuple(x) for x in EXPECT_TX] else first_diff(
              [{"kind": o[0], "reg": o[1], "mask": o[2], "value": o[3],
                "const": o[3] != "x"} for o in got_tx], EXPECT_TX)))
    check(got_rx == [tuple(x) for x in EXPECT_RX],
          "vendor phy_PathA_RxIQK op order == ported RX IQK %s" %
          ("" if got_rx == [tuple(x) for x in EXPECT_RX] else first_diff(
              [{"kind": o[0], "reg": o[1], "mask": o[2], "value": o[3],
                "const": o[3] != "x"} for o in got_rx], EXPECT_RX)))

    cal = _extract_c_function(src, "phy_IQCalibrate_8188E")
    check(cal is not None, "vendor phy_IQCalibrate_8188E found")
    if cal is not None:
        # register tables
        for tab, mine in (("ADDA_REG", ADDA_REG), ("IQK_MAC_REG", IQK_MAC_REG),
                          ("IQK_BB_REG_92C", IQK_BB_REG)):
            m = re.search(r"%s\[[^\]]*\]\s*=\s*\{([^}]*)\}" % tab, cal)
            got = []
            if m:
                for tok in m.group(1).split(","):
                    tok = tok.strip()
                    if tok:
                        got.append(names.get(tok))
            check(got == mine, "vendor %s table == ported table" % tab)

        # constant ops of the pass body, in order, must be a subsequence of
        # the ported pass sequence
        want = [tuple(x) for x in EXPECT_PASS]
        sub = [o for o in _vendor_ops(cal, names)
               if o[0] in ("w32", "rmw", "r32", "r8") and o[1] is not None]
        it = iter(want)
        ok = True
        for o in sub:
            for cand in it:
                if cand == o:
                    break
            else:
                ok = False
                break
        check(ok, "vendor phy_IQCalibrate_8188E constant ops appear in ported order")

        # every ported constant write must exist in the vendor source.  The ADDA
        # turn-on and the PI mode switch live in helper functions and use loop
        # variables, so they are covered by the literal checks below instead.
        body_ops = set(o for o in _vendor_ops(cal, names) if o[3] != "x")
        skip_regs = set(ADDA_REG) | {0x0820, 0x0828}
        missing = [o for o in want
                   if o[0] in ("w32", "rmw") and o[3] != "x"
                   and o[1] not in skip_regs and o not in body_ops]
        check(not missing, "every ported pass constant exists in the vendor source %s"
              % ("" if not missing else str(missing[:3])))

    adda_on = _extract_c_function(src, "_PHY_PathADDAOn")
    check(adda_on is not None and "0x0bdb25a0" in adda_on and "0x0b1b25a0" in adda_on,
          "vendor _PHY_PathADDAOn literals 0x0b1b25a0 / 0x0bdb25a0")
    pi = _extract_c_function(src, "_PHY_PIModeSwitch")
    check(pi is not None and "0x01000100" in pi and "0x01000000" in pi,
          "vendor _PHY_PIModeSwitch literals 0x01000100 / 0x01000000")
    mac = _extract_c_function(src, "_PHY_MACSettingCalibration")
    check(mac is not None and "0x3F" in mac and "BIT3" in mac and "BIT5" in mac,
          "vendor _PHY_MACSettingCalibration 0x3F / BIT3 / BIT5")
    check("0x00032ed3" in src and "0x01008c00" in src,
          "vendor restore literals 0x00032ed3 / 0x01008c00")
    check(names.get("IQK_DELAY_TIME_88E") == IQK_DELAY_TIME_88E,
          "vendor IQK_DELAY_TIME_88E == %d ms" % IQK_DELAY_TIME_88E)
    check("MAX_TOLERANCE\t\t5" in src or "MAX_TOLERANCE 5" in src
          or re.search(r"#define\s+MAX_TOLERANCE\s+5", src) is not None,
          "vendor MAX_TOLERANCE == 5")
    check("!= 0x142" in tx and "!= 0x42" in tx and "BIT28" in tx,
          "vendor TX acceptance (BIT28 / 0x142 / 0x42)")
    check("!= 0x132" in rx and "!= 0x36" in rx and "BIT27" in rx,
          "vendor RX acceptance (BIT27 / 0x132 / 0x36)")


# ---------------------------------------------------------------------------
# C mirror check (src/iqk8188e.c must issue the same register ops)
# ---------------------------------------------------------------------------
C_OP_RE = re.compile(r"^\s*IQK_(W32|W8|RMW|RF|R32|R8|DELAY)\((.*)\);\s*(?:/\*.*\*/)?\s*$")
C_FN_RE = re.compile(r"^(?:static\s+)?int\s+(\w+)\s*\(")


def _split_args(s):
    out = []
    depth = 0
    cur = ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def _is_hex(tok):
    return re.match(r"^0x[0-9A-Fa-f]+[uUlL]*$", tok) is not None


def parse_c_ops(path, defines):
    """{function: [(kind, reg, mask, value|"x"), ...]} from the C mirror."""
    funcs = {}
    cur = None
    for line in path.read_text(encoding="ascii").splitlines():
        m = C_FN_RE.match(line)
        if m:
            cur = m.group(1)
            funcs[cur] = []
            continue
        if line.startswith("}"):
            cur = None
            continue
        if cur is None:
            continue
        m = C_OP_RE.match(line)
        if not m:
            continue
        kind = m.group(1).lower()
        args = _split_args(m.group(2))
        if kind == "delay":
            funcs[cur].append(("delay", 0, None, defines.get("IQK_DELAY_MS", "x")))
            continue
        reg_tok = args[1]
        reg = int(reg_tok.rstrip("uUlL"), 16) if _is_hex(reg_tok) else defines.get(reg_tok)
        if kind in ("r32", "r8"):
            funcs[cur].append((kind, reg, None, None))
            continue
        if kind == "rmw":
            mask_tok = args[2]
            mask = (int(mask_tok.rstrip("uUlL"), 16) if _is_hex(mask_tok)
                    else defines.get(mask_tok))
            val_tok = args[3]
        else:
            mask = None
            val_tok = args[2]
        val = int(val_tok.rstrip("uUlL"), 16) if _is_hex(val_tok) else "x"
        funcs[cur].append((kind, reg, mask, val))
    return funcs


def check_c_mirror(check, skip, py_ops):
    c_path = Path(__file__).resolve().parent.parent / "src" / "iqk8188e.c"
    h_path = Path(__file__).resolve().parent.parent / "src" / "rtl8188.h"
    if not c_path.exists():
        skip("C mirror check (src/iqk8188e.c not found)")
        return
    c_defines = _c_defines(c_path.read_text(encoding="ascii"))
    defines = {}
    if h_path.exists():
        defines.update(_c_defines(h_path.read_text(encoding="latin-1")))
    defines.update(c_defines)
    funcs = parse_c_ops(c_path, defines)

    # every register constant used by the C must equal the Python constant
    bad = []
    for name, val in c_defines.items():
        if not name.startswith(("R_", "RF_", "REG_")):
            continue
        py = globals().get(name)
        if py is None:
            bad.append("%s missing in iqk.py" % name)
        elif py != val:
            bad.append("%s: C 0x%X != py 0x%X" % (name, val, py))
    check(not bad, "C register constants == iqk.py constants %s"
          % ("" if not bad else str(bad[:4])))

    for fn in ("patha_tx_iqk", "patha_rx_iqk", "iqk_one_pass", "patha_fill_iqk",
               "rtl_iqk"):
        want = [op_key(o) for o in py_ops.get(fn, [])]
        got = funcs.get(fn)
        if got is None:
            check(False, "C function %s present" % fn)
            continue
        if got == want:
            check(True, "C %s() register order == iqk.py (%d ops)" % (fn, len(got)))
        else:
            check(False, "C %s() register order == iqk.py (%s)"
                  % (fn, first_diff(
                      [{"kind": o[0], "reg": o[1], "mask": o[2], "value": o[3],
                        "const": o[3] != "x"} for o in got], want)))


# ---------------------------------------------------------------------------
# self test
# ---------------------------------------------------------------------------
OK_RESULT = [{"e94": 0x100, "e9c": 0x000, "ea4": 0x100, "eac": 0x000}]


def selftest():
    global LOG
    fails = 0
    checks = 0

    def check(cond, msg):
        nonlocal fails, checks
        checks += 1
        print("  %s %s" % ("OK  " if cond else "FAIL", msg))
        if not cond:
            fails += 1

    def skip(msg):
        print("  SKIP %s" % msg)

    old_log = LOG
    LOG = lambda m: None
    try:
        # --- source files must stay ASCII -------------------------------
        print("[1] ascii sources")
        for p in (Path(__file__).resolve(),
                  Path(__file__).resolve().parent.parent / "src" / "iqk8188e.c"):
            if not p.exists():
                skip("%s present" % p.name)
                continue
            try:
                p.read_bytes().decode("ascii")
                check(True, "%s is pure ASCII" % p.name)
            except UnicodeDecodeError as ex:
                check(False, "%s is pure ASCII (%s)" % (p.name, ex))

        # --- TX IQK ------------------------------------------------------
        print("[2] path A TX IQK (phy_PathA_IQK_8188E)")
        fake = FakeDev(results=OK_RESULT)
        install_fake(fake)
        r, ops = _traced(lambda: patha_tx_iqk(fake))
        check(r == 0x01, "TX IQK accepted with clean read-back (0x%02X)" % r)
        check(ops_equal(ops, EXPECT_TX),
              "TX IQK op order == vendor (%d ops)%s" %
              (len(ops), "" if ops_equal(ops, EXPECT_TX) else " " + first_diff(ops, EXPECT_TX)))

        # --- RX IQK ------------------------------------------------------
        print("[3] path A RX IQK (phy_PathA_RxIQK)")
        fake = FakeDev(results=OK_RESULT)
        install_fake(fake)
        r, ops = _traced(lambda: patha_rx_iqk(fake))
        check(r == 0x03, "RX IQK accepted with clean read-back (0x%02X)" % r)
        check(ops_equal(ops, EXPECT_RX),
              "RX IQK op order == vendor (%d ops)%s" %
              (len(ops), "" if ops_equal(ops, EXPECT_RX) else " " + first_diff(ops, EXPECT_RX)))

        # --- acceptance criterion ----------------------------------------
        print("[4] acceptance criterion")
        cases = [
            ("0xeac BIT28 set", {"e94": 0x100, "e9c": 0x000, "ea4": 0x100,
                                 "eac": 0x000, "eac_bits": 1 << 28}, 0x00, 0x00),
            ("0xe94 mid == 0x142", {"e94": 0x142, "e9c": 0x000, "ea4": 0x100,
                                    "eac": 0x000}, 0x00, 0x00),
            ("0xe9c mid == 0x42", {"e94": 0x100, "e9c": 0x042, "ea4": 0x100,
                                   "eac": 0x000}, 0x00, 0x00),
            ("0xeac BIT27 set", {"e94": 0x100, "e9c": 0x000, "ea4": 0x100,
                                 "eac": 0x000, "eac_bits": 1 << 27}, 0x01, 0x01),
            ("0xea4 mid == 0x132", {"e94": 0x100, "e9c": 0x000, "ea4": 0x132,
                                    "eac": 0x000}, 0x01, 0x01),
            ("0xeac mid == 0x36", {"e94": 0x100, "e9c": 0x000, "ea4": 0x100,
                                   "eac": 0x036}, 0x01, 0x01),
            ("all clean", {"e94": 0x100, "e9c": 0x000, "ea4": 0x100,
                           "eac": 0x000}, 0x01, 0x03),
        ]
        for label, res, want_tx, want_rx in cases:
            f = FakeDev(results=[res])
            install_fake(f)
            tx = patha_tx_iqk(f)
            rx = patha_rx_iqk(f)
            check(tx == want_tx and rx == want_rx,
                  "%s -> tx=0x%02X rx=0x%02X (want 0x%02X/0x%02X)"
                  % (label, tx, rx, want_tx, want_rx))

        # --- one pass ----------------------------------------------------
        print("[5] one IQK pass (phy_IQCalibrate_8188E)")
        def run_pass(t):
            f = FakeDev(results=OK_RESULT)
            install_fake(f)
            st = IQKState()
            res = _new_result()
            _, o = _traced(lambda: iqk_one_pass(f, st, res, t))
            return _by_tag(o, "iqk_one_pass"), res, f, st

        ops0, res0, fake0, st0 = run_pass(0)
        ops2, res2, fake2, st2 = run_pass(2)
        # the pass body saves at t == 0 and restores at t != 0, so the vendor
        # source order is: everything of pass 0 (save + setup + one-shots) and
        # then whatever pass 2 does after the "back to BB mode" write
        back = ("w32", R_FPGA0_IQK, None, 0x00000000)
        idx = max(i for i, o in enumerate(ops2) if op_key(o) == back)
        static = ops0 + ops2[idx + 1:]
        check(ops_equal(static, EXPECT_PASS),
              "pass op order == vendor (save + setup + restore, %d ops)%s" %
              (len(static), "" if ops_equal(static, EXPECT_PASS)
               else " " + first_diff(static, EXPECT_PASS)))
        check(res0[0] == [0x100, 0x000, 0x100, 0x000, 0, 0, 0, 0],
              "pass 0 result row == (0x100, 0, 0x100, 0)")
        check(fake0.shots == 3, "pass 0 issues 3 one-shots (got %d)" % fake0.shots)
        check(st0.bRfPiEnable == 0, "bRfPiEnable read from 0x820 bit8")

        # --- fill --------------------------------------------------------
        print("[6] patha_fill_iqk")
        f = FakeDev(results=OK_RESULT)
        install_fake(f)
        res = _new_result()
        res[0] = [0x120, 0x100, 0x155, 0x2A9, 0, 0, 0, 0]
        _, ops = _traced(lambda: patha_fill_iqk(f, True, res, 0, False))
        check(ops_equal(ops, EXPECT_FILL),
              "fill op order == vendor (%d ops)%s" %
              (len(ops), "" if ops_equal(ops, EXPECT_FILL) else " " + first_diff(ops, EXPECT_FILL)))
        # Oldval_0 = (0xc80 >> 22) & 0x3FF = 0xE4 (bb_phy.bin value 0x390000E4)
        #   TX0_A = (0x120 * 0xE4) >> 8        = 0x100
        #   TX0_C = (0x100 * 0xE4) >> 8        = 0x0E4
        c80 = f.get32(R_OFDM0_XA_TX_IQ_IMBALANCE)
        c84 = f.get32(R_OFDM0_XC_TX_AFE)
        c4c = f.get32(R_OFDM0_ECCA_THRESHOLD)
        c14 = f.get32(R_OFDM0_XA_RX_IQ_IMBALANCE)
        ca0 = f.get32(R_OFDM0_RX_IQ_EXT_ANTA)
        check((c80 & 0x3FF) == 0x100, "0xc80[9:0] = (X * Oldval_0) >> 8 = 0x100")
        check(((c80 >> 16) & 0x3F) == 0x24, "0xc80[21:16] = TX0_C & 0x3F = 0x24")
        check(((c84 >> 28) & 0xF) == 3, "0xc84[31:28] = (TX0_C & 0x3C0) >> 6 = 3")
        check(((c4c >> 31) & 1) == 1 and ((c4c >> 29) & 1) == 0,
              "0xc4c BIT31/BIT29 = ((X|Y) * Oldval_0 >> 7) & 1")
        check((c14 & 0x3FF) == 0x155 and ((c14 >> 10) & 0x3F) == 0x29,
              "0xc14 = result[2] / result[3] & 0x3F")
        check(((ca0 >> 28) & 0xF) == 0xA, "0xca0[31:28] = (result[3] >> 6) & 0xF = 0xA")

        # negative X must stay inside the 0x3FF field (masked SetBBReg)
        f = FakeDev(results=OK_RESULT)
        install_fake(f)
        before = f.get32(R_OFDM0_XA_TX_IQ_IMBALANCE)
        res = _new_result()
        res[0] = [0x3F0, 0x3E0, 0x100, 0x000, 0, 0, 0, 0]   # X = -16, Y = -32
        patha_fill_iqk(f, True, res, 0, False)
        after = f.get32(R_OFDM0_XA_TX_IQ_IMBALANCE)
        check((after & ~0x003F03FF) == (before & ~0x003F03FF),
              "negative X does not spill outside 0xc80[9:0]/[21:16]")
        x = 0x3F0 | 0xFFFFFC00
        prod = (x * FAKE_OLDVAL_0) & 0xFFFFFFFF
        check((after & 0x3FF) == ((prod >> 8) & 0x3FF),
              "negative X writes the low 10 bits of (X * Oldval_0) >> 8")

        # --- full run ----------------------------------------------------
        print("[7] full IQK run (PHY_IQCalibrate_8188E)")
        f = FakeDev(results=OK_RESULT)
        install_fake(f)
        msgs = []
        LOG = msgs.append
        res, ops = _traced(lambda: iqk(f, 1, IQKState()))
        LOG = lambda m: None
        check(res["ok"] and res["status"] == "OK",
              "verdict OK (candidate 0x%02X)" % res["final_candidate"])
        check(res["final_candidate"] == 0, "final_candidate == 0 (passes 0/1 similar)")
        check(res["result"][0] == [0x100, 0x000, 0x100, 0x000, 0, 0, 0, 0],
              "result table row 0 == (0x100, 0, 0x100, 0)")
        check(f.shots == 6, "2 passes x 3 one-shots (got %d)" % f.shots)
        check(ops_equal(ops[-9:], EXPECT_TOP), "IQK_BB_backup_recover saved last (9 reads)")
        check(ops_equal(_by_tag(ops, "patha_fill_iqk"), EXPECT_FILL),
              "result filled into 0xc80/0xc84/0xc14/0xca0")
        check(any("IQK OK Indexforchannel 0." in m for m in msgs),
              "vendor line 'IQK OK Indexforchannel 0.' printed")
        check(IQK_MATRIX.get(0, {}).get("done") is True and
              IQK_MATRIX[0]["value"][:4] == [0x100, 0x000, 0x100, 0x000],
              "IQK matrix slot for the channel stored")

        writes = set(o["reg"] for o in ops if o["kind"] in ("w32", "w8", "rmw"))
        check(writes <= ALLOWED_WRITES,
              "only vendor-written registers touched (extra: %s)"
              % sorted(writes - ALLOWED_WRITES))
        check(R_FPGA0_XA_LSSI_PARAMETER in writes,
              "RF 3-wire writes go through 0x840")

        restored = True
        for reg, val in f.initial.items():
            if reg in (0x0820, 0x0828):
                continue
            if f.get32(reg) != val:
                restored = False
        check(restored, "ADDA / MAC / BB registers restored to their saved values")
        check(f.get32(0x0820) == 0x01000000 and f.get32(0x0828) == 0x01000000,
              "PI mode switched back to SI (0x820/0x828 = 0x01000000)")
        check(f.get32(R_FPGA0_IQK) == 0 and f.get32(R_TX_IQK_TONE_A) == 0x01008C00
              and f.get32(R_RX_IQK_TONE_A) == 0x01008C00,
              "0xe28 = 0 and 0xe30/0xe34 reloaded with the IQC default")
        check(f.rf.get(0xDF) == 0x180 and f.rf.get(0x56) == 0x51000
              and f.rf.get(0xEF) == 0x800A0 and f.rf.get(0x30) == 0x30000
              and f.rf.get(0x31) == 0x0000F and f.rf.get(0x32) == 0xF7FFA,
              "RF 0xef/0x30/0x31/0x32/0x56/0xdf left at the vendor's values")
        check(f.rf.get(0x00) == 0x32ED3,
              "vendor 'restore RX initial gain' = RF 0x00 <- 0x32ed3 via 0x840")

        # the IQK clears 0x800 bit24 (bCCKEn) during a pass and restores 0x800
        # from the t == 0 backup: a CCK/OFDM block turned on by _BBTurnOnBlock
        # before the IQK must still be on afterwards
        f = FakeDev(results=OK_RESULT)
        f.set32(0x0800, 0x81040000)          # what rtl_bbturnon() leaves behind
        install_fake(f)
        res, ops = _traced(lambda: iqk(f, 1, IQKState()))
        check(f.get32(0x0800) == 0x81040000,
              "0x800 bCCKEn|bOFDMEn from _BBTurnOnBlock survive the IQK")

        # --- failure paths -----------------------------------------------
        print("[8] failure paths")
        f = FakeDev(results=[{"e94": 0x142, "e9c": 0x000, "ea4": 0x100, "eac": 0x000}])
        install_fake(f)
        msgs = []
        LOG = msgs.append
        res, ops = _traced(lambda: iqk(f, 1, IQKState()))
        LOG = lambda m: None
        check(not res["ok"] and res["status"] == "FAILED",
              "TX IQK rejected (0xe94 mid == 0x142) -> verdict FAILED")
        check(f.shots == 8, "retries: 2 passes x (2 TX + 2 RX) one-shots (got %d)" % f.shots)
        check(not [o for o in ops if o["kind"] in ("w32", "rmw") and
                   o["reg"] in (R_OFDM0_XA_TX_IQ_IMBALANCE, R_OFDM0_XC_TX_AFE,
                                R_OFDM0_XA_RX_IQ_IMBALANCE, R_OFDM0_RX_IQ_EXT_ANTA)],
              "nothing written to the IQ result registers when IQK fails")

        f = FakeDev(results=[{"e94": 0x100, "e9c": 0x000, "ea4": 0x132, "eac": 0x000}])
        install_fake(f)
        res, ops = _traced(lambda: iqk(f, 1, IQKState()))
        check(res["ok"] and res["status"] == "TX-ONLY" and res["txonly"],
              "RX IQK rejected (0xea4 mid == 0x132) -> TX only fill")
        check(ops_equal(_by_tag(ops, "patha_fill_iqk"), EXPECT_FILL[:6]),
              "txonly fill writes the 6 TX ops only")

        # --- similarity compare ------------------------------------------
        print("[9] phy_SimularityCompare_8188E")
        r = _new_result()
        r[0] = [0x100, 0x000, 0x100, 0x000, 0, 0, 0, 0]
        r[1] = [0x101, 0x001, 0x101, 0x001, 0, 0, 0, 0]
        check(simularity_compare(r, 0, 1) is True, "tolerance 1 <= 5 -> similar")
        r = _new_result()
        r[0] = [0x100, 0x000, 0x100, 0x000, 0, 0, 0, 0]
        r[1] = [0x110, 0x010, 0x100, 0x000, 0, 0, 0, 0]
        check(simularity_compare(r, 0, 1) is False, "TX delta 16 > 5 -> not similar")
        r = _new_result()
        r[0] = [0x100, 0x000, 0x100, 0x000, 0, 0, 0, 0]
        r[1] = [0x100, 0x000, 0x120, 0x010, 0, 0, 0, 0]
        check(simularity_compare(r, 0, 1) is False, "RX delta 32 > 5 -> not similar")
        r = _new_result()
        r[0] = [0x100, 0x3F0, 0x100, 0x000, 0, 0, 0, 0]
        r[1] = [0x100, 0x010, 0x100, 0x000, 0, 0, 0, 0]
        check(simularity_compare(r, 0, 1) is False,
              "Y compared as signed 10-bit (-16 vs 16 -> delta 32)")

        # drift across passes: pass 0 and 2 agree, pass 1 differs
        f = FakeDev(results=[{"e94": 0x100, "e9c": 0x000, "ea4": 0x100, "eac": 0x000},
                             {"e94": 0x110, "e9c": 0x010, "ea4": 0x100, "eac": 0x000},
                             {"e94": 0x100, "e9c": 0x000, "ea4": 0x100, "eac": 0x000}])
        install_fake(f)
        res, ops = _traced(lambda: iqk(f, 1, IQKState()))
        check(res["final_candidate"] == 0 and res["ok"],
              "3 passes, is13simular -> candidate 0 (got 0x%02X)" % res["final_candidate"])
        check(f.shots == 9, "3 passes x 3 one-shots (got %d)" % f.shots)

        # --- PI mode already enabled --------------------------------------
        print("[10] PI mode already enabled (0x820 bit8 = 1, real bb_phy.bin state)")
        f = FakeDev(results=OK_RESULT, pi_enable=True)
        install_fake(f)
        res, ops = _traced(lambda: iqk(f, 1, IQKState()))
        check(res["ok"], "verdict OK with PI mode already on")
        check(not [o for o in ops if o["kind"] == "w32" and o["reg"] in (0x0820, 0x0828)],
              "no 0x820/0x828 writes when bRfPiEnable == 1")
        check(f.get32(0x0820) == 0x01000100 and f.get32(0x0828) == 0x00000000,
              "0x820/0x828 untouched")
        check(all(f.get32(r) == v for r, v in f.initial.items()),
              "all saved registers restored")

        # --- channel index ------------------------------------------------
        print("[11] ODM_GetRightChnlPlaceforIQK")
        check(right_chnl_place_for_iqk(1) == 0 and right_chnl_place_for_iqk(14) == 0,
              "2.4 GHz channels map to slot 0")
        check(right_chnl_place_for_iqk(36) == 1 and right_chnl_place_for_iqk(163) == 44
              and right_chnl_place_for_iqk(165) == 45,
              "5 GHz channels map to slot 1..45 (36->1, 163->44, 165->45)")
        check(right_chnl_place_for_iqk(15) == 0,
              "a channel outside the vendor table -> slot 0")

        # --- vendor source ------------------------------------------------
        print("[12] vendor source cross-check")
        check_vendor_source(check, skip)

        # --- C mirror -----------------------------------------------------
        print("[13] C mirror (src/iqk8188e.c)")
        py_ops = {
            "patha_tx_iqk": [o for o in _traced_tx()],
            "patha_rx_iqk": [o for o in _traced_rx()],
            "iqk_one_pass": static,
            "patha_fill_iqk": _traced_fill(),
            "rtl_iqk": [{"kind": "r32", "reg": r, "mask": None, "value": None,
                         "const": True, "tag": "rtl_iqk"} for r in IQK_BB_REG_RECOVER],
        }
        check_c_mirror(check, skip, py_ops)

        # --- _BBTurnOnBlock in the C chain -------------------------------
        print("[14] rtl_bbturnon + stage order (src/phy8188e.c)")
        src_dir = Path(__file__).resolve().parent.parent / "src"
        phy_c = src_dir / "phy8188e.c"
        hdr = src_dir / "rtl8188.h"
        if not phy_c.exists() or not hdr.exists():
            skip("src/phy8188e.c / src/rtl8188.h not found")
        else:
            txt = phy_c.read_text(encoding="latin-1")
            body = _extract_c_function(txt, "rtl_bbturnon")
            check(body is not None and "0x0800" in body and
                  "0x01000000" in body and "0x02000000" in body,
                  "rtl_bbturnon() = 0x800 |= bCCKEn(0x1000000) | bOFDMEn(0x2000000)")
            bring = _extract_c_function(txt, "rtl_bringup")
            order_ok = (bring is not None and
                        bring.index("rtl_set_channel") < bring.index("rtl_bbturnon") <
                        bring.index("rtl_iqk"))
            check(order_ok, "rtl_bringup: set_channel -> bbturnon -> iqk")
            htxt = hdr.read_text(encoding="latin-1")
            check("int rtl_bbturnon(rtl_dev *d);" in htxt and
                  "int rtl_iqk(rtl_dev *d, int ch);" in htxt,
                  "rtl8188.h declares rtl_bbturnon() and rtl_iqk()")

        # --- CLI ----------------------------------------------------------
        print("[15] command line")
        import contextlib
        import io
        old_argv = sys.argv
        for label, results, want_rc, want_txt in (
                ("good run", OK_RESULT, 0, "verdict: OK"),
                ("rejected run", [{"e94": 0x142, "e9c": 0x000, "ea4": 0x100,
                                   "eac": 0x000}], 1, "verdict: FAILED")):
            f = FakeDev(results=results)
            install_fake(f)
            buf = io.StringIO()
            sys.argv = ["iqk.py", "1"]
            try:
                with contextlib.redirect_stdout(buf):
                    rc = main()
            finally:
                sys.argv = old_argv
            check(rc == want_rc and want_txt in buf.getvalue(),
                  "iqk.py <channel> on a %s -> rc=%d '%s'" % (label, rc, want_txt))
    finally:
        LOG = old_log

    print("[%s] iqk selftest (%d checks, %d failed)" %
          ("PASS" if fails == 0 else "FAIL", checks, fails))
    return 0 if fails == 0 else 1


def _traced_tx():
    f = FakeDev(results=OK_RESULT)
    install_fake(f)
    _, ops = _traced(lambda: patha_tx_iqk(f))
    return ops


def _traced_rx():
    f = FakeDev(results=OK_RESULT)
    install_fake(f)
    _, ops = _traced(lambda: patha_rx_iqk(f))
    return ops


def _traced_fill():
    f = FakeDev(results=OK_RESULT)
    install_fake(f)
    res = _new_result()
    res[0] = [0x100, 0x000, 0x100, 0x000, 0, 0, 0, 0]
    _, ops = _traced(lambda: patha_fill_iqk(f, True, res, 0, False))
    return ops


# ---------------------------------------------------------------------------
# command line
# ---------------------------------------------------------------------------
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in argv:
        return selftest()
    if not argv:
        print("usage: iqk.py <channel> [--selftest]")
        return 2
    try:
        ch = int(argv[0], 0)
    except ValueError:
        print("[x] bad channel %r" % argv[0])
        return 2

    dev, err = winusb_probe.open_device(winusb_probe.DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2

    print("[iqk] channel %d (matrix slot %d)" % (ch, right_chnl_place_for_iqk(ch)))
    try:
        res = iqk(dev, ch)
    except OSError as ex:
        print("[x] aborted: %s" % ex)
        return 3
    print("[iqk] verdict: %s" % res["status"])
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
