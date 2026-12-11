/* vendor_init.c -- vendor-exact MAC bookkeeping block for RTL8188EUS.
 *
 * Mirrors wifiin/tools/phy_stage.py stage "bookkeep", which in turn mirrors
 * the Realtek reference driver (ref/rtl8188eus, read-only ground truth):
 *
 *   hal/rtl8188e/usb/usb_halinit.c:304  _InitQueueReservedPage
 *   hal/rtl8188e/usb/usb_halinit.c:527  _InitQueuePriority
 *   hal/rtl8188e/usb/usb_halinit.c:371  _InitPageBoundary
 *   hal/rtl8188e/rtl8188e_hal_init.c:3466  _InitTransferPageSize
 *   hal/rtl8188e/usb/usb_halinit.c:352  _InitTxBufferBoundary
 *   hal/rtl8188e/rtl8188e_hal_init.c:2860 InitLLTTable
 *   hal/rtl8188e/usb/usb_halinit.c:582  _InitDriverInfoSize
 *   hal/rtl8188e/usb/usb_halinit.c:258  _InitInterrupt
 *   hal/rtl8188e/usb/usb_halinit.c:566  _InitNetworkType
 *   hal/rtl8188e/rtl8188e_hal_init.c:2585 InitBeaconParameters_8188e
 *   hal/rtl8188e/usb/usb_halinit.c:686  _InitBeaconMaxError (empty body)
 *   hal/rtl8188e/usb/usb_halinit.c:554  _InitHardwareDropIncorrectBulkOut
 *   hal/rtl8188e/usb/usb_halinit.c:1511 REG_MACID_NO_LINK_0/1
 *   hal/rtl8188e/usb/usb_halinit.c:1522 PKT lifetime (CONFIG_TX_MCAST2UNI)
 *   hal/rtl8188e/usb/usb_halinit.c:1562 REG_BAR_MODE_CTRL
 *   hal/rtl8188e/usb/usb_halinit.c:1566 REG_HWSEQ_CTRL
 *
 * Deliberately skipped (see docs of the Python stage for the long form):
 *   _InitWMACSetting / _InitAdaptiveCtrl / _InitEDCA / _InitRetryFunction /
 *   InitUsbAggregationSetting  -> performed by rtl_rxset()/rtl_misc02()
 *   invalidate_cam_all          -> CAM command/status polling, not needed to
 *                                  get frames through the MAC
 *   PHY_SetTxPowerLevel8188E    -> rtl_restore_txpower() (EFUSE snapshot)
 *   _InitAntenna_Selection / PHY_SetRFEReg_8188E -> rtl_rfpath()
 *   rtl8188e_iol_efuse_patch    -> CONFIG_IOL_EFUSE_PATCH only, needs EFUSE
 *
 * ASCII only.
 */
#include "rtl8188.h"
#include <stdio.h>

#ifdef _WIN32
#include <windows.h>
static void bk_msleep(int ms) { Sleep((DWORD)ms); }
#else
#include <unistd.h>
static void bk_msleep(int ms) { usleep((useconds_t)ms * 1000); }
#endif

/* registers (hal_com_reg.h / rtl8188e_spec.h) */
#define BK_REG_RQPN             0x0200
#define BK_REG_RQPN_NPQ         0x0214
#define BK_REG_PBP              0x0104
#define BK_REG_TRXDMA_CTRL      0x010C
#define BK_REG_TRXFF_BNDY       0x0114
#define BK_REG_TDECTRL          0x0208
#define BK_REG_TXDMA_OFFSET_CHK 0x020C
#define BK_REG_LLT_INIT         0x01E0
#define BK_REG_HWSEQ_CTRL       0x0423
#define BK_REG_BCNQ_BDNY        0x0424
#define BK_REG_MGQ_BDNY         0x0425
#define BK_REG_WMAC_LBK_BF_HD   0x045D
#define BK_REG_MACID_NO_LINK_0  0x0484
#define BK_REG_MACID_NO_LINK_1  0x0488
#define BK_REG_PKT_VO_VI_LIFE   0x04C0
#define BK_REG_PKT_BE_BK_LIFE   0x04C2
#define BK_REG_BAR_MODE_CTRL    0x04CC
#define BK_REG_BCNTCFG          0x0510
#define BK_REG_TBTT_PROHIBIT    0x0540
#define BK_REG_BCN_CTRL         0x0550
#define BK_REG_DRVERLYINT       0x0558
#define BK_REG_BCNDMATIM        0x0559
#define BK_REG_RX_DRVINFO_SZ    0x060F
#define BK_REG_HIMR             0x00B0
#define BK_REG_HISR             0x00B4
#define BK_REG_HIMRE            0x00B8
#define BK_REG_USB_SPECIAL_OPT  0xFE55

