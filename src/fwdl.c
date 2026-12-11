#include "rtl8188.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
static void sleep_ms(int ms) { Sleep((DWORD)ms); }
#else
#include <unistd.h>
static void sleep_ms(int ms) { usleep((useconds_t)ms * 1000); }
#endif

/* Ported 1:1 from rtl8188eus/hal/rtl8188e/rtl8188e_hal_init.c:
   _FWDownloadEnable_8188E / _BlockWrite / polling_fwdl_chksum */

static int fwdl_enable(rtl_dev *d, int enable)
{
    uint8_t tmp;
    if (rtl_read8(d, REG_MCUFWDL, &tmp)) return -1;
    if (enable) {
        if (rtl_write8(d, REG_MCUFWDL, (uint8_t)(tmp | 0x01))) return -1;
        if (rtl_read8(d, REG_MCUFWDL + 2, &tmp)) return -1;
        if (rtl_write8(d, REG_MCUFWDL + 2, (uint8_t)(tmp & 0xf7))) return -1; /* 8051 reset */
    } else {
        if (rtl_write8(d, REG_MCUFWDL, (uint8_t)(tmp & 0xfe))) return -1;
        if (rtl_write8(d, REG_MCUFWDL + 1, 0x00)) return -1;
    }
    return 0;
}

#define MAX_REG_BLOCK_SIZE 196

static int block_write(rtl_dev *d, const uint8_t *buf, uint32_t size)
{
    uint32_t p1 = MAX_REG_BLOCK_SIZE;
    uint32_t n1 = size / p1, rem1 = size % p1;
    uint32_t off = 0;

    for (uint32_t i = 0; i < n1; i++) {
        if (rtl_writeN(d, FW_8188E_START_ADDRESS + i * p1,
                       buf + i * p1, (uint16_t)p1)) return -1;
    }
    off = n1 * p1;

    /* phase 2: 8-byte blocks, phase 3: byte writes */
    uint32_t n2 = rem1 / 8, rem2 = rem1 % 8;
    for (uint32_t i = 0; i < n2; i++) {
        if (rtl_writeN(d, FW_8188E_START_ADDRESS + off + i * 8,
                       buf + off + i * 8, 8)) return -1;
    }
    off += n2 * 8;
    for (uint32_t i = 0; i < rem2; i++) {
        if (rtl_write8(d, FW_8188E_START_ADDRESS + off + i, buf[off + i])) return -1;
    }
    return 0;
}

static int poll_chksum(rtl_dev *d, int timeout_ms)
{
    for (int waited = 0; waited < timeout_ms; waited += 10) {
        uint32_t v = 0;
        if (rtl_read32(d, REG_MCUFWDL, &v)) return -1;
        if (v & FWDL_CHKSUM_RPT) return 0;
        sleep_ms(10);
    }
    fprintf(stderr, "[fw] checksum report timeout\n");
    return -1;
}

int rtl_fw_ready(rtl_dev *d)
{
    uint32_t v = 0;
    if (rtl_read32(d, REG_MCUFWDL, &v)) return -1;
    return (v & FWDL_CHKSUM_RPT) ? 1 : 0;
}

int rtl_fw_download(rtl_dev *d, const char *path)
{
    FILE *f = fopen(path, "rb");
    if (!f) { perror(path); return -1; }
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (sz <= 0) { fclose(f); return -1; }

    uint8_t *img = malloc((size_t)sz);
    if (!img) { fclose(f); return -1; }
    if (fread(img, 1, (size_t)sz, f) != (size_t)sz) { fclose(f); free(img); return -1; }
    fclose(f);

    printf("[fw] image %ld bytes\n", sz);

    uint8_t mcu;
    if (rtl_read8(d, REG_MCUFWDL, &mcu) == 0 && (mcu & RAM_DL_SEL)) {
        rtl_write8(d, REG_MCUFWDL, 0x00);
    }
    /* reset fwdl checksum flag */
    if (rtl_read8(d, REG_MCUFWDL, &mcu) == 0)
        rtl_write8(d, REG_MCUFWDL, (uint8_t)(mcu | FWDL_CHKSUM_RPT));

    if (fwdl_enable(d, 1)) { free(img); return -1; }
    int r = block_write(d, img, (uint32_t)sz);
    if (fwdl_enable(d, 0)) { free(img); return -1; }
    free(img);
    if (r) return -1;

    if (poll_chksum(d, 2000)) return -1;
    printf("[fw] checksum OK, firmware running\n");
    return 0;
}
