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
#define VENQT_REQ            0x05

/* ---- registers (from hal_com_reg.h / rtl8188e_hal.h) ---- */
#define REG_SYS_CFG          0x00F0
#define REG_EFUSE_CTRL       0x0030
#define REG_EFUSE_TEST       0x0034
#define REG_MCUFWDL          0x0080
#define REG_MCUFWDL_ROM_DLEN 0x0084
#define FW_8188E_START_ADDRESS 0x1000
#define FWDL_CHKSUM_RPT      (1u << 6)
#define RAM_DL_SEL           (1u << 7)

/* ---- descriptor sizes ---- */
#define TXDESC_SIZE          32     /* 8188E: 8 dwords */
#define RXDESC_SIZE          24     /* struct recv_stat: 6 dwords on 8188E */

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
int  rtl_monitor(rtl_dev *d, const char *pcap_path, int seconds);
void radiotap_write(uint8_t *buf, int *len, int channel, int flags);
int  pcap_open_file(const char *path, uint32_t linktype);
int  pcap_write(int fd, const void *data, uint32_t len);
