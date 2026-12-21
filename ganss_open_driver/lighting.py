"""GANSS 带屏键盘 RGB 灯光协议（USB 有线 + 2.4G 无线）。

本模块实现的是官方 Windows 驱动 ``DeviceDriver.exe`` 里使用的旧版灯光报文
（从驱动反汇编还原，并在 GS3108T-PRO 上验证过），不是网页版配置工具
（ganss.driveall.cn）使用的 0xAA/0x55 协议。两种协议不兼容：网页版协议
只在较新的 DSMFW 序列号固件上工作，本模块面向老固件和 2.4G 模式。

USB 有线模式（接口 usage_page=0xFF13，64 字节 Feature）::

    00 04 18                                 进入会话，读回执
    00 04 13 00 00 00 00 00 00 01            准备，data[8]=1，读回执
    00 mode R G B 00 00 00 00                64 字节灯效数据包
       colorful brightness speed direction
       00 00 AA 55
    00 04 02                                 结束会话，读回执
    00 04 F0                                 保存，不读回执

2.4G 无线模式（接口 usage_page=0xFF60，32 字节 Output）::

    00 05 10 00 mode R G B 00 00 00 00
    colorful brightness speed direction 00 00 AA 55
    ... 00 校验和

这里的 ``00`` 是 report ID，由后端自动补上，所以本模块只构造后面的
32 字节载荷；载荷第 31 字节是前 31 字节之和的低 8 位。

逐键 RGB（仅 USB 有线）::

    04 18 → 04 13 data[8]=1 → 实时模式包 0x80 → 04 02 → 04 F0
    04 18 → 04 23 data[2]=0 data[8]=9 → 9 × 64 字节逐键数据 → 04 02

576 字节逐键数据 = 144 条 4 字节记录 ``[key_index][R][G][B]``，最后两字节
固定 ``AA 55``，会覆盖第 143 条记录的 G/B 字节。写入后键盘停在实时灯光
模式，按 ``FN+(-)`` / ``FN+(+)`` 会退出到键盘自己保存的灯效。

重要限制：这套旧协议只有“写入”命令，没有“读取当前灯效”的命令，所以本
模块不提供读取接口。未指定的参数请由调用方自己保存，不要假装是从键盘
读回来的。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Mapping, NamedTuple

from . import protocol
from .hid import FeatureChannel, RawChannel


class LightingError(Exception):
    """灯光协议或设备操作失败。"""


# --------------------------------------------------------------------------
# 协议常量
# --------------------------------------------------------------------------

USB_FEATURE_LEN = 64
WIRELESS_FRAME_LEN = 32
LIGHT_PAYLOAD_LEN = 64
PER_KEY_RECORD_COUNT = 144
PER_KEY_RECORD_SIZE = 4
PER_KEY_PAYLOAD_LEN = PER_KEY_RECORD_COUNT * PER_KEY_RECORD_SIZE
PER_KEY_CHUNK_SIZE = 64
PER_KEY_CHUNK_COUNT = PER_KEY_PAYLOAD_LEN // PER_KEY_CHUNK_SIZE
PER_KEY_CLEAR_CHUNK_COUNT = 8
PER_KEY_MAGIC = bytes([0xAA, 0x55])

MODE_MIN = 1
MODE_MAX = 20
MODE_STATIC = 1
MODE_OFF = 20
DIRECTION_MIN = 0
DIRECTION_MAX = 3

DEFAULT_MODE = MODE_STATIC
DEFAULT_RED = 255
DEFAULT_GREEN = 0
DEFAULT_BLUE = 0
DEFAULT_COLORFUL = 0
DEFAULT_BRIGHTNESS = 5
DEFAULT_SPEED = 3
DEFAULT_DIRECTION = 0

USB_USAGE_PAGE = 0xFF13
WIRELESS_USAGE_PAGE = 0xFF60


# --------------------------------------------------------------------------
# 灯效模式表
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class LightMode:
    """一个灯效模式的编号、英文 key、中文名和额外别名。"""

    value: int
    key: str
    name: str
    aliases: tuple[str, ...] = ()


LED_MODES: tuple[LightMode, ...] = (
    LightMode(1, "static", "静态恒亮", ("static", "恒亮", "常亮")),
    LightMode(2, "single_on", "单点亮", ("single", "single_on", "点亮")),
    LightMode(3, "single_off", "单熄灭", ("single_off", "熄灭")),
    LightMode(4, "stars", "繁星点点", ("star", "stars")),
    LightMode(5, "flying", "漫天飞舞", ("fly", "flying")),
    LightMode(6, "bloom", "百花争艳", ("flowers", "bloom")),
    LightMode(7, "breathing", "动态呼吸", ("breath", "breathing", "呼吸")),
    LightMode(8, "spectrum", "光谱循环", ("rainbow", "spectrum", "cycle", "光谱")),
    LightMode(9, "spring", "彩泉涌动", ("fountain", "spring")),
    LightMode(10, "cross", "多彩纵横", ("colorful_cross", "cross")),
    LightMode(11, "wave", "随波逐流", ("wave", "flowing", "随波")),
    LightMode(12, "winding", "峰回路转", ("turn", "winding")),
    LightMode(13, "trigger", "一触即发", ("reactive", "trigger")),
    LightMode(14, "two_birds", "一石二鸟", ("two", "two_birds")),
    LightMode(15, "ripple", "涟漪扩散", ("ripple",)),
    LightMode(16, "streaming", "川流不息", ("stream", "streaming")),
    LightMode(17, "mountains", "重峦叠嶂", ("mountain", "mountains")),
    LightMode(18, "drizzle", "斜风细雨", ("rain", "drizzle")),
    LightMode(19, "shuttle", "来回穿梭", ("shuttle", "back_forth")),
    LightMode(20, "off", "关闭背光", ("off", "关闭", "关灯")),
)

MODE_BY_VALUE: dict[int, LightMode] = {m.value: m for m in LED_MODES}
MODE_BY_KEY: dict[str, LightMode] = {m.key: m for m in LED_MODES}


def mode_name(value: int) -> str:
    """返回模式编号对应的中文名，未知编号返回“模式 N”。"""
    mode = MODE_BY_VALUE.get(int(value))
    return mode.name if mode else "模式 %d" % int(value)


def resolve_mode(value) -> int:
    """把模式编号、英文 key 或中文名解析成 1..20 的固件模式号。"""
    if isinstance(value, bool):
        raise ValueError("灯效模式不能是布尔值")
    if isinstance(value, int):
        if value in MODE_BY_VALUE:
            return value
        raise ValueError("未知灯效模式：%d（可用值 %d..%d）" % (value, MODE_MIN, MODE_MAX))
    text = str(value).strip()
    if not text:
        raise ValueError("灯效模式不能为空")
    lowered = text.lower()
    try:
        number = int(text, 0)
    except ValueError:
        number = None
    if number is not None:
        if number in MODE_BY_VALUE:
            return number
        raise ValueError("未知灯效模式：%r（可用值 %d..%d）" % (text, MODE_MIN, MODE_MAX))
    for mode in LED_MODES:
        names = (mode.key, mode.name) + mode.aliases
        if any(lowered == item.lower() for item in names):
            return mode.value
    raise ValueError("未知灯效模式：%r（可用 `lighting modes` 查看编号和名称）" % text)


# --------------------------------------------------------------------------
# 颜色与灯效结构
# --------------------------------------------------------------------------


class Rgb(NamedTuple):
    """一个 RGB 颜色，三个分量都是 0..255。"""

    red: int
    green: int
    blue: int


COLOR_NAMES: dict[str, Rgb] = {
    "red": Rgb(255, 0, 0),
    "green": Rgb(0, 255, 0),
    "blue": Rgb(0, 0, 255),
    "white": Rgb(255, 255, 255),
    "black": Rgb(0, 0, 0),
    "yellow": Rgb(255, 255, 0),
    "cyan": Rgb(0, 255, 255),
    "magenta": Rgb(255, 0, 255),
    "purple": Rgb(255, 0, 255),
    "orange": Rgb(255, 128, 0),
    "pink": Rgb(255, 192, 203),
    "warm": Rgb(255, 180, 107),
    "红": Rgb(255, 0, 0),
    "绿": Rgb(0, 255, 0),
    "蓝": Rgb(0, 0, 255),
    "白": Rgb(255, 255, 255),
    "黑": Rgb(0, 0, 0),
    "黄": Rgb(255, 255, 0),
    "青": Rgb(0, 255, 255),
    "紫": Rgb(255, 0, 255),
    "橙": Rgb(255, 128, 0),
}


def format_rgb(red: int, green: int, blue: int) -> str:
    """把 RGB 三个分量格式化成 ``#RRGGBB``。"""
    return "#%02X%02X%02X" % (int(red) & 0xFF, int(green) & 0xFF, int(blue) & 0xFF)


