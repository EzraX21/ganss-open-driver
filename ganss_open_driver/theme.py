"""读取桌面主题从壁纸提取的颜色。

桌面环境（illogical-impulse / matugen）换壁纸时会把提取出的源颜色写入
``$XDG_STATE_HOME/quickshell/user/generated/color.txt``，同时生成
``colors.json`` 调色板。本模块只读取这两个已有文件，不再重复分析壁纸，
这样桌面和键盘共用同一份颜色。
"""

from __future__ import annotations

import json
import os

from . import lighting

THEME_COLOR_RELATIVE = os.path.join("quickshell", "user", "generated", "color.txt")
THEME_PALETTE_RELATIVE = os.path.join("quickshell", "user", "generated", "colors.json")
PALETTE_KEYS = ("primary", "source_color", "tertiary")


def state_dir() -> str:
    """返回 XDG 状态目录（默认 ``~/.local/state``）。"""
    configured = os.environ.get("XDG_STATE_HOME")
    if configured:
        return configured
    return os.path.join(os.path.expanduser("~"), ".local", "state")


def default_color_file() -> str:
    """matugen 输出的共享源颜色文件路径。"""
    return os.path.join(state_dir(), THEME_COLOR_RELATIVE)


def default_palette_file() -> str:
    """matugen 输出的 Material 调色板文件路径。"""
    return os.path.join(state_dir(), THEME_PALETTE_RELATIVE)


def _read_color_file(path: str) -> lighting.Rgb:
    with open(path, encoding="utf-8") as fh:
        text = fh.read().strip()
    if not text:
        raise ValueError("主题颜色文件为空：%s" % path)
    return lighting.parse_color(text)


def _read_palette_file(path: str) -> lighting.Rgb:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("主题调色板格式错误：%s" % path)
    for key in PALETTE_KEYS:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return lighting.parse_color(value)
    raise ValueError("主题调色板里没有可用颜色（%s）：%s" % ("/".join(PALETTE_KEYS), path))


def read_theme_color(
    color_file: str | None = None,
    palette_file: str | None = None,
) -> tuple[lighting.Rgb, str]:
    """读取主题颜色，返回 ``(颜色, 来源文件)``。

    显式指定 ``color_file`` 时只读该文件；否则先读 matugen 的共享源颜色
    ``color.txt``，文件不存在或暂时为空/无效时再读 ``colors.json`` 里的
    ``primary``。两个默认文件都不可用时抛出异常。
    """
    if color_file:
        return _read_color_file(color_file), color_file

    color_path = default_color_file()
    palette_path = palette_file or default_palette_file()
    color_error: Exception | None = None
    palette_error: Exception | None = None

    if os.path.isfile(color_path):
        try:
            return _read_color_file(color_path), color_path
        except (OSError, ValueError) as exc:
            color_error = exc
    if os.path.isfile(palette_path):
        try:
            return _read_palette_file(palette_path), palette_path
        except (OSError, ValueError) as exc:
            palette_error = exc

    if color_error is not None:
        raise color_error
    if palette_error is not None:
        raise palette_error
    raise FileNotFoundError(
        "没有找到桌面主题颜色文件：%s（也未找到 %s）" % (color_path, palette_path)
    )


def build_theme_effect(
    color,
    *,
    brightness: int | None = None,
    speed: int | None = None,
    direction: int | None = None,
) -> lighting.LightEffect:
    """用主题颜色构造静态单色灯效，未指定的字段使用协议默认值。"""
    rgb = lighting.parse_color(color)
    effect = lighting.default_effect()
    effect.mode = lighting.MODE_STATIC
    effect.red, effect.green, effect.blue = rgb
    effect.colorful = 0
    if brightness is not None:
        effect.brightness = int(brightness)
    if speed is not None:
        effect.speed = int(speed)
    if direction is not None:
        effect.direction = int(direction)
    return effect
