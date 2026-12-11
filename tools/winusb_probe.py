#!/usr/bin/env python3
"""
直接用 WinUSB 读 RTL8188EUS 寄存器，验证 wifiin 的 USB 通路（不依赖 libusb）。

用法:
    python winusb_probe.py            # 读 SYS_CFG / MCUFWDL / 一个 EFUSE 控制寄存器
    python winusb_probe.py 0x00F0     # 读指定寄存器
"""
import ctypes
import ctypes.wintypes as wt
import struct
import sys

GENERIC_RW = 0x80000000 | 0x40000000
FILE_SHARE_RW = 0x00000001 | 0x00000002
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80
FILE_FLAG_OVERLAPPED = 0x40000000

# 我们 INF 里 DeviceInterfaceGUIDs 写入的值
IFACE_GUID = "{4d36e972-e325-11ce-bfc1-08002be10318}"
DEVICE_ID = r"USB\VID_0BDA&PID_8179\00E04C8188FF"
DEVICE_PATH = "\\\\?\\" + DEVICE_ID.replace("\\", "#") + "#" + IFACE_GUID

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
winusb = ctypes.WinDLL("winusb", use_last_error=True)

# --- 必须显式声明签名，否则 64 位句柄会被截断成 int ---
kernel32.CreateFileW.restype = wt.HANDLE
kernel32.CreateFileW.argtypes = [
    wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p,
    wt.DWORD, wt.DWORD, wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]

winusb.WinUsb_Initialize.restype = wt.BOOL
winusb.WinUsb_Initialize.argtypes = [wt.HANDLE, ctypes.POINTER(wt.HANDLE)]
winusb.WinUsb_Free.restype = wt.BOOL
winusb.WinUsb_Free.argtypes = [wt.HANDLE]


class WINUSB_SETUP_PACKET(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("RequestType", ctypes.c_ubyte),
        ("Request", ctypes.c_ubyte),
        ("Value", ctypes.c_ushort),
        ("Index", ctypes.c_ushort),
        ("Length", ctypes.c_ushort),
    ]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wt.DWORD),
        ("OffsetHigh", wt.DWORD),
        ("hEvent", wt.HANDLE),
    ]

winusb.WinUsb_ControlTransfer.restype = wt.BOOL
winusb.WinUsb_ControlTransfer.argtypes = [
    wt.HANDLE, WINUSB_SETUP_PACKET, ctypes.c_void_p,
    ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]

winusb.WinUsb_WritePipe.restype = wt.BOOL
winusb.WinUsb_WritePipe.argtypes = [
    wt.HANDLE, ctypes.c_ubyte, ctypes.c_void_p,
    ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]

winusb.WinUsb_ReadPipe.restype = wt.BOOL
winusb.WinUsb_ReadPipe.argtypes = [
    wt.HANDLE, ctypes.c_ubyte, ctypes.c_void_p,
    ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]

kernel32.CreateEventW.restype = wt.HANDLE
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.GetOverlappedResult.restype = wt.BOOL
kernel32.GetOverlappedResult.argtypes = [
    wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong), wt.BOOL]
kernel32.CancelIoEx.restype = wt.BOOL
kernel32.CancelIoEx.argtypes = [wt.HANDLE, ctypes.c_void_p]


def open_device(path):
    h = kernel32.CreateFileW(
        wt.LPCWSTR(path), GENERIC_RW, FILE_SHARE_RW, None,
        OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OVERLAPPED, None)
    if h == wt.HANDLE(-1).value or h is None or h == 0:
        return None, ctypes.get_last_error()
    wu = wt.HANDLE()
    ok = winusb.WinUsb_Initialize(h, ctypes.byref(wu))
    if not ok:
        err = ctypes.get_last_error()
        kernel32.CloseHandle(h)
        return None, err
    return (h, wu), 0


def control(dev, req_type, value, length, data=None, timeout_ms=3000):
    """overlapped + 超时，避免同步调用无界等待（这是之前“卡住”的真正原因）"""
    h, wu = dev
    pkt = WINUSB_SETUP_PACKET(req_type, 0x05, value & 0xFFFF, 0, length)
    if data is None:
        buf = (ctypes.c_ubyte * max(length, 1))()
    else:
        buf = (ctypes.c_ubyte * length).from_buffer_copy(data)

    ev = kernel32.CreateEventW(None, True, False, None)
    if not ev:
        return None, ctypes.get_last_error()
    ov = OVERLAPPED()
    ov.hEvent = ev
    transferred = ctypes.c_ulong(0)

    ok = winusb.WinUsb_ControlTransfer(
        wu, pkt, ctypes.byref(buf), length, ctypes.byref(transferred),
        ctypes.byref(ov))
    if not ok:
        err = ctypes.get_last_error()
        if err != 997:                      # ERROR_IO_PENDING
            kernel32.CloseHandle(ev)
            return None, err
        rc = kernel32.WaitForSingleObject(ev, timeout_ms)
        if rc != 0:                          # WAIT_OBJECT_0
            kernel32.CancelIoEx(h, ctypes.byref(ov))
            kernel32.WaitForSingleObject(ev, 200)
            kernel32.CloseHandle(ev)
            return None, 1460                # WAIT_TIMEOUT
        if not kernel32.GetOverlappedResult(h, ctypes.byref(ov),
                                            ctypes.byref(transferred), False):
            err = ctypes.get_last_error()
            kernel32.CloseHandle(ev)
            return None, err

    kernel32.CloseHandle(ev)
    return bytes(buf), 0


