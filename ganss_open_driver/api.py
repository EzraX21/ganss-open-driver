# -*- coding: utf-8 -*-
"""面向使用者的高层接口。

其它程序只需要 ``from ganss_open_driver import api``，然后调用：

    api.list_devices()
    api.find_screen_target("auto")
    api.upload_screen("picture.gif", mode="auto", slot=1)
    api.send_command(device, 0x18)

这一层不包含任何 UI 代码，也不依赖具体的操作系统。
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Callable

from . import hid, images, protocol
from .hid import DeviceInfo, HidError
from .protocol import (BULK_OUTPUT_LEN, CTRL_FEATURE_LEN, SCREEN_MAX_FRAMES,
                       STREAM_LEN)

ProgressFn = Callable[[str, int, int], None]


class DeviceNotFound(Exception):
    """没有找到符合条件的设备/通道。"""


class UploadError(Exception):
    """上传过程中设备返回失败。"""


@dataclass
class UploadResult:
    mode: str
    frames: int
    delays: list[int]
    data_len: int
    slot: int
    seconds: float
    units: int
    unit_name: str
    data: bytes | None = None
    ctrl: DeviceInfo | None = None
    bulk: DeviceInfo | None = None


# --------------------------------------------------------------------------
# 设备
# --------------------------------------------------------------------------

def list_devices(only_known: bool = True) -> list[DeviceInfo]:
    devices = hid.enumerate_devices()
    if only_known:
        known = set(protocol.VENDOR_IDS)
        devices = [d for d in devices if (d.vid, d.pid) in known]
    return devices


def device_name(dev: DeviceInfo) -> str:
    return protocol.KNOWN_NAMES.get((dev.vid, dev.pid), dev.product or "")


def find_screen_target(mode: str = "auto") -> tuple[str, DeviceInfo,
                                                    DeviceInfo | None]:
    """找到屏幕上传通道，返回 ``(模式, 控制设备, 批量设备)``。"""
    if mode not in ("auto", "usb", "2.4g"):
        raise ValueError("mode 必须是 auto / usb / 2.4g")

    found = [d for d in list_devices() if d.vid in (0x05AC, 0x32C2)]
    usb_ctrl = usb_bulk = stream = None
    for dev in found:
        vendor = dev.usage_page >= 0xFF00
        if not vendor:
            continue
        if dev.report_feat >= CTRL_FEATURE_LEN and usb_ctrl is None:
            usb_ctrl = dev
        if dev.report_out >= BULK_OUTPUT_LEN and usb_bulk is None:
            usb_bulk = dev
        if (dev.report_in == STREAM_LEN and dev.report_out == STREAM_LEN
                and stream is None):
            stream = dev

    if mode in ("auto", "usb") and usb_ctrl and usb_bulk:
        return "usb", usb_ctrl, usb_bulk
    if mode in ("auto", "2.4g") and stream:
        return "2.4g", stream, None

    if mode == "usb":
        raise DeviceNotFound(
            "没有找到有线模式的上传通道。\n"
            "请把键盘切换到有线/USB 模式（USB 线直连），确认出现\n"
            "  Feature=64 字节的控制接口 + Output=4096 字节的批量接口。")
    if mode == "2.4g":
        raise DeviceNotFound(
            "没有找到 2.4G 上传通道。\n"
            "请确认 2.4G 接收器已连接，且键盘处于 2.4G 模式。")
    raise DeviceNotFound(
        "没有找到可用的屏幕上传通道。\n"
        "有线模式需要 Feature=64 字节控制接口 + Output=4096 字节批量接口；\n"
        "2.4G 模式需要 32/32 字节厂商接口。\n"
        "可运行 `ganss-open-driver.py list` 查看当前接口。")


def pick_device(interface: int | None = None,
                path: str | None = None) -> DeviceInfo:
    """按接口号或设备路径选择一个 HID 接口。

    同一个接口号可能同时出现在有线控制接口和 2.4G 接口上，因此匹配到多个
    设备时会报错并列出候选，而不是随便选一个。
    """
    devices = list_devices()
    if path is not None:
        devices = [d for d in devices if d.path == path]
    if interface is not None:
        devices = [d for d in devices if d.interface == interface]
    if not devices:
        raise DeviceNotFound("没有找到设备。")
    if len(devices) > 1:
        raise DeviceNotFound(
            "匹配到多个接口，请用 path 指定：\n" +
            "\n".join("  if=%-2d usage=%04x:%-4x %s"
                      % (d.interface, d.usage_page, d.usage, d.path)
                      for d in devices))
    return devices[0]


# --------------------------------------------------------------------------
# 命令
# --------------------------------------------------------------------------

def probe(dev: DeviceInfo, opcode: int = 0x18, timeout: float = 1.0):
    """发送只读命令并返回 ``(ok, request, response)``。"""
    with hid.open_feature(dev.path) as ch:
        return hid.send_command(ch, opcode, timeout=timeout)


def send_command(dev: DeviceInfo, opcode: int, params: bytes | str = b"",
                 retries: int = 3, timeout: float = 1.0):
    with hid.open_feature(dev.path) as ch:
        return hid.send_command(ch, opcode, params, retries=retries,
                                timeout=timeout)


# --------------------------------------------------------------------------
# 屏幕上传
# --------------------------------------------------------------------------

def build_payload_from_image(image_path: str, delay: int | None = None,
                             max_frames: int = SCREEN_MAX_FRAMES,
                             stretch: bool = False
                             ) -> tuple[bytes, int, list[int]]:
    """读取图片并生成屏幕缓冲区，返回 ``(数据, 帧数, 延迟列表)``。"""
    frames = images.load_frames(image_path, stretch=stretch,
                                width=protocol.SCREEN_W,
                                height=protocol.SCREEN_H)
    if delay is not None:
        delays = [max(1, int(delay))] * len(frames)
    else:
        delays = [max(1, f.delay_ms) for f in frames]
    if len(frames) > max_frames:
        frames = frames[:max_frames]
        delays = delays[:max_frames]
    data, n = protocol.build_screen_buffer(
        [f.rgb for f in frames], delays, max_frames=max_frames)
    return data, n, delays[:n]


def upload_screen(image_path: str, mode: str = "auto", slot: int = 1,
                  delay: int | None = None,
                  max_frames: int = SCREEN_MAX_FRAMES,
                  stretch: bool = False, verify: bool = True,
                  progress: ProgressFn | None = None,
                  save: str | None = None) -> UploadResult:
    """把图片上传到键盘屏幕。

    ``progress(stage, done, total)`` 会在准备、每个数据块/包、结束时调用。
    """
    if not 1 <= slot <= 255:
        raise ValueError("槽位必须在 1..255 之间")

    data, frames, delays = build_payload_from_image(
        image_path, delay=delay, max_frames=max_frames, stretch=stretch)
    return upload_buffer(data, frames, delays, mode=mode, slot=slot,
                         verify=verify, progress=progress, save=save)


def upload_buffer(data: bytes, frames: int, delays: list[int],
                  mode: str = "auto", slot: int = 1, verify: bool = True,
                  progress: ProgressFn | None = None,
                  save: str | None = None) -> UploadResult:
    """上传已经打包好的屏幕缓冲区。

    ``data`` / ``frames`` / ``delays`` 通常来自 :func:`build_payload_from_image`，
    这样可以避免界面层为了预览而重复解码图片。
    """
    if not 1 <= slot <= 255:
        raise ValueError("槽位必须在 1..255 之间")
    if not data:
        raise ValueError("缓冲区为空")

    if save:
        with open(save, "wb") as fh:
            fh.write(data)

    kind, ctrl, bulk = find_screen_target(mode)
    started = time.monotonic()

    if kind == "usb":
        units = protocol.usb_block_count(len(data))
        unit_name = "块"
        _upload_usb(ctrl, bulk, data, slot, progress)
    else:
        units = protocol.stream_packet_count(len(data))
        unit_name = "包"
        _upload_stream(ctrl, data, slot, progress, verify=verify)

    return UploadResult(
        mode=kind, frames=frames, delays=delays, data_len=len(data),
        slot=slot, seconds=time.monotonic() - started, units=units,
        unit_name=unit_name, data=data, ctrl=ctrl, bulk=bulk)


def _report(text: str, done: int, total: int, progress: ProgressFn | None):
    if progress:
        progress(text, done, total)


def _upload_usb(ctrl: DeviceInfo, bulk: DeviceInfo, data: bytes, slot: int,
                progress: ProgressFn | None) -> None:
    blocks = protocol.usb_block_count(len(data))
    params = protocol.usb_upload_params(slot, blocks)

    _report("准备", 0, blocks, progress)
    with hid.open_feature(ctrl.path) as ch:
        ok, _, resp = hid.send_command(ch, 0x18)
        if not ok:
            raise UploadError("设备拒绝准备命令 04 18：%s"
                              % protocol.describe_response(resp))
        ok, _, resp = hid.send_command(ch, 0x72, params)
        if not ok:
            raise UploadError("设备拒绝上传参数 04 72：%s"
                              % protocol.describe_response(resp))
        time.sleep(0.02)

    padded = protocol.pad_usb_data(data)
    with hid.open_raw(bulk.path, input_len=bulk.report_in + 1) as raw:
        for i in range(blocks):
            raw.write(padded[i * protocol.USB_CHUNK:
                             (i + 1) * protocol.USB_CHUNK])
            raw.read(protocol.USB_CHUNK, 300)
            _report("上传", i + 1, blocks, progress)

    with hid.open_feature(ctrl.path) as ch:
        ok, _, resp = hid.send_command(ch, 0x02)
        if not ok:
            raise UploadError("设备拒绝结束命令 04 02：%s"
                              % protocol.describe_response(resp))


def _stream_send(raw, pkt: bytes, label: str, verify: bool) -> None:
    try:
        raw.write(pkt)
    except HidError:
        time.sleep(0.01)
        raw.write(pkt)
    if not verify:
        return
    for _ in range(20):
        resp = raw.read(32, 5)
        if len(resp) >= 3 and resp[:3] == pkt[:3]:
            return
        time.sleep(0.01)
    raise UploadError("包 %s 未收到设备回显，上传中止" % label)


def _upload_stream(dev: DeviceInfo, data: bytes, slot: int,
                   progress: ProgressFn | None, verify: bool = True) -> None:
    count = protocol.stream_packet_count(len(data))
    with hid.open_raw(dev.path, input_len=dev.report_in + 1) as raw:
        header = protocol.stream_header(slot, count)
        _stream_send(raw, header, "头部", verify)
        for idx in range(count):
            chunk = data[idx * protocol.STREAM_PACKET:
                         (idx + 1) * protocol.STREAM_PACKET]
            pkt = protocol.stream_data_packet(idx, chunk)
            _stream_send(raw, pkt, "数据 %d/%d" % (idx + 1, count), verify)
            time.sleep(0.002)
            _report("上传", idx + 1, count, progress)


# --------------------------------------------------------------------------
# 杂项
# --------------------------------------------------------------------------

UDEV_RULE = """\
# /etc/udev/rules.d/99-ganss-open-driver.rules
# GANSS GS3108T-PRO / 2.4G 接收器 / Sonix SN8F2250 ISP
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="05ac", ATTRS{idProduct}=="024f", MODE="0660", GROUP="wheel"
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="32c2", ATTRS{idProduct}=="0066", MODE="0660", GROUP="wheel"
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0c45", ATTRS{idProduct}=="8009", MODE="0660", GROUP="wheel"
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0c45", ATTRS{idProduct}=="8801", MODE="0660", GROUP="wheel"
"""


def node_permissions(path: str) -> str:
    if not path.startswith("/dev/"):
        return ""
    try:
        st = os.stat(path)
    except OSError as exc:
        return "stat 失败: %s" % exc
    return "%04o uid=%d gid=%d 可读=%s 可写=%s" % (
        st.st_mode & 0o777, st.st_uid, st.st_gid,
        os.access(path, os.R_OK), os.access(path, os.W_OK))


def official_sample() -> str:
    """返回随仓库附带的官方示例 GIF 路径（如果存在）。"""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates = [
        os.path.join(here, "samples", "official.gif"),
        os.path.join(here, "gif", "GS3108T-PRO", "0.gif"),
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return ""
