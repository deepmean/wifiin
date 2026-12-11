#include "rtl8188.h"
#include <string.h>

static void put_le16(uint8_t *p, uint16_t v) { p[0] = v & 0xFF; p[1] = (v >> 8) & 0xFF; }

size_t frame_deauth(uint8_t *b, const uint8_t bssid[6], const uint8_t sta[6],
                    uint16_t reason)
{
    /* 802.11 mgmt deauth: 24-byte header + reason */
    b[0] = 0xC0; b[1] = 0x00;                 /* frame control */
    put_le16(b + 2, 0x013A);                  /* duration */
    memcpy(b + 4,  sta,   6);                 /* DA */
    memcpy(b + 10, bssid, 6);                 /* SA */
    memcpy(b + 16, bssid, 6);                 /* BSSID */
    put_le16(b + 22, 0x0070);                 /* seq */
    put_le16(b + 24, reason);
    return 26;
}

static size_t put_ssid(uint8_t *ie, const char *ssid)
{
    size_t n = strlen(ssid);
    if (n > 32) n = 32;
    ie[0] = 0; ie[1] = (uint8_t)n;
    memcpy(ie + 2, ssid, n);
    return 2 + n;
}

size_t frame_beacon(uint8_t *b, const uint8_t bssid[6], const char *ssid, int channel)
{
    b[0] = 0x80; b[1] = 0x00;
    put_le16(b + 2, 0);
    memset(b + 4, 0xFF, 6);
    memcpy(b + 10, bssid, 6);
    memcpy(b + 16, bssid, 6);
    put_le16(b + 22, 0);
    memset(b + 24, 0, 8);                     /* timestamp */
    put_le16(b + 32, 0x0064);                 /* beacon interval */
    put_le16(b + 34, 0x0431);                 /* cap: ESS + privacy + short slot */

    uint8_t *p = b + 36;
    p += put_ssid(p, ssid);
    p[0] = 1; p[1] = 1; p[2] = (uint8_t)channel; p += 3;   /* DS param */
    p[0] = 3; p[1] = 1; p[2] = (uint8_t)channel; p += 3;   /* DS param set */
    static const uint8_t rates[] = {1, 8, 0x82, 0x84, 0x8B, 0x96};
    p[0] = 1; p[1] = sizeof(rates); memcpy(p + 2, rates, sizeof(rates)); p += 2 + sizeof(rates);
    return (size_t)(p - b);
}

size_t frame_probe_req(uint8_t *b, const char *ssid)
{
    b[0] = 0x40; b[1] = 0x00;
    put_le16(b + 2, 0);
    memset(b + 4, 0xFF, 6);
    memset(b + 10, 0x02, 6);
    memset(b + 16, 0xFF, 6);
    put_le16(b + 22, 0);
    uint8_t *p = b + 24;
    p += put_ssid(p, ssid);
    static const uint8_t rates[] = {1, 8, 0x82, 0x84, 0x8B, 0x96};
    p[0] = 1; p[1] = sizeof(rates); memcpy(p + 2, rates, sizeof(rates)); p += 2 + sizeof(rates);
    return (size_t)(p - b);
}

