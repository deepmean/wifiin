#include "rtl8188.h"
#include <stdio.h>

/* Restore the TX-power registers that the BB table overwrites.
 *
 * tools/phy_stage.py psnap snapshots them right after power-on (EFUSE autoload
 * has already written the calibrated values) into tables/txpower.bin, using the
 * same 8-byte (addr, value) layout as the other tables.  papply replays the
 * JSON twin; this is the C equivalent, so wifiin.exe bringup and the Python
 * chain leave the same TX power behind.
 *
 * The file is optional: a missing snapshot is not an error, it only means the
 * BB table values stay.
 */
int rtl_restore_txpower(rtl_dev *d, const char *path)
{
    FILE *f = fopen(path, "rb");
    if (!f) {
        printf("      no txpower snapshot (%s), skipping\n", path);
        return 0;
    }

    uint32_t pair[2];
    int n = 0;
    while (fread(pair, sizeof(pair), 1, f) == 1) {
        if (rtl_write32(d, pair[0], pair[1])) { fclose(f); return -1; }
        n++;
    }
    fclose(f);
    printf("      txpower restored (%d regs)\n", n);
    return 0;
}