def parse_color(value) -> Rgb:
    """解析颜色：``#rrggbb`` / ``rrggbb`` / ``#rgb`` / ``r,g,b`` / 英文或中文颜色名。"""
    if isinstance(value, Rgb):
        return value
    if isinstance(value, (tuple, list)) and len(value) == 3:
        rgb = Rgb(int(value[0]), int(value[1]), int(value[2]))
        _validate_rgb(rgb)
        return rgb
    text = str(value).strip()
    if not text:
        raise ValueError("颜色不能为空")
    named = COLOR_NAMES.get(text.lower())
    if named is not None:
        return named
    if "," in text:
        parts = [part.strip() for part in text.split(",")]
        if len(parts) != 3:
            raise ValueError("颜色应为 r,g,b 三个分量：%r" % text)
        try:
            rgb = Rgb(int(parts[0], 0), int(parts[1], 0), int(parts[2], 0))
        except ValueError:
            raise ValueError("颜色分量不是整数：%r" % text) from None
        _validate_rgb(rgb)
        return rgb
    hex_text = text[1:] if text.startswith("#") else text
    if len(hex_text) == 3 and all(ch in "0123456789abcdefABCDEF" for ch in hex_text):
        hex_text = "".join(ch * 2 for ch in hex_text)
    if len(hex_text) != 6 or not all(ch in "0123456789abcdefABCDEF" for ch in hex_text):
        raise ValueError("无法识别颜色：%r（示例：#ff0000、f00、255,0,0、red）" % text)
    return Rgb(int(hex_text[0:2], 16), int(hex_text[2:4], 16), int(hex_text[4:6], 16))


