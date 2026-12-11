#include "rtl8188.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
static void msleep(int ms) { Sleep((DWORD)ms); }
#else
#include <unistd.h>
static void msleep(int ms) { usleep((useconds_t)ms * 1000); }
#endif

/* LLT (link list table).  The page numbers live in rtl8188.h so that this
   file and vendor_init.c cannot drift apart again. */
#define REG_LLT_INIT        0x01E0

/* ---------- table replay ---------- */

int rtl_replay_table(rtl_dev *d, const char *path, int kind)
{
    FILE *f = fopen(path, "rb");
    if (!f) { perror(path); return -1; }

    if (kind == TBL_PWRSEQ) {
        uint32_t rec[5];
        while (fread(rec, sizeof(rec), 1, f) == 1) {
            uint32_t base = rec[0], off = rec[1], msk = rec[2], val = rec[3], cmd = rec[4];
            if (cmd != 0x01) continue;
            uint32_t reg = base + off;
            uint8_t cur = 0;
            /* vendor HalPwrSeqCmdParsing: 8-bit read-modify-write at the byte offset */
            if (rtl_read8(d, reg, &cur)) { fclose(f); return -1; }
            if (rtl_write8(d, reg, (uint8_t)((cur & ~msk) | (val & msk)))) { fclose(f); return -1; }
        }
        fclose(f);
        return 0;
    }

    uint32_t pair[2];
    int fails = 0;
    while (fread(pair, sizeof(pair), 1, f) == 1) {
        uint32_t a = pair[0], v = pair[1];
        int rc = 0;
        switch (kind) {
        case TBL_MAC: rc = rtl_write8(d, a, (uint8_t)(v & 0xFF)); break;  /* vendor writes one byte per entry */
        case TBL_BB:  rc = rtl_write32(d, a, v); break;   /* table addresses are already BB register addresses */
        case TBL_RF:  rc = rtl_write32(d, BB_LSSI, ((a & 0xFF) << 20) | (v & 0xFFFFF)); break;
        default: rc = -1; break;
        }
        if (rc) fails++;
    }
    fclose(f);
    return fails;
}

/* ---------- individual stages ---------- */

int rtl_init_power(rtl_dev *d, const char *poweron_bin)
{
    if (rtl_replay_table(d, poweron_bin, TBL_PWRSEQ)) return -1;
    if (rtl_write16(d, REG_CR, 0x0000)) return -1;
    msleep(10);
    /* 0x063F = 0x033F | CALTMR_EN(BIT10).  0x033F leaves the 32k calibration
       timer off, which the Python chain (phy_stage.py poweron) already fixed. */
    if (rtl_write16(d, REG_CR, 0x063F)) return -1;
    msleep(10);
    return 0;
}

int rtl_init_queues(rtl_dev *d)
{
    /* _InitQueueReservedPage: RQPN_NPQ is a byte register, RQPN a dword.
       13 + 142 + 13 = 168 = RTL_TX_PAGE_BOUNDARY (see rtl8188.h). */
    if (rtl_write8(d, 0x0214, 0x0D)) return -1;
    if (rtl_write32(d, 0x0200, 0x808E000Du)) return -1;
    static const uint32_t bndy[] = { 0x0424, 0x0425, 0x045D, 0x0114, 0x0209 };
    for (int i = 0; i < 5; i++)
        if (rtl_write8(d, bndy[i], (uint8_t)RTL_TX_PAGE_BOUNDARY)) return -1;
    /* _InitPageBoundary: MAX_RX_DMA_BUFFER_SIZE - 1 */
    if (rtl_write16(d, 0x0116, (uint16_t)RTL_RX_PAGE_BOUNDARY)) return -1;
    /* _InitTransferPageSize: _PSRX(PBP_128) | _PSTX(PBP_128) */
    if (rtl_write8(d, 0x0104, 0x11)) return -1;

    uint16_t trx = 0;
    if (rtl_read16(d, 0x010C, &trx)) return -1;
    /* _InitNormalChipTwoOutEpPriority: 2 bulk OUT pipes -> 0xFAF0 */
    if (rtl_write16(d, 0x010C, (uint16_t)((trx & 7) | 0xFAF0))) return -1;
    return 0;
}

int rtl_bb_enable(rtl_dev *d)
{
    uint16_t fe = 0;
    if (rtl_read16(d, REG_SYS_FUNC_EN, &fe)) return -1;
    fe = (uint16_t)(fe | (1 << 13) | 0x0003);
    if (rtl_write16(d, REG_SYS_FUNC_EN, fe)) return -1;
    msleep(10);
    if (rtl_write8(d, 0x001F, 0x07)) return -1;   /* RF_EN|RF_RSTB|RF_SDMRSTB */
    if (rtl_write8(d, 0x0002, 0x17)) return -1;   /* USBA|USBD|BB_GLB_RSTn|BBRSTB */
    msleep(10);
    return 0;
}

