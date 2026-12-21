"""GANSS 带屏键盘型号配置（profile）。

一个型号 = 一组平台无关的参数，全部集中在这里：

* VID/PID（有线键盘、2.4G 键盘/流式通道、2.4G 接收器各一对）
* 屏幕尺寸、缓冲区头部长度、最大帧数（用于打包屏幕数据）
* 产品字符串关键字（同一组 VID/PID 被多个型号共用时用来区分）

新增型号有两种方式：

1. 往 :data:`BUILTIN_PROFILES` 里加一条（随代码分发）；
2. 写一个 JSON 文件，用 ``--profile @my-keyboard.json`` 加载（无需改代码），
   格式见 :func:`load_profile_file`。

这些数值可以从官方驱动的 ``config.xml``（VID/PID）与
``layouts/rgb-keyboard.xml`` 的 ``<screen …/>`` 一行（宽高、头部长度、
最大帧数）抄出来。也可以先用 ``ganss-open-driver.py list --all`` 确认
设备的 VID/PID、报告长度和产品名。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any

VidPid = tuple[int, int]


def _norm(text: str) -> str:
    """型号名归一化：忽略大小写、空格、下划线和连字符。"""
    return re.sub(r"[\s_\-]+", "", str(text).strip().lower())


@dataclass(frozen=True)
class DeviceProfile:
    """一个键盘型号的静态参数。"""

    key: str  # 稳定标识，如 "GS3108T-PRO"
    name: str  # 展示名，如 "GANSS GS3108T-PRO"
    usb: VidPid | None = None  # 有线模式的 VID/PID
    wireless: VidPid | None = None  # 2.4G 键盘 / 流式通道的 VID/PID
    receiver: VidPid | None = None  # 2.4G 接收器的 VID/PID
    aliases: tuple[str, ...] = ()  # 额外可接受的 --profile 名字
    product_names: tuple[str, ...] = ()  # 产品字符串关键字（区分同 VID/PID）
    screen_width: int = 240
    screen_height: int = 135
    max_frames: int = 108
    head: int = 0x100  # gif_headlength
    min_brightness: int = 0
    max_brightness: int = 5
    min_speed: int = 0
    max_speed: int = 5

    def __post_init__(self) -> None:
        if not str(self.key).strip():
            raise ValueError("profile.key 不能为空")
        if not str(self.name).strip():
            raise ValueError("profile.name 不能为空")
        for label, value in (
            ("usb", self.usb),
            ("wireless", self.wireless),
            ("receiver", self.receiver),
        ):
            if value is None:
                continue
            if len(value) != 2:
                raise ValueError("profile.%s 必须是 (vid, pid)" % label)
            vid, pid = value
            if not (0 <= int(vid) <= 0xFFFF and 0 <= int(pid) <= 0xFFFF):
                raise ValueError("profile.%s 的 VID/PID 超出 16 位范围" % label)
        if int(self.screen_width) <= 0 or int(self.screen_height) <= 0:
            raise ValueError("屏幕尺寸必须大于 0")
        if int(self.max_frames) <= 0:
            raise ValueError("max_frames 必须大于 0")
        if int(self.max_frames) > 255:
            raise ValueError("max_frames 不能超过 255（延迟表只有 255 字节）")
        if int(self.head) < 2:
            raise ValueError("head 至少为 2（1 字节帧数 + 至少 1 字节延迟）")
        if int(self.max_frames) > int(self.head) - 1:
            raise ValueError("max_frames 不能超过 head - 1，否则会覆盖帧数据")
        if int(self.min_brightness) < 0 or int(self.min_brightness) > int(self.max_brightness):
            raise ValueError(
                "灯光亮度范围无效：%s..%s" % (self.min_brightness, self.max_brightness)
            )
        if int(self.max_brightness) > 255:
            raise ValueError("灯光亮度不能超过 255")
        if int(self.min_speed) < 0 or int(self.min_speed) > int(self.max_speed):
            raise ValueError("灯光速度范围无效：%s..%s" % (self.min_speed, self.max_speed))
        if int(self.max_speed) > 255:
            raise ValueError("灯光速度不能超过 255")

    @property
    def frame_bytes(self) -> int:
        """单帧 RGB565 字节数。"""
        return int(self.screen_width) * int(self.screen_height) * 2

    @property
    def vidpids(self) -> tuple[VidPid, ...]:
        """该型号用到的所有 VID/PID（去重、保持顺序）。"""
        seen: list[VidPid] = []
        for vp in (self.usb, self.wireless, self.receiver):
            if vp is not None and vp not in seen:
                seen.append(vp)
        return tuple(seen)

    def buffer_len(self, frames: int) -> int:
        """``frames`` 帧屏幕缓冲区的完整长度。"""
        return int(self.head) + int(frames) * self.frame_bytes

    def matches(self, device: Any) -> bool:
        """设备的 VID/PID 是否属于这个型号（不判断产品名）。"""
        return (int(getattr(device, "vid", -1)), int(getattr(device, "pid", -1))) in self.vidpids

    def matches_product(self, product: str) -> bool:
        """产品字符串是否命中该型号的关键字。"""
        text = str(product or "").lower()
        if not text:
            return False
        return any(name.lower() in text for name in self.product_names)

    def screen_text(self) -> str:
        return "%dx%d" % (self.screen_width, self.screen_height)

    def to_dict(self) -> dict[str, Any]:
        """转成可 JSON 序列化的字典（``load_profile_file`` 的逆操作）。"""

        def vp(value: VidPid | None) -> list[str] | None:
            return None if value is None else ["%04x" % value[0], "%04x" % value[1]]

        return {
            "key": self.key,
            "name": self.name,
            "usb": vp(self.usb),
            "wireless": vp(self.wireless),
            "receiver": vp(self.receiver),
            "aliases": list(self.aliases),
            "product_names": list(self.product_names),
            "screen_width": self.screen_width,
            "screen_height": self.screen_height,
            "max_frames": self.max_frames,
            "head": self.head,
            "min_brightness": self.min_brightness,
            "max_brightness": self.max_brightness,
            "min_speed": self.min_speed,
            "max_speed": self.max_speed,
        }


# --------------------------------------------------------------------------
# 内置型号表
# --------------------------------------------------------------------------

BUILTIN_PROFILES: tuple[DeviceProfile, ...] = (
    DeviceProfile(
        key="GS3108T-PRO",
        name="GANSS GS3108T-PRO",
        usb=(0x05AC, 0x024F),
        wireless=(0x05AC, 0x024F),
        receiver=(0x32C2, 0x0066),
        aliases=("3108T", "GS3108T"),
        product_names=("GS3108T-PRO",),
        screen_width=240,
        screen_height=135,
        max_frames=108,
        head=0x100,
        min_brightness=0,
        max_brightness=5,
        min_speed=0,
        max_speed=5,
    ),
)

DEFAULT_PROFILE = BUILTIN_PROFILES[0]

# 与屏幕无关、但可能在 list 里出现的已知设备（用于命名）。
EXTRA_NAMES: dict[VidPid, str] = {
    (0x32C2, 0x0066): "2.4G 接收器",
    (0x0C45, 0x8009): "Sonix ISP (8009)",
    (0x0C45, 0x8801): "Sonix ISP (8801)",
}


# --------------------------------------------------------------------------
# 查询
# --------------------------------------------------------------------------


def all_profiles() -> tuple[DeviceProfile, ...]:
    return BUILTIN_PROFILES


def default_profile() -> DeviceProfile:
    return DEFAULT_PROFILE


def find(key: str) -> DeviceProfile | None:
    """按 key / 展示名 / 别名查一个内置型号（不区分大小写）。"""
    wanted = _norm(key)
    if not wanted:
        return None
    for prof in BUILTIN_PROFILES:
        names = (prof.key, prof.name) + tuple(prof.aliases)
        if any(_norm(name) == wanted for name in names):
            return prof
    return None


def for_vidpid(vid: int, pid: int) -> DeviceProfile | None:
    """按 VID/PID 找型号。"""
    vp = (int(vid), int(pid))
    for prof in BUILTIN_PROFILES:
        if vp in prof.vidpids:
            return prof
    return None


def for_device(device: Any) -> DeviceProfile | None:
    """按设备信息找型号；同一 VID/PID 属于多个型号时用产品名区分。

    例如多款 GANSS 键盘都借用 ``05ac:024f``，这时 ``product_names``
    里的关键字（如 ``GS3108T-PRO``）就是唯一可靠的区分依据。
    """
    vidpid = (int(getattr(device, "vid", -1)), int(getattr(device, "pid", -1)))
    candidates = [p for p in BUILTIN_PROFILES if vidpid in p.vidpids]
    if not candidates:
        return None
    product = getattr(device, "product", "") or ""
    for prof in candidates:
        if prof.matches_product(product):
            return prof
    return candidates[0]


def known_vidpids() -> set[VidPid]:
    """所有已知 VID/PID：内置型号 + 附加设备。"""
    ids: set[VidPid] = set(EXTRA_NAMES)
    for prof in BUILTIN_PROFILES:
        ids.update(prof.vidpids)
    return ids


def device_name(vid: int, pid: int) -> str:
    """VID/PID 对应的展示名（找不到返回空串）。"""
    vp = (int(vid), int(pid))
    # 键盘本体优先显示型号名；接收器 / ISP 模式使用附加名称。
    for prof in BUILTIN_PROFILES:
        if vp in (prof.usb, prof.wireless):
            return prof.name
    if vp in EXTRA_NAMES:
        return EXTRA_NAMES[vp]
    prof = for_vidpid(*vp)
    return prof.name if prof is not None else ""


# --------------------------------------------------------------------------
# 自定义型号（JSON）
# --------------------------------------------------------------------------


def _parse_vidpid(value: Any, label: str) -> VidPid | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        text = value.strip().lower().replace(":", "").replace("0x", "")
        if len(text) != 8:
            raise ValueError('%s 必须写成 "05ac:024f" 或 [0x05ac, 0x024f]' % label)
        try:
            return int(text[:4], 16), int(text[4:], 16)
        except ValueError:
            raise ValueError("%s 不是合法的 VID/PID：%r" % (label, value)) from None
    if isinstance(value, (list, tuple)) and len(value) == 2:

        def one(item: Any) -> int:
            if isinstance(item, str):
                return int(item, 0)
            return int(item)

        try:
            vid, pid = one(value[0]), one(value[1])
        except (TypeError, ValueError):
            raise ValueError("%s 不是合法的 VID/PID：%r" % (label, value)) from None
        if not (0 <= vid <= 0xFFFF and 0 <= pid <= 0xFFFF):
            raise ValueError("%s 的 VID/PID 超出 16 位范围" % label)
        return vid, pid
    raise ValueError('%s 必须写成 "05ac:024f" 或 [0x05ac, 0x024f]' % label)


def _parse_int(value: Any, label: str, default: int) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, str):
        return int(value, 0)
    return int(value)


def load_profile_file(path: str | os.PathLike[str]) -> DeviceProfile:
    """从 JSON 文件加载一个型号配置。

    示例::

        {
          "key": "GS3101T-PRO",
          "name": "GANSS GS3101T-PRO",
          "usb": "05ac:024f",
          "wireless": "0c45:fefe",
          "receiver": "0c45:fefe",
          "aliases": ["3101T"],
          "product_names": ["GS3101T-PRO"],
          "screen_width": 240,
          "screen_height": 135,
          "max_frames": 108,
          "head": 256
        }

    只有 ``key`` 和 ``name`` 是必填的；其余字段使用默认值。
    """
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise ValueError("无法读取型号文件 %s：%s" % (path, exc)) from exc
    except json.JSONDecodeError as exc:
        raise ValueError("型号文件不是合法 JSON：%s（%s）" % (path, exc)) from exc
    if not isinstance(data, dict):
        raise ValueError("型号配置必须是一个 JSON 对象：%s" % path)

    width = _parse_int(data.get("screen_width"), "screen_width", 240)
    height = _parse_int(data.get("screen_height"), "screen_height", 135)
    screen = data.get("screen")
    if isinstance(screen, str) and "x" in screen.lower():
        try:
            width_text, height_text = re.split(r"[xX]", screen, maxsplit=1)
            width = int(width_text.strip(), 0)
            height = int(height_text.strip(), 0)
        except ValueError:
            raise ValueError('screen 必须写成 "240x135"：%r' % screen) from None

    return DeviceProfile(
        key=str(data.get("key", "") or "").strip(),
        name=str(data.get("name", "") or "").strip(),
        usb=_parse_vidpid(data.get("usb"), "usb"),
        wireless=_parse_vidpid(data.get("wireless"), "wireless"),
        receiver=_parse_vidpid(data.get("receiver"), "receiver"),
        aliases=tuple(str(x) for x in data.get("aliases", []) or ()),
        product_names=tuple(str(x) for x in data.get("product_names", []) or ()),
        screen_width=width,
        screen_height=height,
        max_frames=_parse_int(data.get("max_frames"), "max_frames", 108),
        head=_parse_int(data.get("head"), "head", 0x100),
        min_brightness=_parse_int(data.get("min_brightness"), "min_brightness", 0),
        max_brightness=_parse_int(data.get("max_brightness"), "max_brightness", 5),
        min_speed=_parse_int(data.get("min_speed"), "min_speed", 0),
        max_speed=_parse_int(data.get("max_speed"), "max_speed", 5),
    )


def load_profile(key_or_path: str) -> DeviceProfile:
    """解析 ``--profile`` 的值：内置型号名，或 ``@文件`` / ``*.json``。

    以 ``@`` 开头的值一律按文件路径处理；其它值先查内置型号，查不到但
    看起来像 JSON 文件（以 ``.json`` 结尾）时再按文件加载。
    """
    text = str(key_or_path or "").strip()
    if not text:
        return DEFAULT_PROFILE
    if text.startswith("@"):
        return load_profile_file(os.path.expanduser(text[1:]))
    prof = find(text)
    if prof is not None:
        return prof
    if text.lower().endswith(".json"):
        return load_profile_file(os.path.expanduser(text))
    names = "、".join(p.key for p in all_profiles())
    raise ValueError("未知型号 %r，可选：%s；也可以传 @型号.json" % (key_or_path, names))


__all__ = [
    "VidPid",
    "DeviceProfile",
    "BUILTIN_PROFILES",
    "DEFAULT_PROFILE",
    "EXTRA_NAMES",
    "all_profiles",
    "default_profile",
    "find",
    "for_vidpid",
    "for_device",
    "known_vidpids",
    "device_name",
    "load_profile_file",
    "load_profile",
]
