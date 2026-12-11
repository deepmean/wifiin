#pragma once
#include <stdint.h>
#include <stddef.h>

/* ---- USB ---- */
#define RTL_VID              0x0BDA
#define RTL_PID_8188EUS      0x8179
#define EP_BULK_OUT          0x02   /* TX */
#define EP_BULK_IN           0x81   /* RX */
#define EP_INT_IN            0x83   /* C2H events */

#define VENQT_READ           0xC0
#define VENQT_WRITE          0x40

/* 1 = dry-run: record register writes to stdout instead of touching hardware */
extern int rtl_dry_run;
#define VENQT_REQ            0x05

/* ---- registers (from hal_com_reg.h / rtl8188e_hal.h) ---- */
#define REG_SYS_CFG          0x00F0
#define REG_SYS_FUNC_EN      0x0002
#define REG_CR               0x0100
#define REG_TXPAUSE          0x0522
#define REG_EFUSE_CTRL       0x0030
#define REG_EFUSE_TEST       0x0034
#define REG_MCUFWDL          0x0080
#define REG_MCUFWDL_ROM_DLEN 0x0084
#define FW_8188E_START_ADDRESS 0x1000
#define FWDL_CHKSUM_RPT      (1u << 2)   /* FWDL_ChkSum_rpt = BIT(2) */
#define RAM_DL_SEL           (1u << 7)

/* ---- descriptor sizes ---- */
#define TXDESC_SIZE          32     /* 8188E: 8 dwords */
#define RXDESC_SIZE          24     /* struct recv_stat: 6 dwords on 8188E */

#define BB_LSSI              0x840

/* ---- MAC page bookkeeping (ref/rtl8188eus/include/rtl8188e_hal.h) ----
 * The previous values came from ref/rtl8188eu-classic (TX page boundary
 * 0xAA, LLT last entry 176, RX boundary 0x23FF); the newer reference driver
 * reserves a full 8-page beacon area and a 10 KB RX FIFO:
 *   RX_DMA_SIZE_88E          0x2800  (:114, CONFIG_USB_HCI)
 *   RX_DMA_RESERVD_FW_FEATURE 0x200  (:125)
 *   MAX_RX_DMA_BUFFER_SIZE   0x2600  (:127)
 *   TOTAL_PAGE_NUMBER_88E    0xAF    (:152, 0xB0 - 1)
 *   TX_TOTAL_PAGE_NUMBER     0xA7    (:156, minus BCNQ 8 and WOWLAN 0)
 *   TX_PAGE_BOUNDARY         0xA8    (:157)
 *   LAST_ENTRY_OF_TX_PKT_BUFFER_8188E 175  (hal_com_reg.h:1815)
 */
#define RTL_RX_DMA_SIZE            0x2800u
#define RTL_RX_DMA_RESERVED_FW     0x200u
#define RTL_MAX_RX_DMA_BUFFER_SIZE (RTL_RX_DMA_SIZE - RTL_RX_DMA_RESERVED_FW)
#define RTL_RX_PAGE_BOUNDARY       (RTL_MAX_RX_DMA_BUFFER_SIZE - 1)   /* 0x25FF */
#define RTL_TOTAL_PAGE_NUMBER      0xAFu
#define RTL_BCNQ_PAGE_NUM          0x08u
#define RTL_WOWLAN_PAGE_NUM        0x00u
#define RTL_TX_TOTAL_PAGE_NUMBER   (RTL_TOTAL_PAGE_NUMBER - RTL_BCNQ_PAGE_NUM \
                                    - RTL_WOWLAN_PAGE_NUM)            /* 0xA7 */
#define RTL_TX_PAGE_BOUNDARY       (RTL_TX_TOTAL_PAGE_NUMBER + 1)     /* 0xA8 */
#define RTL_LLT_LAST_TX_ENTRY      175

