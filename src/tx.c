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
void rtl_txdesc_init(tx_desc_t *desc, uint16_t len, uint8_t qsel,
                     uint8_t rate, int use_rts)
{
    memset(desc, 0, sizeof(*desc));

    uint32_t dw0 = (1u << 31)          /* OWN */
                 | (1u << 30)          /* FS  */
                 | (1u << 29)          /* LS  */
                 | (len & 0xFFFF);     /* PKT_SIZE */
    desc->txdw[0] = dw0;

    /* txdw1: queue select in [20:16], MACID 0 in [4:0] */
    desc->txdw[1] = ((uint32_t)(qsel & 0x1F) << 16);

    /* txdw4: RTS enable + RTS rate */
    desc->txdw[4] = use_rts ? (1u << 31) | (uint32_t)(rate & 0x1F) : 0;

    /* txdw5: data rate index in [31:24] */
    desc->txdw[5] = ((uint32_t)(rate & 0xFF) << 24);

    /* txdw6/txdw7: aggregation + security off */
    desc->txdw[6] = 0;
    desc->txdw[7] = 0;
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

