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
#define FW_HEADER_SIZE     32    /* vendor header at the head of rtl8188eufw.bin */

/*
 * 实机验证 + 源码对照结论（_PageWrite / _WriteFW）：
 *   固件按 4KB 分页写入。每页先把页号写进 REG_MCUFWDL+2 的 bit[2:0]，
 *   页内地址从 FW_8188E_START_ADDRESS 重新从 0 开始累加。
 *   用绝对地址线性写到 0x4000 之后芯片会 stall 控制端点（ERROR_GEN_FAILURE）。
 */
#define MAX_DLFW_PAGE_SIZE 4096

static int set_page(rtl_dev *d, uint32_t page)
{
    uint8_t v = 0;
    if (rtl_read8(d, REG_MCUFWDL + 2, &v)) return -1;
    v = (uint8_t)((v & 0xF8) | (page & 0x07));
    return rtl_write8(d, REG_MCUFWDL + 2, v);
}

/* 页内块写：地址始终从 FW_START 起算 */
static int block_write(rtl_dev *d, const uint8_t *buf, uint32_t size)
{
    uint32_t off = 0;
    while (off < size) {
        uint32_t n = size - off;
        if (n > MAX_REG_BLOCK_SIZE) n = MAX_REG_BLOCK_SIZE;
        if (rtl_writeN(d, FW_8188E_START_ADDRESS + off, buf + off, (uint16_t)n))
            return -1;
        off += n;
    }
    return 0;
}

static int write_fw(rtl_dev *d, const uint8_t *buf, uint32_t size)
{
    uint32_t pages = size / MAX_DLFW_PAGE_SIZE;
    uint32_t rem   = size % MAX_DLFW_PAGE_SIZE;

    for (uint32_t p = 0; p < pages; p++) {
        if (set_page(d, p)) return -1;
        if (block_write(d, buf + p * MAX_DLFW_PAGE_SIZE, MAX_DLFW_PAGE_SIZE)) return -1;
    }
    if (rem) {
        if (set_page(d, pages)) return -1;
        if (block_write(d, buf + pages * MAX_DLFW_PAGE_SIZE, rem)) return -1;
    }
    printf("[fw] %u bytes in %u page(s) + %u bytes\n", size, pages, rem);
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

    if (sz <= FW_HEADER_SIZE) { fclose(f); free(img); return -1; }
    /* 前 32 字节是厂商头，必须跳过（rtl8188e_hal_init.c: pFirmwareBuf + 32） */
    memmove(img, img + FW_HEADER_SIZE, (size_t)sz - FW_HEADER_SIZE);
    sz -= FW_HEADER_SIZE;
    printf("[fw] payload %ld bytes (stripped %d-byte header)\n", sz, FW_HEADER_SIZE);

    uint8_t mcu;
    if (rtl_read8(d, REG_MCUFWDL, &mcu) == 0 && (mcu & RAM_DL_SEL)) {
        rtl_write8(d, REG_MCUFWDL, 0x00);
    }
    /* reset fwdl checksum flag */
    if (rtl_read8(d, REG_MCUFWDL, &mcu) == 0)
        rtl_write8(d, REG_MCUFWDL, (uint8_t)(mcu | FWDL_CHKSUM_RPT));

    if (fwdl_enable(d, 1)) { free(img); return -1; }
    int r = write_fw(d, img, (uint32_t)sz);
    if (fwdl_enable(d, 0)) { free(img); return -1; }
    free(img);
    if (r) return -1;

    if (poll_chksum(d, 2000)) return -1;
    printf("[fw] checksum OK, firmware running\n");
    return 0;
}