/* table kinds for replay */
#define TBL_MAC              0
#define TBL_BB               1
#define TBL_RF               2
#define TBL_PWRSEQ           3

typedef struct { uint32_t txdw[TXDESC_SIZE / 4]; } tx_desc_t;
typedef struct { uint32_t rxdw[RXDESC_SIZE / 4]; } rx_desc_t;

typedef struct rtl_dev rtl_dev;

rtl_dev *rtl_open(void);
void     rtl_close(rtl_dev *d);

int rtl_read8 (rtl_dev *d, uint32_t reg, uint8_t  *v);
int rtl_write8(rtl_dev *d, uint32_t reg, uint8_t   v);
int rtl_read16(rtl_dev *d, uint32_t reg, uint16_t *v);
int rtl_write16(rtl_dev *d, uint32_t reg, uint16_t v);
int rtl_read32(rtl_dev *d, uint32_t reg, uint32_t *v);
int rtl_write32(rtl_dev *d, uint32_t reg, uint32_t v);
int rtl_writeN (rtl_dev *d, uint32_t reg, const void *buf, uint16_t len);

int rtl_bulk_out(rtl_dev *d, const void *buf, int len, int timeout_ms);
int rtl_bulk_in (rtl_dev *d, void *buf, int len, int timeout_ms);

/* fwdl.c */
int rtl_fw_download(rtl_dev *d, const char *path);
int rtl_fw_ready(rtl_dev *d);

/* init_seq.c */
int rtl_replay_pwrseq(rtl_dev *d, const char *path);

/* phy8188e.c */
int rtl_replay_table(rtl_dev *d, const char *path, int kind);
int rtl_init_power(rtl_dev *d, const char *poweron_bin);
int rtl_init_queues(rtl_dev *d);
int rtl_bb_enable(rtl_dev *d);
int rtl_set_channel(rtl_dev *d, int ch);
int rtl_bbturnon(rtl_dev *d);
int rtl_rxset(rtl_dev *d);
int rtl_init_llt(rtl_dev *d);
int rtl_rfpath(rtl_dev *d);
int rtl_lck(rtl_dev *d, int ch);
int rtl_bringup(rtl_dev *d, const char *tdir, const char *fwpath, int ch);

/* vendor_init.c -- vendor-exact MAC bookkeeping block */
int rtl_vendor_llt(rtl_dev *d, uint32_t bndy);
int rtl_vendor_bookkeeping(rtl_dev *d, int ch, const char *tdir);

/* iqk8188e.c */
int rtl_iqk(rtl_dev *d, int ch);

/* tx.c */
void rtl_txdesc_init(tx_desc_t *desc, uint16_t frame_len, uint8_t qsel,
                     uint8_t rate, int use_rts);
int  rtl_send_frame(rtl_dev *d, const uint8_t *frame, uint16_t len,
                    uint8_t qsel, uint8_t rate, int use_rts);

/* frame.c */
size_t frame_deauth(uint8_t *buf, const uint8_t bssid[6], const uint8_t sta[6], uint16_t reason);
size_t frame_beacon(uint8_t *buf, const uint8_t bssid[6], const char *ssid, int channel);
size_t frame_probe_req(uint8_t *buf, const char *ssid);

/* rx.c / pcap.c */
typedef struct {
    uint16_t pkt_len;
    uint8_t  drvinfo_sz;
    uint8_t  shift_sz;
    uint8_t  crc_err;
    uint8_t  icv_err;
    uint8_t  qos;
    uint8_t  physt;
} rx_info_t;

int  rtl_rx_parse(const uint8_t *buf, int len, rx_info_t *out, int *frame_off);
int  rtl_monitor(rtl_dev *d, const char *pcap_path, int seconds);
void radiotap_write(uint8_t *buf, int *len, int channel, int flags);
int  pcap_open_file(const char *path, uint32_t linktype);
int  pcap_write(int fd, const void *data, uint32_t len);
