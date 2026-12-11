/* iqk8188e.c -- RTL8188E path-A IQK (TX IQK + RX IQK), 1T1R.
 *
 * C mirror of tools/iqk.py.  Port of hal/HalPhyRf_8188e.c from
 * ref/rtl8188eu-classic (path A only, is2t = false, mp_mode = 0 so
 * retryCount = 2):
 *
 *     phy_PathA_IQK_8188E         -> patha_tx_iqk()
 *     phy_PathA_RxIQK             -> patha_rx_iqk()
 *     phy_IQCalibrate_8188E       -> iqk_one_pass()
 *     phy_SimularityCompare_8188E -> simularity_compare()
 *     patha_fill_iqk              -> patha_fill_iqk()
 *     PHY_IQCalibrate_8188E       -> rtl_iqk()
 *
 * Register order is identical to the Python version, op for op (the offline
 * selftest in tools/iqk.py --selftest parses this file and compares it with
 * the Python trace and with the vendor source).
 *
 * Only the rtl_* API from rtl8188.h is used.  ASCII only.
 *
 * Two deliberate deviations from the classic tree, both reported to the lead:
 *   1. ODM_SetBBReg() masks the shifted data with BitMask.  The classic tree
 *      (hal/rtl8188e_phycfg.c:126) does not mask, so a negative TX IQK result
 *      would spill into 0xc80[23:8] (TX IQ imbalance B/C and the OFDM swing
 *      table).  The newer tree (ref/rtl8188eus hal/rtl8188e/rtl8188e_phycfg.c:401)
 *      masks, and that is what is ported here.
 *   2. The debug-only read of rTx_IQK inside an ODM_RT_TRACE() call is not
 *      ported.
 */

#include "rtl8188.h"
#include <stdio.h>

#ifdef _WIN32
#include <windows.h>
static void iqk_msleep(int ms) { Sleep((DWORD)ms); }
#else
#include <unistd.h>
static void iqk_msleep(int ms) { usleep((useconds_t)ms * 1000); }
#endif

/* ---- vendor constants (HalPhyRf_8188e.c / HalPhyRf_8188e.h) ---- */
#define IQK_MAX_TOLERANCE       5
#define IQK_DELAY_MS            10      /* IQK_DELAY_TIME_88E */
#define IQK_RETRY_COUNT         2       /* retryCount for mp_mode != 1 */
#define IQK_ADDA_REG_NUM        16
#define IQK_MAC_REG_NUM         4
#define IQK_BB_REG_NUM          9
#define IQK_MATRIX_REG_NUM      8
#define IQK_MATRIX_SETTINGS_NUM 46      /* 1 + 24 + 21 */

/* ---- register addresses (Hal8188EPhyReg.h / rtl8188e_spec.h) ---- */
#define R_FPGA0_RFMOD               0x0800
#define R_FPGA0_XA_HSSI_PARAMETER1  0x0820
#define R_FPGA0_XB_HSSI_PARAMETER1  0x0828
#define R_FPGA0_XA_LSSI_PARAMETER   0x0840   /* BB_LSSI: RF 3-wire write, path A */
#define R_FPGA0_XCD_SWITCH_CONTROL  0x085C
#define R_FPGA0_XA_RF_INTERFACE_OE  0x0860
#define R_FPGA0_XB_RF_INTERFACE_OE  0x0864
#define R_FPGA0_XAB_RF_INTERFACE_SW 0x0870
#define R_FPGA0_XCD_RF_INTERFACE_SW 0x0874
#define R_CONFIG_ANT_A              0x0B68
#define R_CONFIG_ANT_B              0x0B6C
#define R_OFDM0_TRX_PATH_ENABLE     0x0C04
#define R_OFDM0_TR_MUX_PAR          0x0C08
#define R_OFDM0_XA_RX_IQ_IMBALANCE  0x0C14
#define R_OFDM0_XB_RX_IQ_IMBALANCE  0x0C1C
#define R_OFDM0_ECCA_THRESHOLD      0x0C4C
#define R_OFDM0_AGC_RSSI_TABLE      0x0C78
#define R_OFDM0_XA_TX_IQ_IMBALANCE  0x0C80
#define R_OFDM0_XB_TX_IQ_IMBALANCE  0x0C88
#define R_OFDM0_XC_TX_AFE           0x0C94
#define R_OFDM0_XD_TX_AFE           0x0C9C
#define R_OFDM0_RX_IQ_EXT_ANTA      0x0CA0
#define R_FPGA0_IQK                 0x0E28
#define R_TX_IQK_TONE_A             0x0E30
#define R_RX_IQK_TONE_A             0x0E34
#define R_TX_IQK_PI_A               0x0E38
#define R_RX_IQK_PI_A               0x0E3C
#define R_TX_IQK                    0x0E40
#define R_RX_IQK                    0x0E44
#define R_IQK_AGC_PTS               0x0E48
#define R_IQK_AGC_RSP               0x0E4C
#define R_BLUE_TOOTH                0x0E6C
#define R_RX_WAIT_CCA               0x0E70
#define R_TX_CCK_RFON               0x0E74
#define R_TX_CCK_BBON               0x0E78
#define R_TX_OFDM_RFON              0x0E7C
#define R_TX_OFDM_BBON              0x0E80
#define R_TX_TO_RX                  0x0E84
#define R_TX_TO_TX                  0x0E88
#define R_RX_CCK                    0x0E8C
#define R_TX_POWER_BEFORE_IQK_A     0x0E94
#define R_TX_POWER_AFTER_IQK_A      0x0E9C
#define R_RX_POWER_BEFORE_IQK_A_2   0x0EA4
#define R_RX_POWER_AFTER_IQK_A_2    0x0EAC
#define R_RX_OFDM                   0x0ED0
#define R_RX_WAIT_RIFS              0x0ED4
#define R_RX_TO_RX                  0x0ED8
#define R_STANDBY                   0x0EDC
#define R_SLEEP                     0x0EE0
#define R_PMPD_ANAEN                0x0EEC