def _validate_rgb(rgb: Rgb) -> None:
    for component in rgb:
        if not 0 <= int(component) <= 255:
            raise ValueError("颜色分量必须在 0..255 之间：%r" % (rgb,))


def parse_colorful(value) -> int:
    """解析多彩开关：0/1、true/false、on/off、单色/多彩。"""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        if value in (0, 1):
            return value
        raise ValueError("多彩开关只能是 0 或 1：%r" % value)
    text = str(value).strip().lower()
    if text in ("1", "on", "true", "yes", "colorful", "multi", "多彩", "彩色"):
        return 1
    if text in ("0", "off", "false", "no", "single", "单色"):
        return 0
    raise ValueError("多彩开关应为 0/1、on/off 或 单色/多彩：%r" % value)


@dataclass
class LightEffect:
    """一条完整的灯效设置。

    官方驱动每次下发都是整包，所以即使只想改一个字段，也要提供其余
    字段的值；旧协议不支持从键盘读取当前设置。
    """

    mode: int = DEFAULT_MODE
    red: int = DEFAULT_RED
    green: int = DEFAULT_GREEN
    blue: int = DEFAULT_BLUE
    colorful: int = DEFAULT_COLORFUL
    brightness: int = DEFAULT_BRIGHTNESS
    speed: int = DEFAULT_SPEED
    direction: int = DEFAULT_DIRECTION

    @property
    def rgb(self) -> Rgb:
        return Rgb(int(self.red), int(self.green), int(self.blue))

    def set_rgb(self, value) -> None:
        rgb = parse_color(value)
        self.red, self.green, self.blue = rgb

    def validate(self, profile=None) -> None:
        """检查所有字段范围；传入 profile 时亮度/速度按型号范围检查。"""
        if not isinstance(self.mode, int) or not MODE_MIN <= self.mode <= MODE_MAX:
            raise ValueError("灯效模式必须在 %d..%d 之间：%r" % (MODE_MIN, MODE_MAX, self.mode))
        _validate_rgb(self.rgb)
        if self.colorful not in (0, 1):
            raise ValueError("多彩开关只能是 0 或 1：%r" % (self.colorful,))
        if (
            not isinstance(self.direction, int)
            or not DIRECTION_MIN <= self.direction <= DIRECTION_MAX
        ):
            raise ValueError(
                "方向必须在 %d..%d 之间：%r" % (DIRECTION_MIN, DIRECTION_MAX, self.direction)
            )
        min_b = int(getattr(profile, "min_brightness", 0)) if profile else 0
        max_b = int(getattr(profile, "max_brightness", 255)) if profile else 255
        if not isinstance(self.brightness, int) or not min_b <= self.brightness <= max_b:
            raise ValueError("亮度必须在 %d..%d 之间：%r" % (min_b, max_b, self.brightness))
        min_s = int(getattr(profile, "min_speed", 0)) if profile else 0
        max_s = int(getattr(profile, "max_speed", 255)) if profile else 255
        if not isinstance(self.speed, int) or not min_s <= self.speed <= max_s:
            raise ValueError("速度必须在 %d..%d 之间：%r" % (min_s, max_s, self.speed))

    def to_usb_payload(self) -> bytes:
        """生成 USB 有线模式的 64 字节 Feature 数据包。"""
        self.validate()
        payload = bytearray(LIGHT_PAYLOAD_LEN)
        payload[0] = self.mode & 0xFF
        payload[1] = self.red & 0xFF
        payload[2] = self.green & 0xFF
        payload[3] = self.blue & 0xFF
        payload[8] = self.colorful & 0xFF
        payload[9] = self.brightness & 0xFF
        payload[10] = self.speed & 0xFF
        payload[11] = self.direction & 0xFF
        payload[14] = 0xAA
        payload[15] = 0x55
        return bytes(payload)

    def to_wireless_payload(self) -> bytes:
        """生成 2.4G 模式的 32 字节 Output 载荷（不含 report ID）。"""
        self.validate()
        payload = bytearray(WIRELESS_FRAME_LEN)
        payload[0] = 0x05
        payload[1] = 0x10
        payload[2] = 0x00
        payload[3] = self.mode & 0xFF
        payload[4] = self.red & 0xFF
        payload[5] = self.green & 0xFF
        payload[6] = self.blue & 0xFF
        payload[11] = self.colorful & 0xFF
        payload[12] = self.brightness & 0xFF
        payload[13] = self.speed & 0xFF
        payload[14] = self.direction & 0xFF
        payload[17] = 0xAA
        payload[18] = 0x55
        payload[31] = sum(payload[:31]) & 0xFF
        return bytes(payload)

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "mode_name": mode_name(self.mode),
            "color": format_rgb(self.red, self.green, self.blue),
            "rgb": [self.red, self.green, self.blue],
            "colorful": self.colorful,
            "brightness": self.brightness,
            "speed": self.speed,
            "direction": self.direction,
        }


