#include "rtl8188.h"
#include <string.h>

/*
 * RTL8188E TX descriptor = 8 x u32 (32 bytes), same layout as
 * rtw_xmit.h struct tx_desc. Field positions follow the 8188E MAC
 * (also documented in the Realtek "RTL8188E TX descriptor" table):
 *
 *  txdw0  [31]OWN [30]FS [29]LS [28]DIS_CRC [27]HwPC [26:24]... [15:0] PKT_SIZE
 *  txdw1  [20:16]QSEL(mac_id/qsel)  ...
 *  txdw4  [31]USE_RTS ...
 *  txdw5  [31:24]DATARATE ...
 *
 * For monitor-style injection we always use FS|LS, CRC on, no aggregation.
 */
/*
 * 对齐 rtl8188eu_xmit.c:
 *   txdw0 |= OWN|FSG|LSG;
 *   txdw0 |= ((TXDESC_SIZE+OFFSET_SZ) << OFFSET_SHT) & 0x00ff0000;
 *   txdw0 |= len;
 *   txdw1 |= (QSLT_MGNT << QSEL_SHT)  , QSEL_SHT = 8
 *   txdw3 |= 8 << 28
 *   txdw4 |= BIT(7)|BIT(8)
 *   txdw7[15:0] = XOR of 16 halfwords (USB 口会丢弃校验错误的描述符)
 */
void rtl_txdesc_init(tx_desc_t *desc, uint16_t len, uint8_t qsel,
                     uint8_t rate, int use_rts)
{
    memset(desc, 0, sizeof(*desc));

    desc->txdw[0] = (1u << 31) | (1u << 30) | (1u << 29)
                  | (uint32_t)((TXDESC_SIZE << 16) & 0x00FF0000)
                  | (len & 0xFFFF);
    desc->txdw[1] = ((uint32_t)(qsel & 0x1F) << 8);
    desc->txdw[3] = (8u << 28);
    desc->txdw[4] = 0x00000180u;                 /* BIT7 | BIT8 */
    if (use_rts) desc->txdw[4] |= (1u << 31);
    desc->txdw[5] = ((uint32_t)(rate & 0xFF) << 24);

    /* checksum over 16 halfwords */
    uint16_t *h = (uint16_t *)desc->txdw;
    uint16_t cs = 0;
    for (int i = 0; i < 16; i++) cs ^= h[i];
    desc->txdw[7] = (desc->txdw[7] & 0xFFFF0000u) | cs;
}

int rtl_send_frame(rtl_dev *d, const uint8_t *frame, uint16_t len,
                   uint8_t qsel, uint8_t rate, int use_rts)
{
    static uint8_t buf[TXDESC_SIZE + 2048];
    if (len > 2048) return -1;

    rtl_txdesc_init((tx_desc_t *)buf, len, qsel, rate, use_rts);
    memcpy(buf + TXDESC_SIZE, frame, len);
    return rtl_bulk_out(d, buf, TXDESC_SIZE + len, 500);
}