int rtl_set_channel(rtl_dev *d, int ch)
{
    uint8_t bw = 0;
    uint32_t rf = 0;
    /* PHY_SwChnl8188E: 20MHz -> BWOPMODE |= BIT2, RFMOD.bRFMOD = 0 */
    if (rtl_read8(d, 0x0603, &bw)) return -1;
    if (rtl_write8(d, 0x0603, (uint8_t)(bw | 0x04))) return -1;
    if (rtl_read32(d, 0x800, &rf)) return -1;
    if (rtl_write32(d, 0x800, rf & ~0x1u)) return -1;
    if (rtl_read32(d, 0x900, &rf)) return -1;
    if (rtl_write32(d, 0x900, rf & ~0x1u)) return -1;
    return rtl_write32(d, BB_LSSI, ((0x18 & 0xFF) << 20) | (ch & 0xFFF));
}

/* _BBTurnOnBlock (usb_halinit.c:1038-1049): "Set CCK and OFDM Block ON"
     phy_set_bb_reg(rFPGA0_RFMOD, bCCKEn  (0x1000000), 1)
     phy_set_bb_reg(rFPGA0_RFMOD, bOFDMEn (0x2000000), 1)
   tables/bb_phy.bin leaves 0x800 = 0x80040000 with both bits clear, so without
   this the CCK/OFDM engines stay off (zero PPDU, no radiation) even though the
   whole digital chain is correct. */
int rtl_bbturnon(rtl_dev *d)
{
    uint32_t cur = 0;

    if (rtl_read32(d, 0x0800, &cur)) return -1;
    return rtl_write32(d, 0x0800, cur | 0x01000000u | 0x02000000u);
}

int rtl_rxset(rtl_dev *d)
{
    uint8_t v = 0;
    if (rtl_write32(d, 0x0610, 0x87654321)) return -1;
    if (rtl_write32(d, 0x0700, 0x87654321)) return -1;

    if (rtl_read8(d, 0x0420, &v)) return -1;
    if (rtl_write8(d, 0x0420, (uint8_t)(v | 0x80))) return -1;
    if (rtl_write8(d, 0x0640, 0x40)) return -1;

    if (rtl_write32(d, 0x00B4, 0xFFFFFFFF)) return -1;
    if (rtl_write32(d, 0x00B0, 0x00000000)) return -1;
    if (rtl_write32(d, 0x00B8, 0x00000000)) return -1;

    if (rtl_read8(d, 0xFE55, &v)) return -1;
    if (rtl_write8(d, 0xFE55, (uint8_t)(v | 0x10))) return -1;
    if (rtl_write8(d, 0x01CC, 0x0F)) return -1;

    if (rtl_write16(d, REG_CR, 0x063F)) return -1;      /* keep CALTMR_EN */
    if (rtl_write16(d, REG_TXPAUSE, 0x0000)) return -1;

    if (rtl_write16(d, 0x06A0, 0xFFFF)) return -1;
    if (rtl_write16(d, 0x06A2, 0xFFFF)) return -1;
    if (rtl_write16(d, 0x06A4, 0xFFFF)) return -1;
    /* vendor ReceiveConfig.  0x0000FFFF wiped the RX filter configuration
       (handover defect #10); phy_stage.py rxset already uses this value. */
    /* RCR: vendor ReceiveConfig with RCR_CBSSID_BCN (BIT7) and
       RCR_CBSSID_DATA (BIT6) cleared.  With those two set the MAC silently
       drops every beacon / probe response / data frame whose BSSID does not
       match a configured BSSID, and since we never join a BSS that is all of
       them.  AAP (BIT0) stays on so unicast traffic between other stations is
       received too. */
    if (rtl_write32(d, 0x0608, 0x7000600F)) return -1;

    /* USB RX DMA aggregation, same as phy_stage.py rxset */
    if (rtl_read8(d, 0x010C, &v)) return -1;
    if (rtl_write8(d, 0x010C, (uint8_t)(v | 0x04))) return -1;   /* RXDMA_AGG_EN */
    if (rtl_read8(d, 0xFE55, &v)) return -1;
    if (rtl_write8(d, 0xFE55, (uint8_t)(v & ~0x08))) return -1;  /* USB_AGG_EN off */
    if (rtl_write8(d, 0x0280, 48)) return -1;                    /* UsbRxAggPageCount */
    if (rtl_write8(d, 0x0281, 0x04)) return -1;                  /* UsbRxAggPageTimeout */
    return 0;
}

/* InitLLTTable: same builder as the bookkeeping stage (vendor_init.c). */
int rtl_init_llt(rtl_dev *d)
{
    return rtl_vendor_llt(d, (uint32_t)RTL_TX_PAGE_BOUNDARY);
}