def default_effect() -> LightEffect:
    """默认灯效：静态恒亮、红色、亮度 5、速度 3、方向 0、多彩关闭。"""
    return LightEffect()


# --------------------------------------------------------------------------
# 按键布局（来自官方 rgb-keyboard.xml，共 144 条记录，有效索引 1..124）
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class KeyInfo:
    """键盘上的一个可发光按键及其在 144 条逐键记录里的编号。"""

    name: str
    index: int
    x: float
    y: float
    width: float
    height: float


KEYS: tuple[KeyInfo, ...] = (
    KeyInfo("Esc", 1, 12, 31, 30, 30),
    KeyInfo("F1", 2, 82, 31, 30, 30),
    KeyInfo("F2", 3, 116, 31, 30, 30),
    KeyInfo("F3", 4, 151, 31, 30, 30),
    KeyInfo("F4", 5, 185, 31, 30, 30),
    KeyInfo("F5", 6, 237, 31, 30, 30),
    KeyInfo("F6", 7, 272, 31, 30, 30),
    KeyInfo("F7", 8, 306, 31, 30, 30),
    KeyInfo("F8", 9, 340, 31, 30, 30),
    KeyInfo("F9", 10, 393, 31, 30, 30),
    KeyInfo("F10", 11, 428, 31, 30, 30),
    KeyInfo("F11", 12, 463, 31, 30, 30),
    KeyInfo("F12", 13, 497, 31, 30, 30),
    KeyInfo("VOLINC", 14, 757, 31, 30, 30),
    KeyInfo("VOLDEC", 15, 723, 31, 30, 30),
    KeyInfo("MUTE", 16, 689, 31, 30, 30),
    KeyInfo("~`", 19, 12, 77, 30, 30),
    KeyInfo("!1", 20, 47, 77, 30, 30),
    KeyInfo("@2", 21, 82, 77, 30, 30),
    KeyInfo("#3", 22, 116, 77, 30, 30),
    KeyInfo("$4", 23, 151, 77, 30, 30),
    KeyInfo("%5", 24, 185, 77, 30, 30),
    KeyInfo("^6", 25, 220, 77, 30, 30),
    KeyInfo("&7", 26, 254, 77, 30, 30),
    KeyInfo("*8", 27, 288, 77, 30, 30),
    KeyInfo("(9", 28, 322, 77, 30, 30),
    KeyInfo(")0", 29, 357, 77, 30, 30),
    KeyInfo("_-", 30, 393, 77, 30, 30),
    KeyInfo("+=", 31, 428, 77, 30, 30),
    KeyInfo("Num", 32, 654, 77, 30, 30),
    KeyInfo("//", 33, 689, 77, 30, 30),
    KeyInfo("*", 34, 723, 77, 30, 30),
    KeyInfo("VOLDEC", 36, 741, 17, 12, 12),
    KeyInfo("Tab", 37, 12, 112, 49, 30),
    KeyInfo("Q", 38, 65, 112, 30, 30),
    KeyInfo("W", 39, 100, 112, 30, 30),
    KeyInfo("E", 40, 135, 112, 30, 30),
    KeyInfo("R", 41, 169, 112, 30, 30),
    KeyInfo("T", 42, 204, 112, 30, 30),
    KeyInfo("Y", 43, 239, 112, 30, 30),
    KeyInfo("U", 44, 274, 112, 30, 30),
    KeyInfo("I", 45, 308, 112, 30, 30),
    KeyInfo("O", 46, 342, 112, 30, 30),
    KeyInfo("P", 47, 377, 112, 30, 30),
    KeyInfo("{[", 48, 411, 112, 30, 30),
    KeyInfo("}}", 49, 446, 112, 30, 30),
    KeyInfo("7", 50, 654, 112, 30, 30),
    KeyInfo("8", 51, 689, 112, 30, 30),
    KeyInfo("9", 52, 723, 112, 30, 30),
    KeyInfo("CapsLock", 55, 12, 146, 57, 30),
    KeyInfo("A", 56, 74, 146, 30, 30),
    KeyInfo("S", 57, 108, 146, 30, 30),
    KeyInfo("D", 58, 143, 146, 30, 30),
    KeyInfo("F", 59, 178, 146, 30, 30),
    KeyInfo("G", 60, 212, 146, 30, 30),
    KeyInfo("H", 61, 246, 146, 30, 30),
    KeyInfo("J", 62, 281, 146, 30, 30),
    KeyInfo("K", 63, 315, 146, 30, 30),
    KeyInfo("L", 64, 349, 146, 30, 30),
    KeyInfo(":;", 65, 384, 146, 30, 30),
    KeyInfo("\"'", 66, 419, 146, 30, 30),
    KeyInfo("|\\", 67, 480, 112, 47, 30),
    KeyInfo("4", 68, 654, 146, 30, 30),
    KeyInfo("5", 69, 689, 146, 30, 30),
    KeyInfo("6", 70, 723, 146, 30, 30),
    KeyInfo("G1", 71, 621, 150, 23, 23),
    KeyInfo("Shift_L", 73, 12, 181, 75, 30),
    KeyInfo("Z", 74, 91, 181, 30, 30),
    KeyInfo("X", 75, 125, 181, 30, 30),
    KeyInfo("C", 76, 160, 181, 30, 30),
    KeyInfo("V", 77, 195, 181, 30, 30),
    KeyInfo("B", 78, 229, 181, 30, 30),
    KeyInfo("N", 79, 263, 181, 30, 30),
    KeyInfo("M", 80, 298, 181, 30, 30),
    KeyInfo(",<", 81, 332, 181, 30, 30),
    KeyInfo(".>", 82, 366, 181, 30, 30),
    KeyInfo("/?", 83, 401, 181, 30, 30),
    KeyInfo("Shift_R", 84, 436, 181, 91, 30),
    KeyInfo("Enter", 85, 454, 146, 73, 30),
    KeyInfo("1", 86, 654, 181, 30, 30),
    KeyInfo("2", 87, 689, 181, 30, 30),
    KeyInfo("3", 88, 723, 181, 30, 30),
    KeyInfo("MUTE", 89, 758, 17, 12, 12),
    KeyInfo("Ctrl_L", 91, 12, 215, 40, 30),
    KeyInfo("Win_L", 92, 55, 215, 40, 30),
    KeyInfo("Alt_L", 93, 99, 215, 40, 30),
    KeyInfo("Space", 94, 142, 215, 215, 30),
    KeyInfo("Alt_R", 95, 359, 215, 40, 30),
    KeyInfo("Fn", 96, 402, 215, 40, 30),
    KeyInfo("APP", 97, 445, 215, 40, 30),
    KeyInfo("Ctrl_R", 98, 487, 215, 40, 30),
    KeyInfo("←", 99, 541, 215, 30, 30),
    KeyInfo("↓", 100, 575, 215, 30, 30),
    KeyInfo("↑", 101, 575, 181, 30, 30),
    KeyInfo("→", 102, 611, 215, 30, 30),
    KeyInfo("Backspace", 103, 463, 77, 64, 30),
    KeyInfo("0", 104, 654, 215, 65, 30),
    KeyInfo(".", 105, 723, 215, 30, 30),
    KeyInfo("Enter", 106, 757, 181, 30, 64),
    KeyInfo("CALC", 109, 654, 31, 30, 30),
    KeyInfo("PRINT", 112, 541, 31, 30, 30),
    KeyInfo("SCROOL", 113, 575, 31, 30, 30),
    KeyInfo("pause", 115, 611, 31, 30, 30),
    KeyInfo("Insert", 116, 541, 77, 30, 30),
    KeyInfo("Home", 117, 575, 77, 30, 30),
    KeyInfo("PgUp", 118, 611, 77, 30, 30),
    KeyInfo("Del", 119, 541, 112, 30, 30),
    KeyInfo("End", 120, 575, 112, 30, 30),
    KeyInfo("PgDn", 121, 611, 112, 30, 30),
    KeyInfo("-", 122, 757, 77, 30, 30),
    KeyInfo("+", 123, 757, 112, 30, 64),
    KeyInfo("VOLINC", 124, 776, 17, 12, 12),
)

