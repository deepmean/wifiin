#include "rtl8188.h"
#include <libusb.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct rtl_dev {
    libusb_context       *ctx;
    libusb_device_handle *h;
};

static int venqt(rtl_dev *d, uint8_t reqtype, uint16_t value, uint16_t index,
                 uint8_t *data, uint16_t len)
{
    int r = libusb_control_transfer(d->h, reqtype, VENQT_REQ, value, index,
                                    data, len, 1000);
    if (r < 0) {
        fprintf(stderr, "[usb] control transfer failed: %s\n", libusb_error_name(r));
        return -1;
    }
    return 0;
}

rtl_dev *rtl_open(void)
{
    rtl_dev *d = calloc(1, sizeof(*d));
    if (!d) return NULL;
    if (libusb_init(&d->ctx) != 0) { free(d); return NULL; }

    d->h = libusb_open_device_with_vid_pid(d->ctx, RTL_VID, RTL_PID_8188EUS);
    if (!d->h) {
        fprintf(stderr,
            "[usb] 0bda:8179 not found or not bound to WinUSB.\n"
            "      先按 driver/install.ps1 绑定 WinUSB 再运行。\n");
        libusb_exit(d->ctx); free(d); return NULL;
    }

    libusb_set_auto_detach_kernel_driver(d->h, 1);
    int r = libusb_claim_interface(d->h, 0);
    if (r < 0) {
        fprintf(stderr, "[usb] claim interface 0 failed: %s\n", libusb_error_name(r));
        libusb_close(d->h); libusb_exit(d->ctx); free(d); return NULL;
    }
    return d;
}

void rtl_close(rtl_dev *d)
{
    if (!d) return;
    libusb_release_interface(d->h, 0);
    libusb_close(d->h);
    libusb_exit(d->ctx);
    free(d);
}

int rtl_read8(rtl_dev *d, uint32_t reg, uint8_t *v)
{
    uint8_t b = 0;
    if (venqt(d, VENQT_READ, (uint16_t)reg, 0, &b, 1)) return -1;
    *v = b; return 0;
}

int rtl_write8(rtl_dev *d, uint32_t reg, uint8_t v)
{
    return venqt(d, VENQT_WRITE, (uint16_t)reg, 0, &v, 1);
}

int rtl_read16(rtl_dev *d, uint32_t reg, uint16_t *v)
{
    uint16_t s = 0;
    if (venqt(d, VENQT_READ, (uint16_t)reg, 0, (uint8_t *)&s, 2)) return -1;
    *v = s; return 0;
}

int rtl_write16(rtl_dev *d, uint32_t reg, uint16_t v)
{
    return venqt(d, VENQT_WRITE, (uint16_t)reg, 0, (uint8_t *)&v, 2);
}

int rtl_read32(rtl_dev *d, uint32_t reg, uint32_t *v)
{
    uint32_t w = 0;
    if (venqt(d, VENQT_READ, (uint16_t)reg, 0, (uint8_t *)&w, 4)) return -1;
    *v = w; return 0;
}

int rtl_write32(rtl_dev *d, uint32_t reg, uint32_t v)
{
    return venqt(d, VENQT_WRITE, (uint16_t)reg, 0, (uint8_t *)&v, 4);
}

/* Realtek uses a single bulk vendor write for contiguous FW blocks. */
int rtl_writeN(rtl_dev *d, uint32_t reg, const void *buf, uint16_t len)
{
    return venqt(d, VENQT_WRITE, (uint16_t)reg, 0, (uint8_t *)buf, len);
}

int rtl_bulk_out(rtl_dev *d, const void *buf, int len, int timeout_ms)
{
    int sent = 0;
    int r = libusb_bulk_transfer(d->h, EP_BULK_OUT, (uint8_t *)buf, len,
                                 &sent, timeout_ms);
    if (r < 0) {
        fprintf(stderr, "[usb] bulk OUT failed: %s (%d)\n", libusb_error_name(r), r);
        return -1;
    }
    return sent;
}

int rtl_bulk_in(rtl_dev *d, void *buf, int len, int timeout_ms)
{
    int got = 0;
    int r = libusb_bulk_transfer(d->h, EP_BULK_IN, (uint8_t *)buf, len,
                                 &got, timeout_ms);
    if (r == LIBUSB_ERROR_TIMEOUT) return 0;
    if (r < 0) {
        fprintf(stderr, "[usb] bulk IN failed: %s (%d)\n", libusb_error_name(r), r);
        return -1;
    }
    return got;
}

