#!/usr/bin/env python3
"""Enumerate the WinUSB pipe set of the RTL8188EUS unit.

The vendor _InitQueueReservedPage()/_InitQueuePriority() branch on
OutEpQueueSel/OutEpNumber, which come from the number of bulk OUT pipes in the
USB interface descriptor. This prints the truth for the attached unit.

usage: pipe_enum.py
ASCII only.
"""
import ctypes
import ctypes.wintypes as wt
import sys

from winusb_probe import (open_device, DEVICE_PATH, kernel32, winusb)


class USB_INTERFACE_DESCRIPTOR(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("bLength", ctypes.c_ubyte),
        ("bDescriptorType", ctypes.c_ubyte),
        ("bInterfaceNumber", ctypes.c_ubyte),
        ("bAlternateSetting", ctypes.c_ubyte),
        ("bNumEndpoints", ctypes.c_ubyte),
        ("bInterfaceClass", ctypes.c_ubyte),
        ("bInterfaceSubClass", ctypes.c_ubyte),
        ("bInterfaceProtocol", ctypes.c_ubyte),
        ("iInterface", ctypes.c_ubyte),
    ]


class WINUSB_PIPE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PipeType", ctypes.c_int),
        ("PipeId", ctypes.c_ubyte),
        ("MaximumPacketSize", ctypes.c_ushort),
        ("Interval", ctypes.c_ubyte),
    ]


winusb.WinUsb_QueryInterfaceSettings.restype = wt.BOOL
winusb.WinUsb_QueryInterfaceSettings.argtypes = [
    wt.HANDLE, ctypes.c_ubyte, ctypes.POINTER(USB_INTERFACE_DESCRIPTOR)]
winusb.WinUsb_QueryPipe.restype = wt.BOOL
winusb.WinUsb_QueryPipe.argtypes = [
    wt.HANDLE, ctypes.c_ubyte, ctypes.c_ubyte,
    ctypes.POINTER(WINUSB_PIPE_INFORMATION)]

PIPE_TYPE = {0: "control", 1: "isochronous", 2: "bulk", 3: "interrupt"}


def main():
    dev, err = open_device(DEVICE_PATH)
    if dev is None:
        print("[x] open failed err=%s" % err)
        return 2
    h, wu = dev
    n_out = 0
    n_in = 0
    bulk_out = []
    for alt in range(0, 8):
        ifd = USB_INTERFACE_DESCRIPTOR()
        if not winusb.WinUsb_QueryInterfaceSettings(wu, alt, ctypes.byref(ifd)):
            break
        print("iface %d alt %d: %d endpoint(s) class=0x%02X sub=0x%02X proto=0x%02X"
              % (ifd.bInterfaceNumber, ifd.bAlternateSetting, ifd.bNumEndpoints,
                 ifd.bInterfaceClass, ifd.bInterfaceSubClass,
                 ifd.bInterfaceProtocol))
        if alt == 0:
            for i in range(ifd.bNumEndpoints):
                pi = WINUSB_PIPE_INFORMATION()
                if not winusb.WinUsb_QueryPipe(wu, 0, i, ctypes.byref(pi)):
                    print("  [x] QueryPipe(%d) failed err=%d"
                          % (i, ctypes.get_last_error()))
                    continue
                ep = pi.PipeId
                dirn = "IN" if ep & 0x80 else "OUT"
                print("  pipe %d: %-11s 0x%02X %s maxpacket=%d interval=%d"
                      % (i, PIPE_TYPE.get(pi.PipeType, "?"), ep, dirn,
                         pi.MaximumPacketSize, pi.Interval))
                if pi.PipeType == 2:
                    if ep & 0x80:
                        n_in += 1
                    else:
                        n_out += 1
                        bulk_out.append(ep)
    print("")
    print("bulk IN pipes = %d, bulk OUT pipes = %d -> OutEpNumber=%d"
          % (n_in, n_out, n_out))
    if n_out == 3:
        sel = "TX_SELE_HQ|TX_SELE_LQ|TX_SELE_NQ (0x07)"
    elif n_out == 2:
        sel = "TX_SELE_HQ|TX_SELE_NQ (0x05)"
    elif n_out == 1:
        sel = "TX_SELE_HQ (0x01)"
    else:
        sel = "unknown"
    print("OutEpQueueSel = %s" % sel)
    print("bulk OUT endpoints: %s" % ", ".join("0x%02X" % e for e in bulk_out))
    winusb.WinUsb_Free(wu)
    kernel32.CloseHandle(h)
    return 0


if __name__ == "__main__":
    sys.exit(main())