KEY_ALIASES: dict[str, int] = {
    "esc": 1,
    "escape": 1,
    "space": 94,
    "spacebar": 94,
    "backspace": 103,
    "bksp": 103,
    "enter": 85,
    "return": 85,
    "numpadenter": 106,
    "numpad_enter": 106,
    "left": 99,
    "down": 100,
    "up": 101,
    "right": 102,
    "ctrl": 91,
    "control": 91,
    "lctrl": 91,
    "ctrl_l": 91,
    "rctrl": 98,
    "ctrl_r": 98,
    "shift": 73,
    "lshift": 73,
    "shift_l": 73,
    "rshift": 84,
    "shift_r": 84,
    "alt": 93,
    "lalt": 93,
    "alt_l": 93,
    "ralt": 95,
    "alt_r": 95,
    "win": 92,
    "win_l": 92,
    "super": 92,
    "meta": 92,
    "cmd": 92,
    "gui": 92,
    "fn": 96,
    "app": 97,
    "menu": 97,
    "caps": 55,
    "capslock": 55,
    "tab": 37,
    "volinc": 14,
    "volume_up": 14,
    "vol_up": 14,
    "vol+": 14,
    "voldec": 15,
    "volume_down": 15,
    "vol_down": 15,
    "vol-": 15,
    "mute": 16,
    "ins": 116,
    "insert": 116,
    "del": 119,
    "delete": 119,
    "pgup": 118,
    "pageup": 118,
    "pgdn": 121,
    "pagedown": 121,
    "home": 117,
    "end": 120,
    "print": 112,
    "printscreen": 112,
    "prtsc": 112,
    "scroll": 113,
    "scrool": 113,
    "scroll_lock": 113,
    "pause": 115,
    "calc": 109,
    "calculator": 109,
    "num": 32,
    "numlock": 32,
    "~": 19,
    "`": 19,
    "~`": 19,
    "plus": 123,
    "+": 123,
    "minus": 122,
    "-": 122,
    "g1": 71,
}