/* REG_TXPAUSE (0x0522) comes from rtl8188.h */
#define REG_BCN_CTRL                0x0550
#define REG_BCN_CTRL_1              0x0551
#define REG_GPIO_MUXCFG             0x0040

/* RF registers written by the RX IQK (path A, through 0x840) */
#define RF_WE_LUT                   0xEF
#define RF_RCK_OS                   0x30
#define RF_TXPA_G1                  0x31
#define RF_TXPA_G2                  0x32
#define RF_0XDF                     0xDF
#define RF_0X56                     0x56

/* ---- ODM_SetBBReg(): read-modify-write ---- */
static uint32_t iqk_bit_shift(uint32_t mask)
{
    uint32_t i;

    for (i = 0; i <= 31; i++) {
        if (((mask >> i) & 0x1u) == 1)
            break;
    }
    return i;
}

static int iqk_rmw(rtl_dev *d, uint32_t reg, uint32_t mask, uint32_t val)
{
    uint32_t cur = 0;

    if (rtl_read32(d, reg, &cur)) return -1;
    return rtl_write32(d, reg, (cur & ~mask) | ((val << iqk_bit_shift(mask)) & mask));
}

/* One register operation per source line (parsed by tools/iqk.py --selftest) */
#define IQK_W32(d, reg, val) do { if (rtl_write32((d), (reg), (uint32_t)(val))) return -1; } while (0)
#define IQK_W8(d, reg, val)  do { if (rtl_write8((d), (reg), (uint8_t)(val))) return -1; } while (0)
#define IQK_R32(d, reg, out) do { if (rtl_read32((d), (reg), (out))) return -1; } while (0)
#define IQK_R8(d, reg, out)  do { if (rtl_read8((d), (reg), (out))) return -1; } while (0)
#define IQK_RMW(d, reg, mask, val) do { if (iqk_rmw((d), (reg), (uint32_t)(mask), (uint32_t)(val))) return -1; } while (0)
#define IQK_RF(d, reg, val)  do { if (rtl_write32((d), BB_LSSI, (((uint32_t)(reg) & 0xFFu) << 20) | ((uint32_t)(val) & 0xFFFFFu))) return -1; } while (0)
#define IQK_DELAY() do { iqk_msleep(IQK_DELAY_MS); } while (0)

/* dm_odm->RFCalibrateInfo fields used by the vendor IQK */
typedef struct {
    uint32_t adda_backup[IQK_ADDA_REG_NUM];
    uint32_t mac_backup[IQK_MAC_REG_NUM];
    uint32_t bb_backup[IQK_BB_REG_NUM];
    uint8_t  bRfPiEnable;
} iqk_state;

static iqk_state g_iqk;
static uint32_t  g_iqk_bb_backup_recover[IQK_BB_REG_NUM];
static int32_t   g_iqk_matrix[IQK_MATRIX_SETTINGS_NUM][IQK_MATRIX_REG_NUM];
static uint8_t   g_iqk_matrix_done[IQK_MATRIX_SETTINGS_NUM];

/* phy_PathA_IQK_8188E(): TX IQK.  *res bit0 = 1 => Tx OK. */
static int patha_tx_iqk(rtl_dev *d, uint8_t *res)
{
    uint32_t regeac = 0, regE94 = 0, regE9C = 0, regEA4 = 0;
    uint8_t result = 0x00;

    /* path-A IQK setting */
    IQK_W32(d, R_TX_IQK_TONE_A, 0x10008C1Cu);
    IQK_W32(d, R_RX_IQK_TONE_A, 0x30008C1Cu);
    IQK_W32(d, R_TX_IQK_PI_A, 0x8214032Au);
    IQK_W32(d, R_RX_IQK_PI_A, 0x28160000u);
    /* LO calibration setting */
    IQK_W32(d, R_IQK_AGC_RSP, 0x00462911u);
    /* One shot, path A LOK & IQK */
    IQK_W32(d, R_IQK_AGC_PTS, 0xF9000000u);
    IQK_W32(d, R_IQK_AGC_PTS, 0xF8000000u);
    IQK_DELAY();
    /* Check failed */
    IQK_R32(d, R_RX_POWER_AFTER_IQK_A_2, &regeac);
    IQK_R32(d, R_TX_POWER_BEFORE_IQK_A, &regE94);
    IQK_R32(d, R_TX_POWER_AFTER_IQK_A, &regE9C);
    IQK_R32(d, R_RX_POWER_BEFORE_IQK_A_2, &regEA4);

    if (!(regeac & (1u << 28)) &&
        (((regE94 & 0x03FF0000u) >> 16) != 0x142u) &&
        (((regE9C & 0x03FF0000u) >> 16) != 0x42u))
        result |= 0x01;

    *res = result;
    return 0;
}