/* _InitQueueReservedPage(), normal (wifi_spec = 0) branch.
 * 13 + 142 + 13 = 168 = 0xA8 = RTL_TX_PAGE_BOUNDARY, so the RQPN split and the
 * InitLLTTable() boundary describe the same page map. */
#define BK_HPQ_PAGES   0x0D
#define BK_LPQ_PAGES   0x00
#define BK_NPQ_PAGES   0x0D
#define BK_PUBQ_PAGES  0x8E
#define BK_RQPN_VALUE  ((uint32_t)BK_HPQ_PAGES | ((uint32_t)BK_LPQ_PAGES << 8) \
                        | ((uint32_t)BK_PUBQ_PAGES << 16) | 0x80000000u)

/* _InitNormalChipTwoOutEpPriority(): 2 bulk OUT pipes (0x02, 0x03) ->
 * OutEpQueueSel = TX_SELE_HQ|TX_SELE_NQ, OutEpNumber = 2, wifi_spec = 0:
 * beQ = bkQ = QUEUE_NORMAL(2), viQ = voQ = mgtQ = hiQ = QUEUE_HIGH(3). */
#define BK_TRXDMA_MAPS  ((uint16_t)((3 << 14) | (3 << 12) | (2 << 10) \
                                    | (2 << 8) | (3 << 6) | (3 << 4)))

/* _InitInterrupt(): IMR_PSTIMEOUT|TBDER|CPWM|CPWM2 and TXERR|RXERR|TXFOVW|RXFOVW */
#define BK_HIMR_VALUE   ((uint32_t)((1u << 29) | (1u << 26) | (1u << 9) | (1u << 8)))
#define BK_HIMRE_VALUE  ((uint32_t)((1u << 11) | (1u << 10) | (1u << 9) | (1u << 8)))

/* _InitNetworkType(): MASK_NETTYPE 0x30000, _NETTYPE(NT_LINK_AP) = 0x20000 */
#define BK_MASK_NETTYPE 0x30000u
#define BK_NETTYPE_AP   0x20000u

/* InitBeaconParameters_8188e() (hal_com.h:333,335; hal_com_reg.h) */
#define BK_TBTT_PROHIBIT_SETUP_TIME      0x04
#define BK_TBTT_PROHIBIT_HOLD_TIME_STOP  0x64
#define BK_DRIVER_EARLY_INT_TIME         0x05
#define BK_BCN_DMA_ATIME_INT_TIME        0x02

/* hal_com_reg.h:1422 */
#define BK_DROP_DATA_EN  ((uint32_t)(1u << 9))

static int bk_llt_write(rtl_dev *d, uint32_t addr, uint32_t data)
{
    if (rtl_write32(d, BK_REG_LLT_INIT,
                    ((addr & 0xFFu) << 8) | (data & 0xFFu) | (1u << 30)))
        return -1;
    for (int i = 0; i < 2000; i++) {
        uint32_t cur = 0;
        if (rtl_read32(d, BK_REG_LLT_INIT, &cur)) return -1;
        if (((cur >> 30) & 0x3u) == 0) return 0;
        bk_msleep(1);
    }
    return -1;
}

/* InitLLTTable(Adapter, txpktbuf_bndy) -- rtl8188e_hal_init.c:2860-2900. */
int rtl_vendor_llt(rtl_dev *d, uint32_t bndy)
{
    uint32_t i;

    for (i = 0; i + 1 < bndy; i++)
        if (bk_llt_write(d, i, i + 1)) return -1;
    if (bk_llt_write(d, bndy - 1, 0xFF)) return -1;
    for (i = bndy; i < (uint32_t)RTL_LLT_LAST_TX_ENTRY; i++)
        if (bk_llt_write(d, i, i + 1)) return -1;
    return bk_llt_write(d, (uint32_t)RTL_LLT_LAST_TX_ENTRY, bndy);
}