_KEY_BY_NAME: dict[str, KeyInfo] = {}
for _key in KEYS:
    _KEY_BY_NAME.setdefault(_key.name.lower(), _key)
_KEY_BY_INDEX: dict[int, KeyInfo] = {}
for _key in KEYS:
    _KEY_BY_INDEX.setdefault(_key.index, _key)


def key_name(index: int) -> str:
    """返回逐键记录编号对应的按键名，没有对应按键时返回 ``LED N``。"""
    info = _KEY_BY_INDEX.get(int(index))
    return info.name if info else "LED %d" % int(index)


def resolve_key(text) -> int:
    """把按键名或 ``#编号`` 解析成逐键记录编号 0..143。

    按键名不区分大小写；纯数字先按按键名匹配（如 ``1`` 是小键盘 1），
    要直接指定记录编号请写 ``#34``。
    """
    if isinstance(text, int) and not isinstance(text, bool):
        if 0 <= text < PER_KEY_RECORD_COUNT:
            return text
        raise ValueError("逐键记录编号必须在 0..%d 之间：%d" % (PER_KEY_RECORD_COUNT - 1, text))
    raw = str(text).strip()
    if not raw:
        raise ValueError("按键名不能为空")
    lowered = raw.lower()
    if raw.startswith("#") or lowered.startswith("led"):
        number_text = raw[1:] if raw.startswith("#") else raw[3:]
        try:
            number = int(number_text, 0)
        except ValueError:
            raise ValueError(
                "按键编号格式应为 #0..#%d：%r" % (PER_KEY_RECORD_COUNT - 1, raw)
            ) from None
        if 0 <= number < PER_KEY_RECORD_COUNT:
            return number
        raise ValueError("逐键记录编号必须在 0..%d 之间：%d" % (PER_KEY_RECORD_COUNT - 1, number))
    alias = KEY_ALIASES.get(lowered)
    if alias is not None:
        return alias
    info = _KEY_BY_NAME.get(lowered)
    if info is not None:
        return info.index
    if raw.isdigit():
        number = int(raw, 10)
        if 0 <= number < PER_KEY_RECORD_COUNT:
            return number
    raise ValueError("未知按键：%r（可用按键名或 #0..#%d）" % (raw, PER_KEY_RECORD_COUNT - 1))


# --------------------------------------------------------------------------
# 逐键颜色数据
# --------------------------------------------------------------------------