/* phy_PathA_RxIQK(): *res bit0 = Tx OK, bit1 = Rx OK. */
static int patha_rx_iqk(rtl_dev *d, uint8_t *res)
{
    uint32_t regeac = 0, regE94 = 0, regE9C = 0, regEA4 = 0, u4tmp;
    uint8_t result = 0x00;

    /* Get TXIMR setting / modify RXIQK mode table */
    IQK_W32(d, R_FPGA0_IQK, 0x00000000u);
    IQK_RF(d, RF_WE_LUT, 0x800A0u);
    IQK_RF(d, RF_RCK_OS, 0x30000u);
    IQK_RF(d, RF_TXPA_G1, 0x0000Fu);
    IQK_RF(d, RF_TXPA_G2, 0xF117Bu);
    /* PA, PAD off */
    IQK_RF(d, RF_0XDF, 0x980u);
    IQK_RF(d, RF_0X56, 0x51000u);
    IQK_W32(d, R_FPGA0_IQK, 0x80800000u);
    /* IQK setting */
    IQK_W32(d, R_TX_IQK, 0x01007C00u);
    IQK_W32(d, R_RX_IQK, 0x81004800u);
    /* path-A IQK setting */
    IQK_W32(d, R_TX_IQK_TONE_A, 0x10008C1Cu);
    IQK_W32(d, R_RX_IQK_TONE_A, 0x30008C1Cu);
    IQK_W32(d, R_TX_IQK_PI_A, 0x82160C1Fu);
    IQK_W32(d, R_RX_IQK_PI_A, 0x28160000u);
    /* LO calibration setting */
    IQK_W32(d, R_IQK_AGC_RSP, 0x0046A911u);
    /* One shot, path A LOK & IQK */
    IQK_W32(d, R_IQK_AGC_PTS, 0xF9000000u);
    IQK_W32(d, R_IQK_AGC_PTS, 0xF8000000u);
    IQK_DELAY();
    /* Check failed */
    IQK_R32(d, R_RX_POWER_AFTER_IQK_A_2, &regeac);
    IQK_R32(d, R_TX_POWER_BEFORE_IQK_A, &regE94);
    IQK_R32(d, R_TX_POWER_AFTER_IQK_A, &regE9C);

    if (!(regeac & (1u << 28)) &&
        (((regE94 & 0x03FF0000u) >> 16) != 0x142u) &&
        (((regE9C & 0x03FF0000u) >> 16) != 0x42u))
        result |= 0x01;
    else {
        *res = result;                 /* if Tx not OK, ignore Rx */
        return 0;
    }

    u4tmp = 0x80007C00u | (regE94 & 0x3FF0000u) | ((regE9C & 0x3FF0000u) >> 16);
    IQK_W32(d, R_TX_IQK, u4tmp);

    /* RX IQK / modify RXIQK mode table 2 */
    IQK_W32(d, R_FPGA0_IQK, 0x00000000u);
    IQK_RF(d, RF_WE_LUT, 0x800A0u);
    IQK_RF(d, RF_RCK_OS, 0x30000u);
    IQK_RF(d, RF_TXPA_G1, 0x0000Fu);
    IQK_RF(d, RF_TXPA_G2, 0xF7FFAu);
    IQK_W32(d, R_FPGA0_IQK, 0x80800000u);
    /* IQK setting */
    IQK_W32(d, R_RX_IQK, 0x01004800u);
    /* path-A IQK setting */
    IQK_W32(d, R_TX_IQK_TONE_A, 0x38008C1Cu);
    IQK_W32(d, R_RX_IQK_TONE_A, 0x18008C1Cu);
    IQK_W32(d, R_TX_IQK_PI_A, 0x82160C05u);
    IQK_W32(d, R_RX_IQK_PI_A, 0x28160C1Fu);
    /* LO calibration setting */
    IQK_W32(d, R_IQK_AGC_RSP, 0x0046A911u);
    /* One shot, path A LOK & IQK */
    IQK_W32(d, R_IQK_AGC_PTS, 0xF9000000u);
    IQK_W32(d, R_IQK_AGC_PTS, 0xF8000000u);
    IQK_DELAY();
    /* Check failed */
    IQK_R32(d, R_RX_POWER_AFTER_IQK_A_2, &regeac);
    IQK_R32(d, R_TX_POWER_BEFORE_IQK_A, &regE94);
    IQK_R32(d, R_TX_POWER_AFTER_IQK_A, &regE9C);
    IQK_R32(d, R_RX_POWER_BEFORE_IQK_A_2, &regEA4);

    /* reload RF 0xdf */
    IQK_W32(d, R_FPGA0_IQK, 0x00000000u);
    IQK_RF(d, RF_0XDF, 0x180u);

    if (!(regeac & (1u << 27)) &&
        (((regEA4 & 0x03FF0000u) >> 16) != 0x132u) &&
        (((regeac & 0x03FF0000u) >> 16) != 0x36u))
        result |= 0x02;

    *res = result;
    return 0;
}