int rtl_vendor_bookkeeping(rtl_dev *d, int ch, const char *tdir)
{
    uint8_t  v8  = 0;
    uint16_t v16 = 0;
    uint32_t v32 = 0;

    (void)tdir;   /* no table input: every value below is vendor-constant */

    /* --- _InitQueueReservedPage ---------------------------------------- */
    if (rtl_write8(d, BK_REG_RQPN_NPQ, (uint8_t)BK_NPQ_PAGES)) return -1;
    if (rtl_write32(d, BK_REG_RQPN, BK_RQPN_VALUE)) return -1;
    printf("[bk] RQPN_NPQ=0x%02X RQPN=0x%08X (HPQ=%u LPQ=%u NPQ=%u PUBQ=%u)\n",
           (unsigned)BK_NPQ_PAGES, (unsigned)BK_RQPN_VALUE,
           (unsigned)BK_HPQ_PAGES, (unsigned)BK_LPQ_PAGES,
           (unsigned)BK_NPQ_PAGES, (unsigned)BK_PUBQ_PAGES);

    /* --- _InitQueuePriority (2 bulk OUT pipes, wifi_spec = 0) ---------- */
    if (rtl_read16(d, BK_REG_TRXDMA_CTRL, &v16)) return -1;
    if (rtl_write16(d, BK_REG_TRXDMA_CTRL,
                    (uint16_t)((v16 & 0x7u) | BK_TRXDMA_MAPS))) return -1;
    printf("[bk] TRXDMA_CTRL 0x%04X -> 0x%04X\n", (unsigned)v16,
           (unsigned)((v16 & 0x7u) | BK_TRXDMA_MAPS));

    /* --- _InitPageBoundary --------------------------------------------- */
    if (rtl_write16(d, BK_REG_TRXFF_BNDY + 2,
                    (uint16_t)RTL_RX_PAGE_BOUNDARY)) return -1;
    printf("[bk] TRXFF_BNDY+2=0x%04X (RX end = 0x%X - 1)\n",
           RTL_RX_PAGE_BOUNDARY, RTL_MAX_RX_DMA_BUFFER_SIZE);

    /* --- _InitTransferPageSize: _PSRX(PBP_128)|_PSTX(PBP_128) ---------- */
    if (rtl_write8(d, BK_REG_PBP, 0x11)) return -1;
    printf("[bk] PBP=0x11 (RX/TX page 128 B)\n");

    /* --- _InitTxBufferBoundary(RTL_TX_PAGE_BOUNDARY) ------------------- */
    {
        static const uint32_t regs[] = {
            BK_REG_BCNQ_BDNY, BK_REG_MGQ_BDNY, BK_REG_WMAC_LBK_BF_HD,
            BK_REG_TRXFF_BNDY, BK_REG_TDECTRL + 1
        };
        for (size_t i = 0; i < sizeof(regs) / sizeof(regs[0]); i++)
            if (rtl_write8(d, regs[i], (uint8_t)RTL_TX_PAGE_BOUNDARY)) return -1;
        printf("[bk] TX page boundary 0x%02X on 0x0424/0x0425/0x045D/0x0114/0x0209\n",
               RTL_TX_PAGE_BOUNDARY);
    }

    /* --- InitLLTTable(RTL_TX_PAGE_BOUNDARY) ---------------------------- */
    if (rtl_vendor_llt(d, (uint32_t)RTL_TX_PAGE_BOUNDARY)) {
        printf("[bk] LLT init FAILED\n");
        return -1;
    }
    printf("[bk] LLT ok (bndy 0x%02X, last entry %d)\n",
           RTL_TX_PAGE_BOUNDARY, RTL_LLT_LAST_TX_ENTRY);

    /* --- _InitDriverInfoSize(DRVINFO_SZ = 4) --------------------------- */
    if (rtl_write8(d, BK_REG_RX_DRVINFO_SZ, 4)) return -1;
    printf("[bk] RX_DRVINFO_SZ=4\n");

    /* --- _InitInterrupt ------------------------------------------------ */
    if (rtl_write32(d, BK_REG_HISR, 0xFFFFFFFF)) return -1;
    if (rtl_write32(d, BK_REG_HIMR, BK_HIMR_VALUE)) return -1;
    if (rtl_write32(d, BK_REG_HIMRE, BK_HIMRE_VALUE)) return -1;
    if (rtl_read8(d, BK_REG_USB_SPECIAL_OPT, &v8)) return -1;
    if (rtl_write8(d, BK_REG_USB_SPECIAL_OPT, (uint8_t)(v8 | 0x10))) return -1;
    printf("[bk] HIMR=0x%08X HIMRE=0x%08X USB_SPECIAL_OPTION|=BIT4\n",
           (unsigned)BK_HIMR_VALUE, (unsigned)BK_HIMRE_VALUE);

    /* --- _InitNetworkType (NT_LINK_AP) -------------------------------- */
    if (rtl_read32(d, REG_CR, &v32)) return -1;
    if (rtl_write32(d, REG_CR,
                    (v32 & ~BK_MASK_NETTYPE) | BK_NETTYPE_AP)) return -1;
    printf("[bk] nettype AP (CR32 0x%08X -> 0x%08X)\n", (unsigned)v32,
           (unsigned)((v32 & ~BK_MASK_NETTYPE) | BK_NETTYPE_AP));

    /* --- InitBeaconParameters_8188e ----------------------------------- */
    if (rtl_write16(d, BK_REG_BCN_CTRL, 0x1010)) return -1;
    if (rtl_write8(d, BK_REG_TBTT_PROHIBIT, BK_TBTT_PROHIBIT_SETUP_TIME)) return -1;
    if (rtl_write8(d, BK_REG_TBTT_PROHIBIT + 1,
                   (uint8_t)(BK_TBTT_PROHIBIT_HOLD_TIME_STOP & 0xFF))) return -1;
    if (rtl_read8(d, BK_REG_TBTT_PROHIBIT + 2, &v8)) return -1;
    if (rtl_write8(d, BK_REG_TBTT_PROHIBIT + 2,
                   (uint8_t)((v8 & 0xF0) | (BK_TBTT_PROHIBIT_HOLD_TIME_STOP >> 8)))) return -1;
    if (rtl_write8(d, BK_REG_DRVERLYINT, BK_DRIVER_EARLY_INT_TIME)) return -1;
    if (rtl_write8(d, BK_REG_BCNDMATIM, BK_BCN_DMA_ATIME_INT_TIME)) return -1;
    if (rtl_write16(d, BK_REG_BCNTCFG, 0x660F)) return -1;
    printf("[bk] BCN_CTRL=0x1010 TBTT=0x%02X/0x%02X BCNTCFG=0x660F\n",
           BK_TBTT_PROHIBIT_SETUP_TIME, BK_TBTT_PROHIBIT_HOLD_TIME_STOP);

    /* _InitBeaconMaxError(Adapter, _TRUE): the vendor body is empty
       (usb_halinit.c:686-692), there is no register to write. */

    /* --- _InitHardwareDropIncorrectBulkOut ---------------------------- */
    if (rtl_read32(d, BK_REG_TXDMA_OFFSET_CHK, &v32)) return -1;
    if (rtl_write32(d, BK_REG_TXDMA_OFFSET_CHK, v32 | BK_DROP_DATA_EN)) return -1;
    printf("[bk] TXDMA_OFFSET_CHK |= DROP_DATA_EN\n");

    /* --- REG_MACID_NO_LINK_0/1 ---------------------------------------- */
    if (rtl_write32(d, BK_REG_MACID_NO_LINK_0, 0xFFFFFFFF)) return -1;
    if (rtl_write32(d, BK_REG_MACID_NO_LINK_1, 0xFFFFFFFF)) return -1;

    /* --- CONFIG_TX_MCAST2UNI packet lifetime -------------------------- */
    if (rtl_write16(d, BK_REG_PKT_VO_VI_LIFE, 0x0400)) return -1;
    if (rtl_write16(d, BK_REG_PKT_BE_BK_LIFE, 0x0400)) return -1;

    /* --- disable BAR, enable HW sequence number ----------------------- */
    if (rtl_write32(d, BK_REG_BAR_MODE_CTRL, 0x0201FFFF)) return -1;
    if (rtl_write8(d, BK_REG_HWSEQ_CTRL, 0xFF)) return -1;
    printf("[bk] bookkeeping done (ch %d)\n", ch);
    return 0;
}
