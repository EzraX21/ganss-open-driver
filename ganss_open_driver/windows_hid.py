# -*- coding: utf-8 -*-
"""Windows 原生 HID 后端。

不依赖 hidapi / pywin32 / libusb：设备通过 SetupAPI 枚举，报告通过
``hid.dll`` 的 ``HidD_SetFeature`` / ``HidD_GetFeature``，批量数据通过
``kernel32`` 的 ``WriteFile`` / ``ReadFile``（Overlapped I/O 实现超时）。

Windows 的 HID 缓冲区同样以 report ID 开头；本设备所有报告都没有编号，
因此发送时补一个 0，读取时把开头的 0 去掉。
"""

from __future__ import annotations

import ctypes
import re
from ctypes import wintypes

from .hid import DeviceInfo, FeatureChannel, HidError, HidTimeout, RawChannel

if not hasattr(ctypes, "WinDLL"):          # 在 Linux 上 import 时给出明确错误
    raise ImportError("windows_hid 只能在 Windows 上使用")

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
hid = ctypes.WinDLL("hid", use_last_error=True)
setupapi = ctypes.WinDLL("setupapi", use_last_error=True)

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000

DIGCF_PRESENT = 0x00000002
DIGCF_DEVICEINTERFACE = 0x00000010

ERROR_IO_PENDING = 997
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", wintypes.ULONG),
        ("VendorID", wintypes.USHORT),
        ("ProductID", wintypes.USHORT),
        ("VersionNumber", wintypes.USHORT),
    ]


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wintypes.USHORT),
        ("UsagePage", wintypes.USHORT),
        ("InputReportByteLength", wintypes.USHORT),
        ("OutputReportByteLength", wintypes.USHORT),
        ("FeatureReportByteLength", wintypes.USHORT),
        ("Reserved", wintypes.USHORT * 17),
        ("NumberLinkCollectionNodes", wintypes.USHORT),
        ("NumberInputButtonCaps", wintypes.USHORT),
        ("NumberInputValueCaps", wintypes.USHORT),
        ("NumberInputDataIndices", wintypes.USHORT),
        ("NumberOutputButtonCaps", wintypes.USHORT),
        ("NumberOutputValueCaps", wintypes.USHORT),
        ("NumberOutputDataIndices", wintypes.USHORT),
        ("NumberFeatureButtonCaps", wintypes.USHORT),
        ("NumberFeatureValueCaps", wintypes.USHORT),
        ("NumberFeatureDataIndices", wintypes.USHORT),
    ]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


# --------------------------------------------------------------------------
# 函数签名
# --------------------------------------------------------------------------

hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(GUID)]
hid.HidD_GetHidGuid.restype = None
hid.HidD_GetAttributes.argtypes = [wintypes.HANDLE,
                                   ctypes.POINTER(HIDD_ATTRIBUTES)]
hid.HidD_GetAttributes.restype = wintypes.BOOLEAN
hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE,
                                      ctypes.POINTER(ctypes.c_void_p)]
hid.HidD_GetPreparsedData.restype = wintypes.BOOLEAN
hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
hid.HidD_FreePreparsedData.restype = wintypes.BOOLEAN
hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
hid.HidP_GetCaps.restype = ctypes.c_long
hid.HidD_SetFeature.argtypes = [wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD]
hid.HidD_SetFeature.restype = wintypes.BOOLEAN
hid.HidD_GetFeature.argtypes = [wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD]
hid.HidD_GetFeature.restype = wintypes.BOOLEAN
hid.HidD_GetProductString.argtypes = [wintypes.HANDLE, ctypes.c_wchar_p,
                                      wintypes.DWORD]
hid.HidD_GetProductString.restype = wintypes.BOOLEAN

setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wintypes.LPCWSTR,
                                          wintypes.HWND, wintypes.DWORD]
setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(GUID), wintypes.DWORD,
    ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    wintypes.HANDLE, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA), ctypes.c_void_p,
    wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                 wintypes.DWORD, ctypes.c_void_p,
                                 wintypes.DWORD, wintypes.DWORD,
                                 wintypes.HANDLE]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_char_p, wintypes.DWORD,
                               ctypes.POINTER(wintypes.DWORD),
                               ctypes.POINTER(OVERLAPPED)]
kernel32.WriteFile.restype = wintypes.BOOL
kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                              ctypes.POINTER(wintypes.DWORD),
                              ctypes.POINTER(OVERLAPPED)]
kernel32.ReadFile.restype = wintypes.BOOL
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL,
                                  wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.GetOverlappedResult.argtypes = [wintypes.HANDLE,
                                         ctypes.POINTER(OVERLAPPED),
                                         ctypes.POINTER(wintypes.DWORD),
                                         wintypes.BOOL]
