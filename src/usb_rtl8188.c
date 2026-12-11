#include "rtl8188.h"

#include <windows.h>
#include <winusb.h>
#include <setupapi.h>
#include <initguid.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

/* Interface GUID registered by DeviceInterfaceGUIDs in the INF (Net class GUID) */
DEFINE_GUID(GUID_DEVINTERFACE_WIFIIN,
            0x4d36e972, 0xe325, 0x11ce,
            0xbf, 0xc1, 0x08, 0x00, 0x2b, 0xe1, 0x03, 0x18);

struct rtl_dev {
    HANDLE  file;
    WINUSB_INTERFACE_HANDLE wu;
    int     last_error;
};

int rtl_dry_run = 0;

static void set_err(rtl_dev *d, const char *what, DWORD e)
{
    d->last_error = (int)e;
    fprintf(stderr, "[usb] %s failed, GetLastError=%lu\n", what, (unsigned long)e);
}

static char *find_device_path(void)
{
    HDEVINFO info = SetupDiGetClassDevsA(&GUID_DEVINTERFACE_WIFIIN, NULL, NULL,
                                         DIGCF_PRESENT | DIGCF_DEVICEINTERFACE);
    if (info == INVALID_HANDLE_VALUE) return NULL;

    SP_DEVICE_INTERFACE_DATA did;
    did.cbSize = sizeof(did);
    char *found = NULL;

    for (DWORD i = 0; SetupDiEnumDeviceInterfaces(info, NULL, &GUID_DEVINTERFACE_WIFIIN, i, &did); i++) {
        DWORD needed = 0;
        SetupDiGetDeviceInterfaceDetailA(info, &did, NULL, 0, &needed, NULL);
        if (!needed) continue;

        PSP_DEVICE_INTERFACE_DETAIL_DATA_A detail = (PSP_DEVICE_INTERFACE_DETAIL_DATA_A)malloc(needed);
        if (!detail) break;
        detail->cbSize = sizeof(SP_DEVICE_INTERFACE_DETAIL_DATA_A);
        if (SetupDiGetDeviceInterfaceDetailA(info, &did, detail, needed, NULL, NULL)) {
            size_t n = strlen(detail->DevicePath) + 1;
            found = (char *)malloc(n);
            if (found) memcpy(found, detail->DevicePath, n);
        }
        free(detail);
        if (found) break;
    }
    SetupDiDestroyDeviceInfoList(info);
    return found;
}

rtl_dev *rtl_open(void)
{
    if (rtl_dry_run) {
        printf("[dry-run] no hardware access, register writes are traced\n");
        return (rtl_dev *)calloc(1, sizeof(rtl_dev));
    }
    char *path = find_device_path();
    if (!path) {
        fprintf(stderr,
            "[usb] WinUSB interface for 0bda:8179 not found.\n"
            "      Run driver/install.ps1 first and make sure Status=OK.\n");
        return NULL;
    }

    rtl_dev *d = (rtl_dev *)calloc(1, sizeof(*d));
    if (!d) { free(path); return NULL; }

    d->file = CreateFileA(path, GENERIC_READ | GENERIC_WRITE,
                          FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                          OPEN_EXISTING,
                          FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OVERLAPPED, NULL);
    if (d->file == INVALID_HANDLE_VALUE) {
        set_err(d, "CreateFile", GetLastError());
        free(path); free(d); return NULL;
    }
    printf("[usb] device: %s\n", path);
    free(path);

    if (!WinUsb_Initialize(d->file, &d->wu)) {
        set_err(d, "WinUsb_Initialize", GetLastError());
        CloseHandle(d->file); free(d); return NULL;
    }
    return d;
}

void rtl_close(rtl_dev *d)
{
    if (!d) return;
    if (rtl_dry_run) { free(d); return; }
    WinUsb_Free(d->wu);
    CloseHandle(d->file);
    free(d);
}

