"""HID 抽象层。

上层只依赖 :class:`DeviceInfo`、:class:`FeatureChannel`、:class:`RawChannel`，
具体实现由平台后端提供：

* Linux：``ganss_open_driver.linux_hidraw``（sysfs + /dev/hidraw + ioctl）
* Windows：``ganss_open_driver.windows_hid``（SetupAPI + hid.dll）

两个后端的约定完全一致：

* Feature 通道的缓冲区第一个字节是 report ID（本设备恒为 0）。
* 发送 Feature 时传入 64 字节载荷，由后端补上 report ID 0。
* 读取 Feature 时返回 64 字节载荷，report ID 已被去掉。
* Raw 通道的 ``write`` 接收“不含 report ID”的载荷，后端补 0。
* Raw 通道的 ``read`` 返回“不含 report ID”的输入报告。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

from .protocol import make_payload


class HidError(OSError):
    """HID 设备打开/读写失败。"""


class HidTimeout(HidError):
    """等待设备响应超时。"""


@dataclass
class DeviceInfo:
    path: str
    vid: int
    pid: int
    interface: int
    usage_page: int
    usage: int
    product: str = ""
    report_in: int = 0  # 不含 report ID
    report_out: int = 0
    report_feat: int = 0
    extra: dict = field(default_factory=dict)

    @property
    def vidpid(self) -> tuple[int, int]:
        return self.vid, self.pid

    def label(self) -> str:
        return "%04x:%04x if=%d usage=%04x:%04x" % (
            self.vid,
            self.pid,
            self.interface,
            self.usage_page,
            self.usage,
        )


class FeatureChannel:
    """HID Feature Report 通道。"""

    def send_payload(self, payload: bytes) -> None:
        raise NotImplementedError

    def get_payload(self, timeout: float = 1.0) -> bytes:
        raise NotImplementedError

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class RawChannel:
    """不带 Feature 的 HID 输入/输出通道。"""

    def write(self, payload: bytes) -> None:
        raise NotImplementedError

    def read(self, length: int, timeout_ms: int) -> bytes:
        raise NotImplementedError

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# --------------------------------------------------------------------------
# 平台后端选择
# --------------------------------------------------------------------------

_backend = None


def get_backend():
    global _backend
    if _backend is not None:
        return _backend
    if sys.platform.startswith("linux"):
        from . import linux_hidraw as mod
    elif sys.platform.startswith("win"):
        from . import windows_hid as mod
    else:
        raise HidError("暂不支持当前平台：%s" % sys.platform)
    _backend = mod
    return mod


def enumerate_devices() -> list[DeviceInfo]:
    return get_backend().enumerate_devices()


def open_feature(path: str) -> FeatureChannel:
    return get_backend().open_feature(path)


def open_raw(path: str, input_len: int = 0) -> RawChannel:
    """打开原始读写通道。

    ``input_len`` 是输入报告长度（含 report ID），Windows 后端用它判断
    是否需要剥掉开头的 report ID；Linux 后端忽略该参数。
    """
    return get_backend().open_raw(path, input_len=input_len)


# --------------------------------------------------------------------------
# 通用命令收发
# --------------------------------------------------------------------------


def send_command(
    channel: FeatureChannel,
    opcode: int,
    params: bytes | str = b"",
    retries: int = 3,
    delay: float = 0.02,
    timeout: float = 1.0,
):
    """发送一条 0x04 命令并读取响应，返回 ``(ok, request, response)``。"""
    import time

    from .protocol import parse_response

    payload = make_payload(opcode, params)
    last_exc: Exception | None = None
    for _ in range(max(1, retries)):
        try:
            channel.send_payload(payload)
            if delay:
                time.sleep(delay)
            resp = channel.get_payload(timeout)
            return parse_response(resp).ok, payload, resp
        except (HidError, OSError) as exc:
            last_exc = exc
            time.sleep(0.05)
    raise HidError(str(last_exc) if last_exc else "命令发送失败")