kernel32.GetOverlappedResult.restype = wintypes.BOOL
kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(OVERLAPPED)]
kernel32.CancelIoEx.restype = wintypes.BOOL


# --------------------------------------------------------------------------
# 枚举
# --------------------------------------------------------------------------

def _interface_detail_path(hdev, did) -> str | None:
    buf = ctypes.create_string_buffer(4096)
    cbsize = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
    ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = cbsize
    ok = setupapi.SetupDiGetDeviceInterfaceDetailW(
        hdev, ctypes.byref(did), buf, len(buf), None, None)
    if not ok:
        return None
    return ctypes.wstring_at(ctypes.addressof(buf) + 4)


def _open_handle(path: str, overlapped: bool = False):
    flags = FILE_FLAG_OVERLAPPED if overlapped else 0
    handle = kernel32.CreateFileW(
        path, GENERIC_READ | GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, flags, None)
    if not handle or handle == INVALID_HANDLE_VALUE:
        err = ctypes.get_last_error()
        raise HidError("无法打开 %s（Windows 错误 %d）" % (path, err))
    return handle


def _open_query_handle(path: str):
    """只查询属性时使用 0 访问权限，避免与系统独占的键盘/鼠标接口冲突。"""
    handle = kernel32.CreateFileW(
        path, 0, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING,
        0, None)
    if not handle or handle == INVALID_HANDLE_VALUE:
        err = ctypes.get_last_error()
        raise HidError("无法查询 %s（Windows 错误 %d）" % (path, err))
    return handle


def _close(handle) -> None:
    if handle and handle != INVALID_HANDLE_VALUE:
        kernel32.CloseHandle(handle)


def _interface_number(path: str) -> int:
    match = re.search(r"mi_([0-9a-fA-F]{2})", path)
    return int(match.group(1), 16) if match else -1


def _inspect(path: str) -> DeviceInfo | None:
    query_only = False
    try:
        handle = _open_handle(path)
    except HidError:
        # 键盘 / 鼠标等被系统独占的接口不允许读写打开，
        # 但用 0 访问权限仍然可以读取属性和 caps。
        handle = _open_query_handle(path)
        query_only = True
    try:
        attrs = HIDD_ATTRIBUTES()
        attrs.Size = ctypes.sizeof(attrs)
        if not hid.HidD_GetAttributes(handle, ctypes.byref(attrs)):
            return None

        preparsed = ctypes.c_void_p()
        if not hid.HidD_GetPreparsedData(handle, ctypes.byref(preparsed)):
            return None
        try:
            caps = HIDP_CAPS()
            if hid.HidP_GetCaps(preparsed, ctypes.byref(caps)) != 0:
                return None
        finally:
            hid.HidD_FreePreparsedData(preparsed)

        product = ctypes.create_unicode_buffer(256)
        hid.HidD_GetProductString(handle, product, ctypes.sizeof(product))

        return DeviceInfo(
            path=path,
            vid=attrs.VendorID,
            pid=attrs.ProductID,
            interface=_interface_number(path),
            usage_page=caps.UsagePage,
            usage=caps.Usage,
            product=product.value,
            report_in=max(0, caps.InputReportByteLength - 1),
            report_out=max(0, caps.OutputReportByteLength - 1),
            report_feat=max(0, caps.FeatureReportByteLength - 1),
            extra={
                "caps_in": caps.InputReportByteLength,
                "caps_out": caps.OutputReportByteLength,
                "caps_feat": caps.FeatureReportByteLength,
                "query_only": query_only,
            },
        )
    finally:
        _close(handle)


