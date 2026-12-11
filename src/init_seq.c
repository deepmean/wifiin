#include "rtl8188.h"
#include <stdio.h>
#include <stdlib.h>

typedef struct {
    uint32_t base;
    uint32_t offset;
    uint32_t msk;
    uint32_t value;
    uint32_t cmd;
} pwr_cfg_t;

#define PWR_CMD_WRITE   0x01
#define PWR_CMD_POLLING 0x02
#define PWR_CMD_DELAY   0x03

int rtl_replay_pwrseq(rtl_dev *d, const char *path)
{
    FILE *f = fopen(path, "rb");
    if (!f) { perror(path); return -1; }

    printf("[init] replaying %s\n", path);
    pwr_cfg_t c;
    int n = 0, applied = 0;

    while (fread(&c, sizeof(c), 1, f) == 1) {
        n++;
        uint32_t reg = c.base + c.offset;

        if (c.cmd == PWR_CMD_WRITE) {
            /* vendor HalPwrSeqCmdParsing uses an 8-bit read-modify-write at the
               byte offset.  A 32-bit RMW here writes 4 bytes starting at
               base+offset and clobbers SYS_CLKR (handover defect #9). */
            uint8_t cur = 0;
            if (rtl_read8(d, reg, &cur)) { fclose(f); return -1; }
            uint8_t nv = (uint8_t)((cur & ~(uint32_t)c.msk) | (c.value & c.msk));
            if (rtl_write8(d, reg, nv)) { fclose(f); return -1; }
            applied++;
        } else if (c.cmd == PWR_CMD_POLLING || c.cmd == PWR_CMD_DELAY) {
            continue;   /* 上电序列里的延时/轮询对注入不关键，跳过 */
        }
    }
    fclose(f);
    printf("[init] %d entries, %d writes applied\n", n, applied);
    return 0;
}