/* phy_IQCalibrate_8188E(): one IQK pass, fills result[t][0..3]. */
static int iqk_one_pass(rtl_dev *d, iqk_state *st, int t, int32_t result[4][8])
{
    uint32_t i, v = 0;
    uint8_t PathAOK = 0, b = 0;

    if (t == 0) {
        /* _PHY_SaveADDARegisters(ADDA_REG, ADDA_backup, IQK_ADDA_REG_NUM) */
        IQK_R32(d, R_FPGA0_XCD_SWITCH_CONTROL, &st->adda_backup[0]);
        IQK_R32(d, R_BLUE_TOOTH, &st->adda_backup[1]);
        IQK_R32(d, R_RX_WAIT_CCA, &st->adda_backup[2]);
        IQK_R32(d, R_TX_CCK_RFON, &st->adda_backup[3]);
        IQK_R32(d, R_TX_CCK_BBON, &st->adda_backup[4]);
        IQK_R32(d, R_TX_OFDM_RFON, &st->adda_backup[5]);
        IQK_R32(d, R_TX_OFDM_BBON, &st->adda_backup[6]);
        IQK_R32(d, R_TX_TO_RX, &st->adda_backup[7]);
        IQK_R32(d, R_TX_TO_TX, &st->adda_backup[8]);
        IQK_R32(d, R_RX_CCK, &st->adda_backup[9]);
        IQK_R32(d, R_RX_OFDM, &st->adda_backup[10]);
        IQK_R32(d, R_RX_WAIT_RIFS, &st->adda_backup[11]);
        IQK_R32(d, R_RX_TO_RX, &st->adda_backup[12]);
        IQK_R32(d, R_STANDBY, &st->adda_backup[13]);
        IQK_R32(d, R_SLEEP, &st->adda_backup[14]);
        IQK_R32(d, R_PMPD_ANAEN, &st->adda_backup[15]);
        /* _PHY_SaveMACRegisters(IQK_MAC_REG, IQK_MAC_backup) */
        IQK_R8(d, REG_TXPAUSE, &b);
        st->mac_backup[0] = b;
        IQK_R8(d, REG_BCN_CTRL, &b);
        st->mac_backup[1] = b;
        IQK_R8(d, REG_BCN_CTRL_1, &b);
        st->mac_backup[2] = b;
        IQK_R32(d, REG_GPIO_MUXCFG, &st->mac_backup[3]);
        /* _PHY_SaveADDARegisters(IQK_BB_REG_92C, IQK_BB_backup, IQK_BB_REG_NUM) */
        IQK_R32(d, R_OFDM0_TRX_PATH_ENABLE, &st->bb_backup[0]);
        IQK_R32(d, R_OFDM0_TR_MUX_PAR, &st->bb_backup[1]);
        IQK_R32(d, R_FPGA0_XCD_RF_INTERFACE_SW, &st->bb_backup[2]);
        IQK_R32(d, R_CONFIG_ANT_A, &st->bb_backup[3]);
        IQK_R32(d, R_CONFIG_ANT_B, &st->bb_backup[4]);
        IQK_R32(d, R_FPGA0_XAB_RF_INTERFACE_SW, &st->bb_backup[5]);
        IQK_R32(d, R_FPGA0_XA_RF_INTERFACE_OE, &st->bb_backup[6]);
        IQK_R32(d, R_FPGA0_XB_RF_INTERFACE_OE, &st->bb_backup[7]);
        IQK_R32(d, R_FPGA0_RFMOD, &st->bb_backup[8]);
    }

    /* _PHY_PathADDAOn(ADDA_REG, true, is2t = false) */
    IQK_W32(d, R_FPGA0_XCD_SWITCH_CONTROL, 0x0B1B25A0u);
    IQK_W32(d, R_BLUE_TOOTH, 0x0BDB25A0u);
    IQK_W32(d, R_RX_WAIT_CCA, 0x0BDB25A0u);
    IQK_W32(d, R_TX_CCK_RFON, 0x0BDB25A0u);
    IQK_W32(d, R_TX_CCK_BBON, 0x0BDB25A0u);
    IQK_W32(d, R_TX_OFDM_RFON, 0x0BDB25A0u);
    IQK_W32(d, R_TX_OFDM_BBON, 0x0BDB25A0u);
    IQK_W32(d, R_TX_TO_RX, 0x0BDB25A0u);
    IQK_W32(d, R_TX_TO_TX, 0x0BDB25A0u);
    IQK_W32(d, R_RX_CCK, 0x0BDB25A0u);
    IQK_W32(d, R_RX_OFDM, 0x0BDB25A0u);
    IQK_W32(d, R_RX_WAIT_RIFS, 0x0BDB25A0u);
    IQK_W32(d, R_RX_TO_RX, 0x0BDB25A0u);
    IQK_W32(d, R_STANDBY, 0x0BDB25A0u);
    IQK_W32(d, R_SLEEP, 0x0BDB25A0u);
    IQK_W32(d, R_PMPD_ANAEN, 0x0BDB25A0u);

    if (t == 0) {
        IQK_R32(d, R_FPGA0_XA_HSSI_PARAMETER1, &v);
        st->bRfPiEnable = (uint8_t)((v >> 8) & 0x1u);
    }
    if (!st->bRfPiEnable) {
        /* _PHY_PIModeSwitch(true): BB to PI mode */
        IQK_W32(d, R_FPGA0_XA_HSSI_PARAMETER1, 0x01000100u);
        IQK_W32(d, R_FPGA0_XB_HSSI_PARAMETER1, 0x01000100u);
    }

    /* BB setting */
    IQK_RMW(d, R_FPGA0_RFMOD, 0x01000000u, 0x00u);
    IQK_W32(d, R_OFDM0_TRX_PATH_ENABLE, 0x03A05600u);
    IQK_W32(d, R_OFDM0_TR_MUX_PAR, 0x000800E4u);
    IQK_W32(d, R_FPGA0_XCD_RF_INTERFACE_SW, 0x22204000u);
    IQK_RMW(d, R_FPGA0_XAB_RF_INTERFACE_SW, 0x00000400u, 0x01u);
    IQK_RMW(d, R_FPGA0_XAB_RF_INTERFACE_SW, 0x04000000u, 0x01u);
    IQK_RMW(d, R_FPGA0_XA_RF_INTERFACE_OE, 0x00000400u, 0x00u);
    IQK_RMW(d, R_FPGA0_XB_RF_INTERFACE_OE, 0x00000400u, 0x00u);

    /* _PHY_MACSettingCalibration() */
    IQK_W8(d, REG_TXPAUSE, 0x3Fu);
    IQK_W8(d, REG_BCN_CTRL, (uint8_t)(st->mac_backup[1] & ~0x08u));
    IQK_W8(d, REG_BCN_CTRL_1, (uint8_t)(st->mac_backup[2] & ~0x08u));
    IQK_W8(d, REG_GPIO_MUXCFG, (uint8_t)(st->mac_backup[3] & ~0x20u));

    /* Page B init (AP or IQK) */
    IQK_W32(d, R_CONFIG_ANT_A, 0x0F600000u);

    /* IQ calibration setting */
    IQK_W32(d, R_FPGA0_IQK, 0x80800000u);
    IQK_W32(d, R_TX_IQK, 0x01007C00u);
    IQK_W32(d, R_RX_IQK, 0x81004800u);

    for (i = 0; i < IQK_RETRY_COUNT; i++) {
        if (patha_tx_iqk(d, &PathAOK)) return -1;
        if (PathAOK == 0x01) {
            IQK_R32(d, R_TX_POWER_BEFORE_IQK_A, &v);
            result[t][0] = (int32_t)((v & 0x3FF0000u) >> 16);
            IQK_R32(d, R_TX_POWER_AFTER_IQK_A, &v);
            result[t][1] = (int32_t)((v & 0x3FF0000u) >> 16);
            break;
        }
    }

    for (i = 0; i < IQK_RETRY_COUNT; i++) {
        if (patha_rx_iqk(d, &PathAOK)) return -1;
        if (PathAOK == 0x03) {
            IQK_R32(d, R_RX_POWER_BEFORE_IQK_A_2, &v);
            result[t][2] = (int32_t)((v & 0x3FF0000u) >> 16);
            IQK_R32(d, R_RX_POWER_AFTER_IQK_A_2, &v);
            result[t][3] = (int32_t)((v & 0x3FF0000u) >> 16);
            break;
        }
    }

    /* Back to BB mode, load original value */
    IQK_W32(d, R_FPGA0_IQK, 0x00000000u);

    if (t != 0) {
        if (!st->bRfPiEnable) {
            /* _PHY_PIModeSwitch(false): back to SI mode */
            IQK_W32(d, R_FPGA0_XA_HSSI_PARAMETER1, 0x01000000u);
            IQK_W32(d, R_FPGA0_XB_HSSI_PARAMETER1, 0x01000000u);
        }
        /* reload_adda_reg(ADDA_REG, ADDA_backup, IQK_ADDA_REG_NUM) */
        IQK_W32(d, R_FPGA0_XCD_SWITCH_CONTROL, st->adda_backup[0]);
        IQK_W32(d, R_BLUE_TOOTH, st->adda_backup[1]);
        IQK_W32(d, R_RX_WAIT_CCA, st->adda_backup[2]);
        IQK_W32(d, R_TX_CCK_RFON, st->adda_backup[3]);
        IQK_W32(d, R_TX_CCK_BBON, st->adda_backup[4]);
        IQK_W32(d, R_TX_OFDM_RFON, st->adda_backup[5]);
        IQK_W32(d, R_TX_OFDM_BBON, st->adda_backup[6]);
        IQK_W32(d, R_TX_TO_RX, st->adda_backup[7]);
        IQK_W32(d, R_TX_TO_TX, st->adda_backup[8]);
        IQK_W32(d, R_RX_CCK, st->adda_backup[9]);
        IQK_W32(d, R_RX_OFDM, st->adda_backup[10]);
        IQK_W32(d, R_RX_WAIT_RIFS, st->adda_backup[11]);
        IQK_W32(d, R_RX_TO_RX, st->adda_backup[12]);
        IQK_W32(d, R_STANDBY, st->adda_backup[13]);
        IQK_W32(d, R_SLEEP, st->adda_backup[14]);
        IQK_W32(d, R_PMPD_ANAEN, st->adda_backup[15]);
        /* _PHY_ReloadMACRegisters() */
        IQK_W8(d, REG_TXPAUSE, (uint8_t)st->mac_backup[0]);
        IQK_W8(d, REG_BCN_CTRL, (uint8_t)st->mac_backup[1]);
        IQK_W8(d, REG_BCN_CTRL_1, (uint8_t)st->mac_backup[2]);
        IQK_W32(d, REG_GPIO_MUXCFG, st->mac_backup[3]);
        /* reload_adda_reg(IQK_BB_REG_92C, IQK_BB_backup, IQK_BB_REG_NUM) */
        IQK_W32(d, R_OFDM0_TRX_PATH_ENABLE, st->bb_backup[0]);
        IQK_W32(d, R_OFDM0_TR_MUX_PAR, st->bb_backup[1]);
        IQK_W32(d, R_FPGA0_XCD_RF_INTERFACE_SW, st->bb_backup[2]);
        IQK_W32(d, R_CONFIG_ANT_A, st->bb_backup[3]);
        IQK_W32(d, R_CONFIG_ANT_B, st->bb_backup[4]);
        IQK_W32(d, R_FPGA0_XAB_RF_INTERFACE_SW, st->bb_backup[5]);
        IQK_W32(d, R_FPGA0_XA_RF_INTERFACE_OE, st->bb_backup[6]);
        IQK_W32(d, R_FPGA0_XB_RF_INTERFACE_OE, st->bb_backup[7]);
        IQK_W32(d, R_FPGA0_RFMOD, st->bb_backup[8]);
        /* Restore RX initial gain (vendor writes 0x840 = RF 0x00 <- 0x32ed3) */
        IQK_W32(d, R_FPGA0_XA_LSSI_PARAMETER, 0x00032ED3u);
        /* load 0xe30 IQC default value */
        IQK_W32(d, R_TX_IQK_TONE_A, 0x01008C00u);
        IQK_W32(d, R_RX_IQK_TONE_A, 0x01008C00u);
    }

    printf("      iqk pass %d: PathAOK=0x%02X\n", t, PathAOK);
    return 0;
}

