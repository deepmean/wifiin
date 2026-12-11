#include "rtl8188.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int rtl_monitor(rtl_dev *d, const char *pcap_path, int seconds)
{
    static uint8_t buf[65536];
    int fd = pcap_open_file(pcap_path, 127);
    if (fd < 0) return -1;

    printf("[mon] capturing to %s (linktype=radiotap)\n", pcap_path);
    for (int i = 0; i < seconds * 10; i++) {
        int n = rtl_bulk_in(d, buf, sizeof(buf), 100);
        if (n <= 0) continue;

        int off = 0;
        while (off + RXDESC_SIZE <= n) {
            rx_desc_t *rd = (rx_desc_t *)(buf + off);
            uint32_t len = rd->rxdw[0] & 0x00003FFF;
            if (len == 0 || off + RXDESC_SIZE + (int)len > n) break;

            if (len > 1600) { off += RXDESC_SIZE + len; continue; }
            uint8_t frame[1600 + 64];
            int rt_len = 0;
            int ch = getenv("WIFIIN_CH") ? atoi(getenv("WIFIIN_CH")) : 6;
            radiotap_write(frame, &rt_len, ch, 0);
            memcpy(frame + rt_len, buf + off + RXDESC_SIZE, len);
            pcap_write(fd, frame, (uint32_t)(rt_len + len));
            off += RXDESC_SIZE + len;
        }
    }
    printf("[mon] done\n");
    return 0;
}