def normalize_key_colors(colors) -> list[Rgb]:
    """把映射或序列整理成 144 项颜色表，未提供的记录填黑色。"""
    table = [Rgb(0, 0, 0) for _ in range(PER_KEY_RECORD_COUNT)]
    if isinstance(colors, Mapping):
        items = colors.items()
    else:
        seq = list(colors)
        if len(seq) > PER_KEY_RECORD_COUNT:
            raise ValueError("逐键颜色表最多 %d 项，收到 %d 项" % (PER_KEY_RECORD_COUNT, len(seq)))
        items = enumerate(seq)
    for index, value in items:
        try:
            idx = int(index)
        except (TypeError, ValueError):
            raise ValueError("逐键记录编号不是整数：%r" % (index,)) from None
        if not 0 <= idx < PER_KEY_RECORD_COUNT:
            raise ValueError("逐键记录编号必须在 0..%d 之间：%d" % (PER_KEY_RECORD_COUNT - 1, idx))
        rgb = parse_color(value) if not isinstance(value, Rgb) else value
        _validate_rgb(rgb)
        table[idx] = rgb
    return table


def apply_key_updates(colors, updates: Mapping) -> list[Rgb]:
    """在已有 144 项颜色表上应用 ``{记录编号: 颜色}`` 修改。"""
    table = normalize_key_colors(colors)
    for index, value in updates.items():
        try:
            idx = int(index)
        except (TypeError, ValueError):
            raise ValueError("逐键记录编号不是整数：%r" % (index,)) from None
        if not 0 <= idx < PER_KEY_RECORD_COUNT:
            raise ValueError("逐键记录编号必须在 0..%d 之间：%d" % (PER_KEY_RECORD_COUNT - 1, idx))
        rgb = parse_color(value) if not isinstance(value, Rgb) else value
        _validate_rgb(rgb)
        table[idx] = rgb
    return table


def build_per_key_payload(colors) -> bytes:
    """生成 576 字节逐键数据，144 条记录，最后两字节固定 AA 55。"""
    table = normalize_key_colors(colors)
    payload = bytearray(PER_KEY_PAYLOAD_LEN)
    for index in range(PER_KEY_RECORD_COUNT):
        offset = index * PER_KEY_RECORD_SIZE
        payload[offset] = index & 0xFF
        red, green, blue = table[index]
        payload[offset + 1] = red & 0xFF
        payload[offset + 2] = green & 0xFF
        payload[offset + 3] = blue & 0xFF
    payload[574] = PER_KEY_MAGIC[0]
    payload[575] = PER_KEY_MAGIC[1]
    return bytes(payload)


def default_key_colors_path() -> str:
    """逐键颜色本地保存路径，遵循 XDG_CONFIG_HOME。"""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "ganss-open-driver", "per-key-colors.json")


def load_key_colors(path: str | None = None) -> list[Rgb]:
    """读取本机保存的逐键颜色表，文件不存在时返回全黑表。"""
    path = path or default_key_colors_path()
    colors = [Rgb(0, 0, 0) for _ in range(PER_KEY_RECORD_COUNT)]
    if not os.path.exists(path):
        return colors
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ValueError("无法读取逐键颜色文件 %s：%s" % (path, exc)) from exc
    entries = data.get("colors", {}) if isinstance(data, dict) else {}
    if not isinstance(entries, dict):
        raise ValueError("逐键颜色文件格式错误：%s" % path)
    for key, value in entries.items():
        try:
            index = int(key)
        except (TypeError, ValueError):
            raise ValueError("逐键颜色文件里的按键编号无效：%r" % (key,)) from None
        if not 0 <= index < PER_KEY_RECORD_COUNT:
            raise ValueError("逐键颜色文件里的按键编号超出范围：%d" % index)
        colors[index] = parse_color(str(value))
    return colors


def save_key_colors(colors, path: str | None = None) -> str:
    """把逐键颜色表保存为 JSON，返回实际写入的路径。"""
    table = normalize_key_colors(colors)
    path = path or default_key_colors_path()
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    data = {
        "format": 1,
        "colors": {
            str(index): format_rgb(*color)
            for index, color in enumerate(table)
            if color != (0, 0, 0)
        },
    }
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(temp_path, path)
    return path


# --------------------------------------------------------------------------
# 接口识别（与驱动一致）
# --------------------------------------------------------------------------


def is_usb_lighting_interface(dev) -> bool:
    """判断一个 HID 接口是不是 USB 有线的 64 字节 Feature 灯光接口。"""
    feature_len = int(getattr(dev, "report_feat", 0))
    usage_page = int(getattr(dev, "usage_page", 0))
    product = str(getattr(dev, "product", "")).lower()
    return feature_len >= USB_FEATURE_LEN and (usage_page == USB_USAGE_PAGE or "sonix" in product)