def enumerate_devices() -> list[DeviceInfo]:
    guid = GUID()
    hid.HidD_GetHidGuid(ctypes.byref(guid))
    hdev = setupapi.SetupDiGetClassDevsW(
        ctypes.byref(guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if not hdev or hdev == INVALID_HANDLE_VALUE:
        return []

    devices: list[DeviceInfo] = []
    try:
        index = 0
        while True:
            did = SP_DEVICE_INTERFACE_DATA()
            did.cbSize = ctypes.sizeof(did)
            if not setupapi.SetupDiEnumDeviceInterfaces(
                    hdev, None, ctypes.byref(guid), index, ctypes.byref(did)):
                break
            index += 1
            path = _interface_detail_path(hdev, did)
            if not path:
                continue
            try:
                info = _inspect(path)
            except HidError:
                continue
            if info is not None:
                devices.append(info)
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(hdev)
    return devices


# --------------------------------------------------------------------------
# Overlapped I/O 辅助
# --------------------------------------------------------------------------

def _wait_overlapped(handle, ov, timeout_ms: int) -> bool:
    result = kernel32.WaitForSingleObject(ov.hEvent, timeout_ms)
    if result == WAIT_OBJECT_0:
        return True
    # 超时：先请求取消，并等取消完成，避免调用方释放缓冲区时
    # 内核仍然持有它（Overlapped I/O 的生命周期要求）。
    kernel32.CancelIoEx(handle, ctypes.byref(ov))
    kernel32.WaitForSingleObject(ov.hEvent, 1000)
    got = wintypes.DWORD()
    kernel32.GetOverlappedResult(handle, ctypes.byref(ov),
                                 ctypes.byref(got), False)
    return False


# --------------------------------------------------------------------------
# 通道
# --------------------------------------------------------------------------

class WindowsFeatureChannel(FeatureChannel):
    def __init__(self, path: str):
        self.path = path
        self.handle = _open_handle(path)

    def close(self) -> None:
        _close(getattr(self, "handle", None))
        self.handle = None

    def send_payload(self, payload: bytes) -> None:
        buf = b"\x00" + bytes(payload)
        if not hid.HidD_SetFeature(self.handle, buf, len(buf)):
            raise HidError("SetFeature 失败（Windows 错误 %d）"
                           % ctypes.get_last_error())

    def get_payload(self, timeout: float = 1.0) -> bytes:
        buf = ctypes.create_string_buffer(65)
        buf[0] = b"\x00"
        if not hid.HidD_GetFeature(self.handle, buf, 65):
            raise HidError("GetFeature 失败（Windows 错误 %d）"
                           % ctypes.get_last_error())
        return buf.raw[1:65]


class WindowsRawChannel(RawChannel):
    def __init__(self, path: str, input_len: int = 0):
        self.path = path
        self.input_len = max(0, input_len)      # 含 report ID
        self.handle = _open_handle(path, overlapped=True)

    def close(self) -> None:
        _close(getattr(self, "handle", None))
        self.handle = None

    def write(self, payload: bytes) -> None:
        data = b"\x00" + bytes(payload)
        ov = OVERLAPPED()
        ov.hEvent = kernel32.CreateEventW(None, True, False, None)
        if not ov.hEvent:
            raise HidError("CreateEventW 失败")
        written = wintypes.DWORD()
        try:
            ok = kernel32.WriteFile(self.handle, data, len(data),
                                    ctypes.byref(written), ctypes.byref(ov))
            if not ok:
                if ctypes.get_last_error() != ERROR_IO_PENDING:
                    raise HidError("HID 写入失败（Windows 错误 %d）"
                                   % ctypes.get_last_error())
                if not _wait_overlapped(self.handle, ov, 5000):
                    raise HidTimeout("HID 写入超时")
                if not kernel32.GetOverlappedResult(
                        self.handle, ctypes.byref(ov), ctypes.byref(written),
                        False):
                    raise HidError("HID 写入失败（Windows 错误 %d）"
                                   % ctypes.get_last_error())
            if written.value != len(data):
                raise HidError("HID 写入不完整：%d/%d"
                               % (written.value, len(data)))
        finally:
            kernel32.CloseHandle(ov.hEvent)

    def read(self, length: int, timeout_ms: int) -> bytes:
        read_len = max(length, self.input_len, 1)
        buf = ctypes.create_string_buffer(read_len)
        ov = OVERLAPPED()
        ov.hEvent = kernel32.CreateEventW(None, True, False, None)
        if not ov.hEvent:
            raise HidError("CreateEventW 失败")
        got = wintypes.DWORD()
        try:
            ok = kernel32.ReadFile(self.handle, buf, read_len,
                                   ctypes.byref(got), ctypes.byref(ov))
            if not ok:
                if ctypes.get_last_error() != ERROR_IO_PENDING:
                    return b""
                if not _wait_overlapped(self.handle, ov, timeout_ms):
                    return b""
                if not kernel32.GetOverlappedResult(
                        self.handle, ctypes.byref(ov), ctypes.byref(got),
                        False):
                    return b""
            data = buf.raw[:got.value]
        finally:
            kernel32.CloseHandle(ov.hEvent)

        # 去掉 Windows 补上的 report ID 0
        if data and data[0] == 0 and len(data) == self.input_len:
            data = data[1:]
        return data


def open_feature(path: str) -> FeatureChannel:
    return WindowsFeatureChannel(path)


def open_raw(path: str, input_len: int = 0) -> RawChannel:
    return WindowsRawChannel(path, input_len=input_len)