/* phy_SimularityCompare_8188E(): 1T1R -> bound = 4. */
static int simularity_compare(int32_t resulta[4][8], uint8_t c1, uint8_t c2)
{
    uint32_t i, j, diff, sim_bitmap = 0;
    uint8_t final_candidate[2] = { 0xFF, 0xFF };    /* path A, path B */
    int result = 1;
    int32_t tmp1 = 0, tmp2 = 0;
    const uint32_t bound = 4;

    for (i = 0; i < bound; i++) {
        if ((i == 1) || (i == 3) || (i == 5) || (i == 7)) {
            if ((resulta[c1][i] & 0x00000200) != 0)
                tmp1 = (int32_t)((uint32_t)resulta[c1][i] | 0xFFFFFC00u);
            else
                tmp1 = resulta[c1][i];

            if ((resulta[c2][i] & 0x00000200) != 0)
                tmp2 = (int32_t)((uint32_t)resulta[c2][i] | 0xFFFFFC00u);
            else
                tmp2 = resulta[c2][i];
        } else {
            tmp1 = resulta[c1][i];
            tmp2 = resulta[c2][i];
        }

        diff = (tmp1 > tmp2) ? (uint32_t)(tmp1 - tmp2) : (uint32_t)(tmp2 - tmp1);

        if (diff > (uint32_t)IQK_MAX_TOLERANCE) {
            if ((i == 2 || i == 6) && !sim_bitmap) {
                if (resulta[c1][i] + resulta[c1][i + 1] == 0)
                    final_candidate[(i / 4)] = c2;
                else if (resulta[c2][i] + resulta[c2][i + 1] == 0)
                    final_candidate[(i / 4)] = c1;
                else
                    sim_bitmap = sim_bitmap | (1u << i);
            } else {
                sim_bitmap = sim_bitmap | (1u << i);
            }
        }
    }

    if (sim_bitmap == 0) {
        for (i = 0; i < (bound / 4); i++) {
            if (final_candidate[i] != 0xFF) {
                for (j = i * 4; j < (i + 1) * 4 - 2; j++)
                    resulta[3][j] = resulta[final_candidate[i]][j];
                result = 0;
            }
        }
        return result;
    }

    if (!(sim_bitmap & 0x03)) {              /* path A TX OK */
        for (i = 0; i < 2; i++)
            resulta[3][i] = resulta[c1][i];
    }
    if (!(sim_bitmap & 0x0C)) {              /* path A RX OK */
        for (i = 2; i < 4; i++)
            resulta[3][i] = resulta[c1][i];
    }
    if (!(sim_bitmap & 0x30)) {              /* path B TX OK (zero, 1T1R) */
        for (i = 4; i < 6; i++)
            resulta[3][i] = resulta[c1][i];
    }
    if (!(sim_bitmap & 0xC0)) {              /* path B RX OK (zero, 1T1R) */
        for (i = 6; i < 8; i++)
            resulta[3][i] = resulta[c1][i];
    }
    return 0;
}

