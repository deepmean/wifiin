#include "rtl8188.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void usage(void)
{
    puts("wifiin — RTL8188EUS (0bda:8179) native monitor/injection tool\n"
         "  wifiin info                       列出设备与 SYS_CFG\n"
         "  wifiin reg <hex>                  读 32-bit 寄存器\n"
         "  wifiin fw <rtl8188eufw.bin>       下载固件\n"
         "  wifiin init <poweron.bin>         回放上电序列表\n"
         "  wifiin bringup <tables_dir> <fw.bin> <ch>   完整初始化（上电/队列/固件/MAC/BB/RF/信道）\n"
         "  wifiin tx <ch>                    发 10 个 WifiIn-Test 信标\n"
         "  wifiin mon <out.pcap> [sec]       监听模式抓包 (radiotap)\n"
         "  wifiin deauth <bssid> <sta> [n]   注入 deauth 帧\n"
         "  wifiin beacon <bssid> <ssid> <ch> 注入 beacon 帧\n"
         "  wifiin probe <ssid>               注入 probe request\n"
         "\n可选环境变量: WIFIIN_QSEL(hex) WIFIIN_RATE(dec) WIFIIN_EP(hex)");
}

static int parse_mac(const char *s, uint8_t out[6])
{
    unsigned v[6];
    if (sscanf(s, "%x:%x:%x:%x:%x:%x", &v[0],&v[1],&v[2],&v[3],&v[4],&v[5]) != 6)
        return -1;
    for (int i = 0; i < 6; i++) out[i] = (uint8_t)v[i];
    return 0;
}

int main(int argc, char **argv)
{
    if (argc < 2) { usage(); return 1; }
    rtl_dev *d = rtl_open();
    if (!d) return 2;

    uint8_t qsel = 0x10, rate = 0;
    if (getenv("WIFIIN_QSEL")) qsel = (uint8_t)strtoul(getenv("WIFIIN_QSEL"), NULL, 16);
    if (getenv("WIFIIN_RATE")) rate = (uint8_t)strtoul(getenv("WIFIIN_RATE"), NULL, 10);

    int rc = 0;

    if (!strcmp(argv[1], "info")) {
        uint32_t syscfg = 0, mcu = 0;
        rtl_read32(d, REG_SYS_CFG, &syscfg);
        rtl_read32(d, REG_MCUFWDL, &mcu);
        printf("SYS_CFG   = 0x%08X\n", syscfg);
        printf("MCUFWDL   = 0x%08X  (fw_ready=%d)\n", mcu, (mcu & FWDL_CHKSUM_RPT) ? 1 : 0);

    } else if (!strcmp(argv[1], "reg") && argc >= 3) {
        uint32_t v = 0;
        if (rtl_read32(d, (uint32_t)strtoul(argv[2], NULL, 16), &v)) rc = 3;
        else printf("0x%08X = 0x%08X\n", (unsigned)strtoul(argv[2], NULL, 16), v);

    } else if (!strcmp(argv[1], "fw") && argc >= 3) {
        rc = rtl_fw_download(d, argv[2]) ? 4 : 0;

    } else if (!strcmp(argv[1], "init") && argc >= 3) {
        rc = rtl_replay_pwrseq(d, argv[2]) ? 7 : 0;

    } else if (!strcmp(argv[1], "bringup") && argc >= 5) {
        rc = rtl_bringup(d, argv[2], argv[3], atoi(argv[4])) ? 8 : 0;

    } else if (!strcmp(argv[1], "tx") && argc >= 3) {
        int ch = atoi(argv[2]);
        uint8_t f[512];
        uint8_t bssid[6] = { 0x02, 0x11, 0x22, 0x33, 0x44, 0x55 };
        size_t len = frame_beacon(f, bssid, "WifiIn-Test", ch);
        int ok = 0;
        for (int i = 0; i < 10; i++) {
            if (rtl_send_frame(d, f, (uint16_t)len, 0x12, 0, 0) < 0) break;
            ok++;
        }
        printf("[tx] %d/10 frames sent\n", ok);

    } else if (!strcmp(argv[1], "mon") && argc >= 3) {
        int sec = (argc >= 4) ? atoi(argv[3]) : 30;
        rc = rtl_monitor(d, argv[2], sec) ? 5 : 0;

    } else if (!strcmp(argv[1], "deauth") && argc >= 4) {
        uint8_t bssid[6], sta[6], f[64];
        if (parse_mac(argv[2], bssid) || parse_mac(argv[3], sta)) { puts("bad mac"); rc = 1; }
        else {
            int n = (argc >= 5) ? atoi(argv[4]) : 64;
            size_t len = frame_deauth(f, bssid, sta, 7);
            for (int i = 0; i < n; i++) {
                if (rtl_send_frame(d, f, (uint16_t)len, qsel, rate, 0) < 0) { rc = 6; break; }
                printf("\r[tx] deauth %d/%d", i + 1, n); fflush(stdout);
            }
            puts("");
        }

    } else if (!strcmp(argv[1], "beacon") && argc >= 5) {
        uint8_t bssid[6], f[512];
        if (parse_mac(argv[2], bssid)) { puts("bad mac"); rc = 1; }
        else {
            size_t len = frame_beacon(f, bssid, argv[3], atoi(argv[4]));
            printf("[tx] beacon ssid=%s ch=%s len=%zu -> %d\n",
                   argv[3], argv[4], len,
                   rtl_send_frame(d, f, (uint16_t)len, qsel, rate, 0));
        }

    } else if (!strcmp(argv[1], "probe") && argc >= 3) {
        uint8_t f[128];
        size_t len = frame_probe_req(f, argv[2]);
        printf("[tx] probe req ssid=%s len=%zu -> %d\n", argv[2], len,
               rtl_send_frame(d, f, (uint16_t)len, qsel, rate, 0));
    } else {
        usage(); rc = 1;
    }

    rtl_close(d);
    return rc;
}
