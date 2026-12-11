#include "rtl8188.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/*
 * RX 描述符布局（rtl8188e_rxdesc.c）：
 *   pkt_len    = rxdw0 & 0x3FFF
 *   drvinfo_sz = ((rxdw0 >> 16) & 0xF) * 8
 *   shift_sz   = (rxdw0 >> 24) & 0x3
 *   crc_err    = (rxdw0 >> 14) & 1
 *   icv_err    = (rxdw0 >> 15) & 1
 *   qos        = (rxdw0 >> 23) & 1
 *   physt      = (rxdw0 >> 26) & 1
 *
 * 缓冲区布局：[RXDESC_SIZE(24)][drvinfo_sz][shift_sz][802.11 frame]
 */

int rtl_rx_parse(const uint8_t *buf, int len, rx_info_t *out, int *frame_off)
{
    if (len < RXDESC_SIZE) return -1;
    uint32_t dw0 = (uint32_t)buf[0] | ((uint32_t)buf[1] << 8)
                 | ((uint32_t)buf[2] << 16) | ((uint32_t)buf[3] << 24);

    out->pkt_len    = (uint16_t)(dw0 & 0x3FFF);
    out->drvinfo_sz = (uint8_t)(((dw0 >> 16) & 0xF) * 8);
    out->shift_sz   = (uint8_t)((dw0 >> 24) & 0x3);
    out->crc_err    = (uint8_t)((dw0 >> 14) & 1);
    out->icv_err    = (uint8_t)((dw0 >> 15) & 1);
    out->qos        = (uint8_t)((dw0 >> 23) & 1);
    out->physt      = (uint8_t)((dw0 >> 26) & 1);

    int off = RXDESC_SIZE + out->drvinfo_sz + out->shift_sz;
    if (off + out->pkt_len > len) return -2;
    *frame_off = off;
    return 0;
}

int rtl_monitor(rtl_dev *d, const char *pcap_path, int seconds)
{
    static uint8_t buf[65536];
    static uint8_t out[65536];
    int fd = pcap_open_file(pcap_path, 127);
    if (fd < 0) return -1;

    printf("[mon] capturing to %s (radiotap), %d s\n", pcap_path, seconds);
    long frames = 0;

    for (int tick = 0; tick < seconds * 10; tick++) {
        int n = rtl_bulk_in(d, buf, sizeof(buf), 100);
        if (n <= 0) continue;

        int off = 0;
        while (off + RXDESC_SIZE <= n) {
            rx_info_t info;
            int foff = 0;
            if (rtl_rx_parse(buf + off, n - off, &info, &foff)) break;
            if (info.pkt_len == 0) break;

            if (!info.crc_err && !info.icv_err) {
                int ch = 6;
                int rt = 0;
                radiotap_write(out, &rt, ch, 0);
                if (rt + info.pkt_len < (int)sizeof(out)) {
                    memcpy(out + rt, buf + off + foff, info.pkt_len);
                    pcap_write(fd, out, (uint32_t)(rt + info.pkt_len));
                    frames++;
                }
            }

            /*
             * Advance exactly like recvbuf2recvframe() does
             * (ref/rtl8188eus/hal/rtl8188e/usb/usb_ops_linux.c:164-224):
             * the next sub-packet starts at
             *   RXDESC_SIZE + drvinfo_sz + shift_sz + pkt_len
             * rounded up to 128 bytes for RX_AGG_DMA/MIX, 4 for RX_AGG_USB.
             * foff (= 24 + drvinfo_sz + shift_sz) is relative to the current
             * sub-packet, so foff + pkt_len is the unrounded sub-packet size.
             * The old code skipped the rounding, so any aggregated buffer
             * walked into the middle of the next descriptor.
             */
            int total = RXDESC_SIZE + info.drvinfo_sz + info.shift_sz
                      + info.pkt_len;
            int step128 = (total + 127) & ~127;
            int step = step128;
            if (off + step128 > n) {
                int step4 = (total + 3) & ~3;
                if (off + step4 <= n) step = step4;
            }
            if (step <= 0) break;
            off += step;
        }
    }
    printf("[mon] %ld frames written\n", frames);
    return 0;
}