/* patha_fill_iqk(): write the chosen TX/RX IQK result into the BB. */
static int patha_fill_iqk(rtl_dev *d, int iqkok, int32_t result[4][8],
                          uint8_t final_candidate, int txonly)
{
    uint32_t Oldval_0, X, TX0_A, reg, v = 0;
    int32_t Y, TX0_C;

    if (final_candidate == 0xFF) return 0;
    if (!iqkok) return 0;

    IQK_R32(d, R_OFDM0_XA_TX_IQ_IMBALANCE, &v);
    Oldval_0 = (v >> 22) & 0x3FFu;

    X = (uint32_t)result[final_candidate][0];
    if ((X & 0x00000200u) != 0) X = X | 0xFFFFFC00u;
    TX0_A = (X * Oldval_0) >> 8;                 /* u32 arithmetic */
    IQK_RMW(d, R_OFDM0_XA_TX_IQ_IMBALANCE, 0x3FFu, TX0_A);
    IQK_RMW(d, R_OFDM0_ECCA_THRESHOLD, 0x80000000u, ((X * Oldval_0) >> 7) & 0x1u);

    Y = result[final_candidate][1];
    if ((Y & 0x00000200) != 0) Y = (int32_t)((uint32_t)Y | 0xFFFFFC00u);
    TX0_C = (int32_t)(((uint32_t)Y * Oldval_0) >> 8);
    IQK_RMW(d, R_OFDM0_XC_TX_AFE, 0xF0000000u, (uint32_t)((TX0_C & 0x3C0) >> 6));
    IQK_RMW(d, R_OFDM0_XA_TX_IQ_IMBALANCE, 0x003F0000u, (uint32_t)(TX0_C & 0x3F));
    IQK_RMW(d, R_OFDM0_ECCA_THRESHOLD, 0x20000000u, (((uint32_t)Y * Oldval_0) >> 7) & 0x1u);

    if (txonly) return 0;

    reg = (uint32_t)result[final_candidate][2];
    IQK_RMW(d, R_OFDM0_XA_RX_IQ_IMBALANCE, 0x3FFu, reg);
    reg = (uint32_t)result[final_candidate][3] & 0x3Fu;
    IQK_RMW(d, R_OFDM0_XA_RX_IQ_IMBALANCE, 0xFC00u, reg);
    reg = ((uint32_t)result[final_candidate][3] >> 6) & 0xFu;
    IQK_RMW(d, R_OFDM0_RX_IQ_EXT_ANTA, 0xF0000000u, reg);
    return 0;
}