def is_wireless_lighting_interface(dev) -> bool:
    """判断一个 HID 接口是不是 2.4G 的 32 字节 Output 灯光接口。"""
    output_len = int(getattr(dev, "report_out", 0))
    usage_page = int(getattr(dev, "usage_page", 0))
    product = str(getattr(dev, "product", "")).lower()
    return output_len == WIRELESS_FRAME_LEN and (
        usage_page == WIRELESS_USAGE_PAGE or "2.4g" in product
    )


# --------------------------------------------------------------------------
# 报文收发
# --------------------------------------------------------------------------


def _send_control(
    channel: FeatureChannel,
    opcode: int,
    params: bytes = b"",
    *,
    readback: bool = True,
    delay: float = 0.02,
) -> bytes:
    """发送一条 0x04 控制命令，需要时读回 64 字节回执。"""
    payload = protocol.make_payload(opcode, params)
    channel.send_payload(payload)
    if not readback:
        return b""
    if delay:
        time.sleep(delay)
    return channel.get_payload()


def _send_feature_payload(
    channel: FeatureChannel,
    payload: bytes,
    *,
    readback: bool = True,
    delay: float = 0.02,
) -> bytes:
    """发送一条不带 0x04 头的 64 字节 Feature 数据包。"""
    channel.send_payload(bytes(payload))
    if not readback:
        return b""
    if delay:
        time.sleep(delay)
    return channel.get_payload()


def send_light_usb(channel: FeatureChannel, effect: LightEffect, *, delay: float = 0.02) -> None:
    """通过 USB 有线 Feature 接口下发灯效。

    ``channel`` 必须是 usage_page=0xFF13 的 64 字节 Feature 通道。命令回执
    的状态字节驱动自己也不校验，这里同样只要求收发本身成功。
    """
    effect.validate()
    _send_control(channel, 0x18, delay=delay)
    _send_control(channel, 0x13, b"\x00" * 6 + b"\x01", delay=delay)
    _send_feature_payload(channel, effect.to_usb_payload(), delay=delay)
    _send_control(channel, 0x02, delay=delay)
    _send_control(channel, 0xF0, readback=False, delay=delay)


def send_light_wireless(channel: RawChannel, effect: LightEffect, *, delay: float = 0.01) -> None:
    """通过 2.4G 的 32 字节 Output 接口下发灯效，不需要回执。"""
    effect.validate()
    channel.write(effect.to_wireless_payload())
    if delay:
        time.sleep(delay)


def apply_per_key_usb(channel: FeatureChannel, colors, *, delay: float = 0.02) -> bytes:
    """通过 USB 有线写入逐键 RGB 颜色，返回实际下发的 576 字节数据。

    流程会先把灯效切到实时灯光模式 0x80，再写 9 个 64 字节数据包。
    键盘不支持 2.4G 逐键写入，调用方需要先确认走的是 USB 接口。
    """
    payload = build_per_key_payload(colors)
    _send_control(channel, 0x18, delay=delay)
    _send_control(channel, 0x13, b"\x00" * 6 + b"\x01", delay=delay)
    realtime = bytearray(LIGHT_PAYLOAD_LEN)
    realtime[0] = 0x80
    realtime[5] = 0x05
    realtime[9] = 0xAA
    realtime[10] = 0x55
    _send_feature_payload(channel, realtime, readback=False, delay=delay)
    _send_control(channel, 0x02, delay=delay)
    _send_control(channel, 0xF0, delay=delay)
    _send_control(channel, 0x18, delay=delay)
    _send_control(channel, 0x23, b"\x00" * 6 + b"\x09", delay=delay)
    for index in range(PER_KEY_CHUNK_COUNT):
        start = index * PER_KEY_CHUNK_SIZE
        chunk = payload[start : start + PER_KEY_CHUNK_SIZE]
        _send_feature_payload(channel, chunk, readback=False, delay=delay)
    _send_control(channel, 0x02, delay=delay)
    return payload


def clear_per_key_usb(channel: FeatureChannel, *, delay: float = 0.02) -> None:
    """通过 USB 有线清空键盘里的逐键灯光数据。"""
    _send_control(channel, 0x19, delay=delay)
    _send_control(channel, 0x15, b"\x00" * 6 + b"\x08", delay=delay)
    zero = bytes(LIGHT_PAYLOAD_LEN)
    for _ in range(PER_KEY_CLEAR_CHUNK_COUNT):
        _send_feature_payload(channel, zero, readback=False, delay=delay)
    _send_control(channel, 0x02, delay=delay)