def read32(dev, reg):
    raw, err = control(dev, 0xC0, reg, 4)
    if raw is None:
        return None, err
    return struct.unpack("<I", raw)[0], 0


def reset_pipe(dev, ep):
    """CLEAR_FEATURE(ENDPOINT_HALT) 等价：WinUsb_ResetPipe + AbortPipe"""
    h, wu = dev
    winusb.WinUsb_AbortPipe(wu, ep)
    ok = winusb.WinUsb_ResetPipe(wu, ep)
    return 0 if ok else ctypes.get_last_error()


def bulk_out(dev, data, ep=0x02, timeout_ms=2000):
    """bulk 写：句柄是 OVERLAPPED 打开的，必须传 OVERLAPPED，否则会无界阻塞"""
    h, wu = dev
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    ev = kernel32.CreateEventW(None, True, False, None)
    if not ev:
        return None, ctypes.get_last_error()
    ov = OVERLAPPED()
    ov.hEvent = ev
    sent = ctypes.c_ulong(0)

    ok = winusb.WinUsb_WritePipe(wu, ep, ctypes.byref(buf), len(data),
                                 ctypes.byref(sent), ctypes.byref(ov))
    if not ok:
        err = ctypes.get_last_error()
        if err != 997:
            kernel32.CloseHandle(ev)
            return None, err
        if kernel32.WaitForSingleObject(ev, timeout_ms) != 0:
            kernel32.CancelIoEx(h, ctypes.byref(ov))
            kernel32.WaitForSingleObject(ev, 200)
            kernel32.CloseHandle(ev)
            return None, 1460
        if not kernel32.GetOverlappedResult(h, ctypes.byref(ov),
                                            ctypes.byref(sent), False):
            err = ctypes.get_last_error()
            kernel32.CloseHandle(ev)
            return None, err

    kernel32.CloseHandle(ev)
    return sent.value, 0


def bulk_in(dev, length, ep=0x83, timeout_ms=800):
    """读 C2H / TX 报告通道；超时返回 (None, 1460)"""
    h, wu = dev
    buf = (ctypes.c_ubyte * max(length, 1))()
    ev = kernel32.CreateEventW(None, True, False, None)
    if not ev:
        return None, ctypes.get_last_error()
    ov = OVERLAPPED()
    ov.hEvent = ev
    got = ctypes.c_ulong(0)

    ok = winusb.WinUsb_ReadPipe(wu, ep, ctypes.byref(buf), length,
                                ctypes.byref(got), ctypes.byref(ov))
    if not ok:
        err = ctypes.get_last_error()
        if err != 997:
            kernel32.CloseHandle(ev)
            return None, err
        if kernel32.WaitForSingleObject(ev, timeout_ms) != 0:
            kernel32.CancelIoEx(h, ctypes.byref(ov))
            kernel32.WaitForSingleObject(ev, 200)
            kernel32.CloseHandle(ev)
            return None, 1460
        if not kernel32.GetOverlappedResult(h, ctypes.byref(ov),
                                            ctypes.byref(got), False):
            err = ctypes.get_last_error()
            kernel32.CloseHandle(ev)
            return None, err

    kernel32.CloseHandle(ev)
    return bytes(buf[:got.value]), 0


def main():
    path = sys.argv[2] if len(sys.argv) > 2 and sys.argv[1] == "--path" else DEVICE_PATH
    dev, err = open_device(path)
    if dev is None:
        print(f"[x] 打不开设备 (err={err}): {path}")
        print("    确认: Get-PnpDevice | ? InstanceId -like '*VID_0BDA&PID_8179*' 的 Status=OK")
        print("    并且 Class=USBDevice / DriverProviderName 指向 wifiin-winusb.inf")
        return 2

    print(f"[+] 已打开: {path}")

    targets = [(0x00F0, "REG_SYS_CFG"), (0x0080, "REG_MCUFWDL"), (0x0030, "REG_EFUSE_CTRL")]
    if len(sys.argv) > 1 and sys.argv[1] not in ("--path",):
        targets = [(int(sys.argv[1], 0), "custom")]

    for reg, name in targets:
        val, err = read32(dev, reg)
        if val is None:
            print(f"    {name}(0x{reg:04X}) 读取失败 err={err}")
        else:
            print(f"    {name}(0x{reg:04X}) = 0x{val:08X}")

    h, wu = dev
    winusb.WinUsb_Free(wu)
    kernel32.CloseHandle(h)
    return 0


if __name__ == "__main__":
    sys.exit(main())