/* phy_setrfpathswitch_8188e(main = true, is2t = false) */
int rtl_rfpath(rtl_dev *d)
{
    uint8_t v8 = 0;
    uint32_t v32 = 0;
    if (rtl_read8(d, 0x004E, &v8)) return -1;
    if (rtl_write8(d, 0x004E, (uint8_t)(v8 | 0x80))) return -1;        /* LEDCFG2 |= BIT7 */
    if (rtl_read32(d, 0x0878, &v32)) return -1;
    if (rtl_write32(d, 0x0878, v32 | (1u << 13))) return -1;           /* rFPGA0_XAB_RFParameter BIT13 */
    if (rtl_read32(d, 0x0860, &v32)) return -1;
    if (rtl_write32(d, 0x0860, (v32 & ~0x300u) | 0x200u)) return -1;   /* XA_RFInterfaceOE -> Main */
    return 0;
}

/* LC calibration: RF 0x18 (RF_CHNLBW) bit15 pulse.
   rtl_set_channel() leaves RF 0x18 == ch, so no RF read-back is needed. */
int rtl_lck(rtl_dev *d, int ch)
{
    uint32_t v = (uint32_t)(ch & 0xFFF);
    if (rtl_write32(d, BB_LSSI, ((0x18 & 0xFF) << 20) | (v | 0x8000u))) return -1;
    msleep(120);
    return rtl_write32(d, BB_LSSI, ((0x18 & 0xFF) << 20) | v);
}


/* MISC02 block from the working driver (usb_halinit.c). */
int rtl_misc02(rtl_dev *d)
{
    if (rtl_write32(d, 0x0608, 0x7000600F)) return -1;   /* RCR, monitor variant */
    if (rtl_write32(d, 0x0620, 0xFFFFFFFF)) return -1;   /* MAR */
    if (rtl_write32(d, 0x0624, 0xFFFFFFFF)) return -1;
    if (rtl_write32(d, 0x0440, 0x000FFFF1)) return -1;   /* RRSR: CCK 1M only */
    if (rtl_write16(d, 0x0428, 0x100A)) return -1;       /* SPEC_SIFS */
    /* RL: _LRL(RL_VAL_STA)|_SRL(RL_VAL_STA), RL_VAL_STA = 0x30
       (hal_com_reg.h:1491) -> 0x3030, not 0x0707 */
    if (rtl_write16(d, 0x042A, 0x3030)) return -1;
    if (rtl_write16(d, 0x063A, 0x100A)) return -1;       /* MAC_SPEC_SIFS */
    if (rtl_write16(d, 0x0514, 0x100A)) return -1;       /* SIFS_CTX */
    if (rtl_write16(d, 0x0516, 0x100A)) return -1;       /* SIFS_TRX */
    if (rtl_write32(d, 0x0500, 0x002FA226)) return -1;   /* EDCA VO */
    if (rtl_write32(d, 0x0504, 0x005EA324)) return -1;   /* EDCA VI */
    if (rtl_write32(d, 0x0508, 0x005EA42B)) return -1;   /* EDCA BE */
    if (rtl_write32(d, 0x050C, 0x0000A44F)) return -1;   /* EDCA BK */
    uint16_t cr = 0;
    if (rtl_read16(d, REG_CR, &cr)) return -1;
    /* vendor: value16 = rtw_read16(REG_CR) | (MACTXEN|MACRXEN) then
       rtw_write8(REG_CR, value16) -- an 8-bit store (usb_halinit.c:1458-1460). */
    if (rtl_write8(d, REG_CR, (uint8_t)(cr | 0x00C0))) return -1;  /* MACTXEN|MACRXEN */
    /* REG_MACID_NO_LINK_0/1 moved to rtl_vendor_bookkeeping() (vendor order) */
    return 0;
}

/* TX-report / DMA / USB regs from the working driver's init tail. */
int rtl_cal(rtl_dev *d)
{
    uint16_t v16 = 0;
    uint32_t v32 = 0;
    if (rtl_write8(d, 0x0421, 0x0F)) return -1;              /* FWHW_TXQ_CTRL+1 */
    if (rtl_write16(d, 0x04F0, 0x3DF0)) return -1;           /* TX_RPT_TIME */
    if (rtl_write8(d, 0x04D3, 0x01)) return -1;              /* EARLY_MODE_CONTROL+3 */
    if (rtl_read16(d, 0x020C, &v16)) return -1;
    if (rtl_write16(d, 0x020C, (uint16_t)(v16 | (1 << 9)))) return -1;  /* DROP_DATA_EN */
    if (rtl_read32(d, 0x0420, &v32)) return -1;
    if (rtl_write32(d, 0x0420, v32 | (1u << 12))) return -1;  /* ack for mgmt xmit */
    if (rtl_write8(d, 0xFE58, 0x00)) return -1;              /* USB_HRPWM */
    return 0;
}

