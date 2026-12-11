#include "rtl8188.h"
#include <stdio.h>
#include <string.h>

#ifdef _WIN32
#include <io.h>
#define WRITE _write
#define FILENO _fileno
#else
#include <unistd.h>
#define WRITE write
#define FILENO fileno
#endif

static void le32(uint8_t *p, uint32_t v)
{ p[0]=v&0xFF; p[1]=(v>>8)&0xFF; p[2]=(v>>16)&0xFF; p[3]=(v>>24)&0xFF; }
static void le16(uint8_t *p, uint16_t v) { p[0]=v&0xFF; p[1]=(v>>8)&0xFF; }

static FILE *g_pcap = NULL;

int pcap_open_file(const char *path, uint32_t linktype)
{
    g_pcap = fopen(path, "wb");
    if (!g_pcap) { perror(path); return -1; }
    uint8_t gh[24] = {0};
    le32(gh + 0,  0xA1B2C3D4u);   /* magic */
    le16(gh + 4,  2); le16(gh + 6, 4);
    le32(gh + 8,  0); le32(gh + 12, 0);
    le32(gh + 16, 262144);        /* snaplen */
    le32(gh + 20, linktype);      /* 127 = radiotap */
    fwrite(gh, 1, 24, g_pcap);
    fflush(g_pcap);
    return FILENO(g_pcap);
}

int pcap_write(int fd, const void *data, uint32_t len)
{
    uint8_t hdr[16];
    static uint32_t ts = 0;
    le32(hdr + 0, ts++); le32(hdr + 4, 0);
    le32(hdr + 8, len);  le32(hdr + 12, len);
    if (WRITE(fd, hdr, 16) != 16) return -1;
    if (WRITE(fd, data, len) != (int)len) return -1;
    return 0;
}

/*
 * 13-byte radiotap: present = FLAGS(bit1)|CHANNEL(bit3)
 *   [0] version  [1] pad  [2:3] len  [4:7] present
 *   [8] flags    [9:10] freq(MHz)     [11:12] channel flags
 */
void radiotap_write(uint8_t *buf, int *len, int channel, int flags)
{
    uint16_t freq;
    uint16_t cflags;

    if (channel == 14)        freq = 2484;
    else if (channel <= 13)   freq = (uint16_t)(2412 + (channel - 1) * 5);
    else                      freq = (uint16_t)(5000 + channel * 5);

    cflags = (channel <= 14) ? 0x00A0 : 0x0140;   /* OFDM / 5GHz */

    buf[0] = 0;  buf[1] = 0;
    buf[2] = 13; buf[3] = 0;
    buf[4] = 0x0A; buf[5] = 0; buf[6] = 0; buf[7] = 0;   /* FLAGS|CHANNEL */
    buf[8] = (uint8_t)flags;
    le16(buf + 9,  freq);
    le16(buf + 11, cflags);
    *len = 13;
}