static int venqt(rtl_dev *d, uint8_t reqtype, uint16_t value, uint16_t index,
                 uint8_t *data, uint16_t len)
{
    if (rtl_dry_run) {
        if (reqtype == VENQT_READ) {
            if (data) {
                memset(data, 0, len);
                /* let the firmware-download poll succeed so the sequence can run */
                if (value == REG_MCUFWDL && len >= 4) {
                    data[0] = 0x04;   /* FWDL_ChkSum_rpt = BIT(2) */
                    data[2] = 0x03;
                }
            }
            return 0;
        }
        printf("W %04X %u", value, len);
        for (uint16_t i = 0; i < len && i < 8; i++) printf(" %02X", data[i]);
        printf("\n");
        return 0;
    }
    WINUSB_SETUP_PACKET pkt;
    pkt.RequestType = reqtype;
    pkt.Request     = VENQT_REQ;
    pkt.Value       = value;
    pkt.Index       = index;
    pkt.Length      = len;

    ULONG transferred = 0;
    if (!WinUsb_ControlTransfer(d->wu, pkt, data, len, &transferred, NULL)) {
        set_err(d, "WinUsb_ControlTransfer", GetLastError());
        return -1;
    }
    return 0;
}

int rtl_read8(rtl_dev *d, uint32_t reg, uint8_t *v)
{
    return venqt(d, VENQT_READ, (uint16_t)reg, 0, v, 1);
}

int rtl_write8(rtl_dev *d, uint32_t reg, uint8_t v)
{
    return venqt(d, VENQT_WRITE, (uint16_t)reg, 0, &v, 1);
}

int rtl_read16(rtl_dev *d, uint32_t reg, uint16_t *v)
{
    return venqt(d, VENQT_READ, (uint16_t)reg, 0, (uint8_t *)v, 2);
}

int rtl_write16(rtl_dev *d, uint32_t reg, uint16_t v)
{
    return venqt(d, VENQT_WRITE, (uint16_t)reg, 0, (uint8_t *)&v, 2);
}

int rtl_read32(rtl_dev *d, uint32_t reg, uint32_t *v)
{
    return venqt(d, VENQT_READ, (uint16_t)reg, 0, (uint8_t *)v, 4);
}

int rtl_write32(rtl_dev *d, uint32_t reg, uint32_t v)
{
    return venqt(d, VENQT_WRITE, (uint16_t)reg, 0, (uint8_t *)&v, 4);
}

int rtl_writeN(rtl_dev *d, uint32_t reg, const void *buf, uint16_t len)
{
    return venqt(d, VENQT_WRITE, (uint16_t)reg, 0, (uint8_t *)buf, len);
}

int rtl_bulk_out(rtl_dev *d, const void *buf, int len, int timeout_ms)
{
    if (rtl_dry_run) { (void)d; (void)buf; (void)timeout_ms; return len; }
    ULONG sent = 0;
    (void)timeout_ms;
    if (!WinUsb_WritePipe(d->wu, EP_BULK_OUT, (PUCHAR)buf, (ULONG)len, &sent, NULL)) {
        set_err(d, "WinUsb_WritePipe", GetLastError());
        return -1;
    }
    return (int)sent;
}

int rtl_bulk_in(rtl_dev *d, void *buf, int len, int timeout_ms)
{
    if (rtl_dry_run) { (void)d; (void)buf; (void)len; (void)timeout_ms; return 0; }
    OVERLAPPED ov = {0};
    ov.hEvent = CreateEventA(NULL, TRUE, FALSE, NULL);
    if (!ov.hEvent) return -1;

    ULONG got = 0;
    if (!WinUsb_ReadPipe(d->wu, EP_BULK_IN, (PUCHAR)buf, (ULONG)len, &got, &ov)) {
        DWORD e = GetLastError();
        if (e != ERROR_IO_PENDING) {
            set_err(d, "WinUsb_ReadPipe", e);
            CloseHandle(ov.hEvent);
            return -1;
        }
        if (WaitForSingleObject(ov.hEvent, (DWORD)timeout_ms) != WAIT_OBJECT_0) {
            CancelIoEx(d->file, &ov);
            WaitForSingleObject(ov.hEvent, 100);
            CloseHandle(ov.hEvent);
            return 0;                      /* timeout = no data */
        }
        if (!GetOverlappedResult(d->file, &ov, &got, FALSE)) {
            set_err(d, "GetOverlappedResult", GetLastError());
            CloseHandle(ov.hEvent);
            return -1;
        }
    }
    CloseHandle(ov.hEvent);
    return (int)got;
}