/* Vendor card_disable_flow + card_enable_flow (USB entries): software power cycle. */
int rtl_powercycle(rtl_dev *d)
{
    static const uint32_t down_reg[] = {0x001F, 0x0023, 0x0005, 0x0026, 0x0005, 0x0007, 0x0041, 0xFE10};
    static const uint8_t  down_msk[] = {0xFF, 0x10, 0x02, 0x80, 0x18, 0xFF, 0x10, 0x10};
    static const uint8_t  down_val[] = {0x00, 0x10, 0x02, 0x80, 0x08, 0x00, 0x00, 0x10};
    static const uint32_t up_reg[]   = {0x0005, 0x0002, 0x0026, 0x0005, 0x0005, 0x0005, 0x0023};
    static const uint8_t  up_msk[]   = {0x18, 0x03, 0x80, 0x80, 0x18, 0x01, 0x10};
    static const uint8_t  up_val[]   = {0x00, 0x00, 0x80, 0x00, 0x00, 0x01, 0x00};
    for (size_t i = 0; i < sizeof(down_reg) / sizeof(down_reg[0]); i++) {
        uint8_t cur = 0;
        if (rtl_read8(d, down_reg[i], &cur)) return -1;
        if (rtl_write8(d, down_reg[i],
                       (uint8_t)((cur & ~down_msk[i]) | (down_val[i] & down_msk[i])))) return -1;
    }
    for (size_t i = 0; i < sizeof(up_reg) / sizeof(up_reg[0]); i++) {
        uint8_t cur = 0;
        if (rtl_read8(d, up_reg[i], &cur)) return -1;
        if (rtl_write8(d, up_reg[i],
                       (uint8_t)((cur & ~up_msk[i]) | (up_val[i] & up_msk[i])))) return -1;
    }
    return 0;
}

/* ---------- full bring-up ---------- */

int rtl_bringup(rtl_dev *d, const char *tdir, const char *fwpath, int ch)
{
    char path[512];
    int rc;

#define TBL(name) (snprintf(path, sizeof(path), "%s/%s", tdir, name), path)

    printf("[1/8] poweron\n");
    if (rtl_init_power(d, TBL("poweron.bin"))) return -1;

    printf("[2/8] queues\n");
    if (rtl_init_queues(d)) return -1;

    printf("[3/8] firmware\n");
    if (rtl_fw_download(d, fwpath)) return -1;

    printf("[4/8] mac table\n");
    rc = rtl_replay_table(d, TBL("mac_reg.bin"), TBL_MAC);
    printf("      %d failed\n", rc);
    if (rc < 0) return -1;

    printf("[5/8] bb enable\n");
    if (rtl_bb_enable(d)) return -1;

    printf("[6/8] bb tables\n");
    rc  = rtl_replay_table(d, TBL("bb_phy.bin"), TBL_BB);
    rc += rtl_replay_table(d, TBL("bb_agc.bin"), TBL_BB);
    printf("      %d failed\n", rc);

    printf("[7/8] rf table + channel %d\n", ch);
    rc = rtl_replay_table(d, TBL("rf_radioa.bin"), TBL_RF);
    printf("      %d failed\n", rc);
    if (rtl_set_channel(d, ch)) return -1;

    printf("[7b] bbturnon (0x800 bCCKEn|bOFDMEn)\n");
    if (rtl_bbturnon(d)) return -1;

    /* Vendor position: right after the BB/RF tables (and the channel they
       depend on), before the RX filter / DMA setup of rtl_rxset(). */
    printf("[8] vendor MAC bookkeeping (phystage 'bookkeep')\n");
    if (rtl_vendor_bookkeeping(d, ch, tdir)) return -1;

    printf("[9/10] mac state machine\n");
    if (rtl_rxset(d)) return -1;

    printf("[10/10] misc02 (RCR/RRSR/SIFS/EDCA/MACTXEN+MACRXEN)\n");
    if (rtl_misc02(d)) return -1;

    /* rtl_init_llt() is kept for standalone use; the chain above already ran
       InitLLTTable() inside rtl_vendor_bookkeeping(). */

    printf("[11] cal (TX report + mgmt ack + USB HRPWM)\n");
    if (rtl_cal(d)) return -1;

    printf("[12] lck (RF 0x18 bit15 pulse)\n");
    if (rtl_lck(d, ch)) return -1;

    printf("[13] iqk (path A TX+RX IQ calibration)\n");
    if (rtl_iqk(d, ch)) return -1;

    printf("[14] rfpath (antenna switch -> Main)\n");
    if (rtl_rfpath(d)) return -1;

    printf("[+] bring-up done\n");
    return 0;
#undef TBL
}