/* ODM_GetRightChnlPlaceforIQK() */
static uint8_t iqk_right_chnl_place(uint8_t chnl)
{
    static const uint8_t channel_all[59] = {
        1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14,
        36, 38, 40, 42, 44, 46, 48, 50, 52, 54, 56, 58, 60, 62, 64,
        100, 102, 104, 106, 108, 110, 112, 114, 116, 118, 120, 122,
        124, 126, 128, 130, 132, 134, 136, 138, 140, 149, 151, 153,
        155, 157, 159, 161, 163, 165
    };
    uint8_t place = chnl;

    if (chnl > 14) {
        for (place = 14; place < (uint8_t)sizeof(channel_all); place++) {
            if (channel_all[place] == chnl)
                return (uint8_t)(place - 13);
        }
    }
    return 0;
}

/* PHY_IQCalibrate_8188E(adapt, recovery = false).
 * Returns 0 when the sequence ran (whatever the IQK verdict), -1 on a USB
 * error.  The verdict is printed; a rejected IQK is not an error. */
int rtl_iqk(rtl_dev *d, int ch)
{
    int32_t result[4][8];
    uint8_t i, final_candidate;
    int pathaok = 0, pathbok = 0;
    int is12simular = 0, is13simular = 0, is23simular = 0;
    int32_t RegE94 = 0, RegE9C = 0, RegEA4 = 0, RegEAC = 0;
    int32_t RegEB4 = 0, RegEBC = 0, RegEC4 = 0, RegECC = 0;
    uint8_t index;

    for (i = 0; i < 8; i++) {
        result[0][i] = 0;
        result[1][i] = 0;
        result[2][i] = 0;
        if ((i == 0) || (i == 2) || (i == 4) || (i == 6))
            result[3][i] = 0x100;
        else
            result[3][i] = 0;
    }
    final_candidate = 0xFF;

    for (i = 0; i < 3; i++) {
        if (iqk_one_pass(d, &g_iqk, i, result)) return -1;

        if (i == 1) {
            is12simular = simularity_compare(result, 0, 1);
            if (is12simular) {
                final_candidate = 0;
                break;
            }
        }

        if (i == 2) {
            is13simular = simularity_compare(result, 0, 2);
            if (is13simular) {
                final_candidate = 0;
                break;
            }
            is23simular = simularity_compare(result, 1, 2);
            if (is23simular)
                final_candidate = 1;
            else
                final_candidate = 3;
        }
    }

    for (i = 0; i < 4; i++) {
        RegE94 = result[i][0];
        RegE9C = result[i][1];
        RegEA4 = result[i][2];
        RegEAC = result[i][3];
        RegEB4 = result[i][4];
        RegEBC = result[i][5];
        RegEC4 = result[i][6];
        RegECC = result[i][7];
        printf("      iqk: RegE94=%x RegE9C=%x RegEA4=%x RegEAC=%x "
               "RegEB4=%x RegEBC=%x RegEC4=%x RegECC=%x\n",
               (unsigned)RegE94, (unsigned)RegE9C, (unsigned)RegEA4, (unsigned)RegEAC,
               (unsigned)RegEB4, (unsigned)RegEBC, (unsigned)RegEC4, (unsigned)RegECC);
    }

    if (final_candidate != 0xFF) {
        RegE94 = result[final_candidate][0];
        RegE9C = result[final_candidate][1];
        RegEA4 = result[final_candidate][2];
        RegEAC = result[final_candidate][3];
        RegEB4 = result[final_candidate][4];
        RegEBC = result[final_candidate][5];
        RegEC4 = result[final_candidate][6];
        RegECC = result[final_candidate][7];
        pathaok = 1;
        pathbok = 1;
    } else {
        printf("      iqk: IQK: FAIL use default value\n");
    }

    if (RegE94 != 0) {
        if (patha_fill_iqk(d, pathaok, result, final_candidate, (RegEA4 == 0)))
            return -1;
    }
    (void)pathbok;

    index = iqk_right_chnl_place((uint8_t)ch);
    if (final_candidate < 4) {
        for (i = 0; i < IQK_MATRIX_REG_NUM; i++)
            g_iqk_matrix[index][i] = result[final_candidate][i];
        g_iqk_matrix_done[index] = 1;
    }

    /* the vendor prints this line unconditionally */
    printf("      iqk: IQK OK Indexforchannel %d.\n", index);
    printf("      iqk: verdict %s (cand=0x%02X pathaok=%d txonly=%d "
           "RegE94=0x%03X RegE9C=0x%03X RegEA4=0x%03X RegEAC=0x%03X)\n",
           (final_candidate != 0xFF && RegE94 != 0)
               ? ((RegEA4 != 0) ? "OK" : "TX-ONLY") : "FAILED",
           final_candidate, pathaok, (RegEA4 == 0) ? 1 : 0,
           (unsigned)RegE94, (unsigned)RegE9C, (unsigned)RegEA4, (unsigned)RegEAC);

    /* _PHY_SaveADDARegisters(IQK_BB_REG_92C, IQK_BB_backup_recover, 9) */
    IQK_R32(d, R_OFDM0_XA_RX_IQ_IMBALANCE, &g_iqk_bb_backup_recover[0]);
    IQK_R32(d, R_OFDM0_XB_RX_IQ_IMBALANCE, &g_iqk_bb_backup_recover[1]);
    IQK_R32(d, R_OFDM0_ECCA_THRESHOLD, &g_iqk_bb_backup_recover[2]);
    IQK_R32(d, R_OFDM0_AGC_RSSI_TABLE, &g_iqk_bb_backup_recover[3]);
    IQK_R32(d, R_OFDM0_XA_TX_IQ_IMBALANCE, &g_iqk_bb_backup_recover[4]);
    IQK_R32(d, R_OFDM0_XB_TX_IQ_IMBALANCE, &g_iqk_bb_backup_recover[5]);
    IQK_R32(d, R_OFDM0_XC_TX_AFE, &g_iqk_bb_backup_recover[6]);
    IQK_R32(d, R_OFDM0_XD_TX_AFE, &g_iqk_bb_backup_recover[7]);
    IQK_R32(d, R_OFDM0_RX_IQ_EXT_ANTA, &g_iqk_bb_backup_recover[8]);

    return 0;
}
