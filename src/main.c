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
         "  wifiin selftest                   离线自测（描述符/ RX 解析/ pcap）\n"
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

/* 不需要硬件的自测：TX 描述符校验和 / RX 描述符解析 / pcap 写盘 */
static int cmd_selftest(void)
{
    int fails = 0;

    /* 1. TX descriptor: len=77, qsel=0x12 -> dw0=0xE020004D, checksum=0x73ED */
    tx_desc_t desc;
    rtl_txdesc_init(&desc, 77, 0x12, 0, 0);
    printf("[1] txdesc dw0=0x%08X dw1=0x%08X cs=0x%04X ",
           desc.txdw[0], desc.txdw[1], desc.txdw[7] & 0xFFFF);
    if (desc.txdw[0] == 0xE020004Du && desc.txdw[1] == 0x00001200u &&
        (desc.txdw[7] & 0xFFFF) == 0x73EDu) {
        puts("OK");
    } else {
        puts("FAIL"); fails++;
    }

    /* 2. RX descriptor: pkt_len=100, drvinfo=2*8=16 -> frame_off=24+16=40 */
    uint8_t rx[256];
    memset(rx, 0, sizeof(rx));
    uint32_t dw0 = 100u | (2u << 16);          /* pkt_len=100, drvinfo_sz=2 */
    rx[0] = (uint8_t)(dw0 & 0xFF);
    rx[1] = (uint8_t)((dw0 >> 8) & 0xFF);
    rx[2] = (uint8_t)((dw0 >> 16) & 0xFF);
    rx[3] = (uint8_t)((dw0 >> 24) & 0xFF);
    rx_info_t info;
    int foff = -1;
    int rc = rtl_rx_parse(rx, sizeof(rx), &info, &foff);
    printf("[2] rxparse rc=%d len=%u drvinfo=%u off=%d ",
           rc, info.pkt_len, info.drvinfo_sz, foff);
    if (rc == 0 && info.pkt_len == 100 && info.drvinfo_sz == 16 && foff == 40) {
        puts("OK");
    } else {
        puts("FAIL"); fails++;
    }

    /* 3. pcap 写盘 + radiotap 头 */
    const char *tmp = "selftest.pcap";
    int fd = pcap_open_file(tmp, 127);
    uint8_t out[128];
    int rl = 0;
    radiotap_write(out, &rl, 1, 0);
    if (fd >= 0 && rl > 0) {
        pcap_write(fd, out, (uint32_t)rl);
    printf("[3] pcap radiotap_len=%d ", rl);
        FILE *f = fopen(tmp, "rb");
        long sz = 0;
        if (f) { fseek(f, 0, SEEK_END); sz = ftell(f); fclose(f); }
        printf("file=%ld bytes %s\n", sz, (sz > 24) ? "OK" : "FAIL");
        if (sz <= 24) fails++;
    } else {
        puts("[3] pcap FAIL"); fails++;
    }

    /* 4. injected frames: byte-exact layout */
    uint8_t fr[512];
    uint8_t bssid[6] = { 0x50, 0x4F, 0x3B, 0x0B, 0x6D, 0x0E };
    uint8_t sta[6]   = { 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF };

    size_t dl = frame_deauth(fr, bssid, sta, 7);
    int ok4 = (dl == 26) && fr[0] == 0xC0 && fr[1] == 0x00
              && !memcmp(fr + 4, sta, 6) && !memcmp(fr + 10, bssid, 6)
              && !memcmp(fr + 16, bssid, 6) && fr[24] == 7 && fr[25] == 0;
    printf("[4] deauth len=%u fc=0x%02X reason=%u ", (unsigned)dl, fr[0], fr[24]);
    puts(ok4 ? "OK" : "FAIL");
    if (!ok4) fails++;

    size_t bl = frame_beacon(fr, bssid, "WifiIn-Test", 1);
    /* SSID IE starts at 36: id=0,len=11,"WifiIn-Test"; then DS param id=3,len=1,ch=1 */
    int ssid_ok = bl > 36 + 2 + 11 && fr[36] == 0 && fr[37] == 11
                  && !memcmp(fr + 38, "WifiIn-Test", 11);
    int ds_ok = fr[49] == 3 && fr[50] == 1 && fr[51] == 1;
    /* no bogus 1-byte "rate" IE (ID 1 len 1) anywhere in the IE area */
    int bogus = 0;
    for (size_t i = 36; i + 1 < bl; ) {
        uint8_t id = fr[i], ln = fr[i + 1];
        if (id == 1 && ln == 1) bogus = 1;
        i += 2 + ln;
    }
    printf("[5] beacon len=%u ssid=%s ds=%s bogusIE=%s ",
           (unsigned)bl, ssid_ok ? "ok" : "bad", ds_ok ? "ok" : "bad", bogus ? "yes" : "no");
    puts((ssid_ok && ds_ok && !bogus && fr[0] == 0x80) ? "OK" : "FAIL");
    if (!(ssid_ok && ds_ok && !bogus && fr[0] == 0x80)) fails++;

    size_t pl = frame_probe_req(fr, "WifiIn-Test");
    int ok6 = (pl == 24 + 13 + 8) && fr[0] == 0x40 && fr[4] == 0xFF;
    printf("[6] probe len=%u fc=0x%02X ", (unsigned)pl, fr[0]);
    puts(ok6 ? "OK" : "FAIL");
    if (!ok6) fails++;

    printf("[%s] selftest\n", fails ? "FAIL" : "PASS");
    return fails ? 1 : 0;
}

int main(int argc, char **argv)
{
    if (argc < 2) { usage(); return 1; }
    if (!strcmp(argv[1], "selftest")) return cmd_selftest();
    if (getenv("WIFIIN_DRY")) rtl_dry_run = 1;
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
