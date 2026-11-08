# -*- coding: utf-8 -*-
"""Linux 原生 HID 后端。

不依赖 libhidapi：设备通过 sysfs 枚举，数据通过 ``/dev/hidraw*`` 读写，
Feature Report 用 ``HIDIOCSFEATURE`` / ``HIDIOCGFEATURE`` ioctl。

注意 hidraw 的语义：缓冲区第一个字节始终是 report ID；本设备所有报告都
没有编号，因此这个字节固定为 0。
"""

from __future__ import annotations

import fcntl
import glob
import os
import re
import select

from .hid import DeviceInfo, FeatureChannel, HidError, RawChannel

HIDIOCSFEATURE = 0x06
HIDIOCGFEATURE = 0x07
_IOC_READ_WRITE = 0x03


def _ioc(direction: int, type_char: str, nr: int, size: int) -> int:
    return ((direction << 30) | (size << 16) |
            (ord(type_char) << 8) | nr)


def _hid_sfeature(length: int) -> int:
    return _ioc(_IOC_READ_WRITE, "H", HIDIOCSFEATURE, length)


def _hid_gfeature(length: int) -> int:
    return _ioc(_IOC_READ_WRITE, "H", HIDIOCGFEATURE, length)


# --------------------------------------------------------------------------
# sysfs
# --------------------------------------------------------------------------

def _read_text(path: str, default: str = "") -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    except OSError:
        return default


def _read_int(path: str, default: int = -1) -> int:
    text = _read_text(path)
    try:
        return int(text, 10)
    except ValueError:
        return default


def _natural_key(text: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text)]


def _parse_report_descriptor(data: bytes) -> tuple[int, int, int, int, int]:
    """返回 (usage_page, usage, max_in, max_out, max_feat)。

    长度不含 report ID。只做足够的解析：跟踪 Report Size / Report Count /
    Report ID，遇到 Main Input/Output/Feature 时累加。
    """
    i = 0
    report_size = 0
    report_count = 1
    usage_page = 0
    usage = 0
    seen_page = seen_usage = False
    max_in = max_out = max_feat = 0

    while i < len(data):
        item = data[i]
        i += 1
        if item == 0xFE:                 # long item
            if i + 1 >= len(data):
                break
            data_size = data[i]
            i += 2 + data_size
            continue

        bsize = (0, 1, 2, 4)[item & 0x03]
        btag = (item >> 4) & 0x0F
        btype = (item >> 2) & 0x03
        value = 0
        if bsize:
            value = int.from_bytes(data[i:i + bsize], "little")
            i += bsize

        if btype == 1:                   # Global
            if btag == 0 and not seen_page:      # Usage Page
                usage_page = value
                seen_page = True
            elif btag == 7:                      # Report Size
                report_size = value
            elif btag == 8:                      # Report ID
                pass
            elif btag == 9:                      # Report Count
                report_count = value
        elif btype == 2:                 # Local
            if btag == 0 and not seen_usage:     # Usage
                usage = value
                seen_usage = True
        elif btype == 0:                 # Main
            nbytes = (report_count * report_size + 7) // 8
            if btag == 8:                # Input
                max_in = max(max_in, nbytes)
            elif btag == 9:              # Output
                max_out = max(max_out, nbytes)
            elif btag == 11:             # Feature
                max_feat = max(max_feat, nbytes)

    return usage_page, usage, max_in, max_out, max_feat


def enumerate_devices() -> list[DeviceInfo]:
    devices: list[DeviceInfo] = []
    for syspath in sorted(glob.glob("/sys/class/hidraw/hidraw*"),
                          key=_natural_key):
        node = os.path.basename(syspath)
        devpath = "/dev/" + node
        uevent = _read_text(os.path.join(syspath, "device", "uevent"))
        info: dict[str, str] = {}
        for line in uevent.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                info[key] = value

        vid = pid = 0
        parts = info.get("HID_ID", "").split(":")
        if len(parts) == 3:
            try:
                vid = int(parts[1], 16)
                pid = int(parts[2], 16)
            except ValueError:
                pass

        interface = _read_int(os.path.join(syspath, "device", "..",
                                           "bInterfaceNumber"), -1)

        usage_page = usage = 0
        rin = rout = rfeat = 0
        try:
            with open(os.path.join(syspath, "device", "report_descriptor"),
                      "rb") as fh:
                descriptor = fh.read()
            usage_page, usage, rin, rout, rfeat = _parse_report_descriptor(
                descriptor)
        except OSError:
            pass

        devices.append(DeviceInfo(
            path=devpath,
            vid=vid,
            pid=pid,
            interface=interface,
            usage_page=usage_page,
            usage=usage,
            product=info.get("HID_NAME", ""),
            report_in=rin,
            report_out=rout,
            report_feat=rfeat,
            extra={"sysfs": syspath},
        ))
    return devices


# --------------------------------------------------------------------------
# 通道
# --------------------------------------------------------------------------

class LinuxFeatureChannel(FeatureChannel):
    def __init__(self, path: str):
        try:
            self.fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        except OSError as exc:
            raise HidError("无法打开 %s：%s（检查 udev 权限）"
                           % (path, exc)) from exc
        self.path = path

    def close(self) -> None:
        if getattr(self, "fd", None) is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def send_payload(self, payload: bytes) -> None:
        buf = b"\x00" + bytes(payload)
        try:
            fcntl.ioctl(self.fd, _hid_sfeature(len(buf)), buf)
        except OSError as exc:
            raise HidError("SetFeature 失败：%s" % exc) from exc

    def get_payload(self, timeout: float = 1.0) -> bytes:
        buf = bytearray(65)
        try:
            fcntl.ioctl(self.fd, _hid_gfeature(len(buf)), buf, True)
        except OSError as exc:
            raise HidError("GetFeature 失败：%s" % exc) from exc
        return bytes(buf[1:])


class LinuxRawChannel(RawChannel):
    def __init__(self, path: str):
        try:
            self.fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        except OSError as exc:
            raise HidError("无法打开 %s：%s（检查 udev 权限）"
                           % (path, exc)) from exc
        self.path = path

    def close(self) -> None:
        if getattr(self, "fd", None) is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def write(self, payload: bytes) -> None:
        data = b"\x00" + bytes(payload)
        while data:
            try:
                n = os.write(self.fd, data)
            except OSError as exc:
                raise HidError("HID 写入失败：%s" % exc) from exc
            if n <= 0:
                raise HidError("HID 写入返回 0 字节")
            data = data[n:]

    def read(self, length: int, timeout_ms: int) -> bytes:
        try:
            ready, _, _ = select.select([self.fd], [], [],
                                        max(0, timeout_ms) / 1000.0)
        except OSError as exc:
            raise HidError("HID 等待失败：%s" % exc) from exc
        if not ready:
            return b""
        try:
            return os.read(self.fd, length)
        except OSError as exc:
            raise HidError("HID 读取失败：%s" % exc) from exc


def open_feature(path: str) -> FeatureChannel:
    return LinuxFeatureChannel(path)


def open_raw(path: str, input_len: int = 0) -> RawChannel:
    """``input_len`` 只有 Windows 后端需要（用于剥离 report ID），这里忽略。"""
    return LinuxRawChannel(path)
