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
from typing import Callable, NamedTuple

from . import hid, images, lighting, profiles, protocol
from .hid import DeviceInfo, HidError
from .protocol import BULK_OUTPUT_LEN, CTRL_FEATURE_LEN, STREAM_LEN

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
    profile: profiles.DeviceProfile | None = None


class ScreenTarget(NamedTuple):
    """一次上传要用的通道与型号。"""

    mode: str  # "usb" / "2.4g"
    ctrl: DeviceInfo  # 控制（有线）或流式（2.4G）通道
    bulk: DeviceInfo | None  # 有线批量通道；2.4G 时为 None
    profile: profiles.DeviceProfile


def resolve_profile(key: str | None) -> profiles.DeviceProfile:
    """把 ``--profile`` 的字符串解析成型号；None/空则用默认型号。

    支持内置型号名（如 ``GS3108T-PRO``）、别名，以及
    ``@my-keyboard.json`` 形式的自定义型号文件。
    """
    if not key:
        return profiles.default_profile()
    return profiles.load_profile(key)


# --------------------------------------------------------------------------
# 设备
# --------------------------------------------------------------------------


def list_devices(only_known: bool = True) -> list[DeviceInfo]:
    devices = hid.enumerate_devices()
    if only_known:
        known = profiles.known_vidpids()
        devices = [d for d in devices if (d.vid, d.pid) in known]
    return devices


def device_name(dev: DeviceInfo) -> str:
    return profiles.device_name(dev.vid, dev.pid) or dev.product or ""


def _match_target(
    devices: list[DeviceInfo], mode: str
) -> tuple[str, DeviceInfo, DeviceInfo | None] | None:
    """在一组设备里按接口特征找有线 / 2.4G 通道。"""
    usb_ctrl = usb_bulk = stream = None
    for dev in devices:
        if dev.usage_page < 0xFF00:
            continue
        if dev.report_feat >= CTRL_FEATURE_LEN and usb_ctrl is None:
            usb_ctrl = dev
        if dev.report_out >= BULK_OUTPUT_LEN and usb_bulk is None:
            usb_bulk = dev
        if dev.report_in == STREAM_LEN and dev.report_out == STREAM_LEN and stream is None:
            stream = dev

    if mode in ("auto", "usb") and usb_ctrl and usb_bulk:
        return "usb", usb_ctrl, usb_bulk
    if mode in ("auto", "2.4g") and stream:
        return "2.4g", stream, None
    return None


def find_screen_target(
    mode: str = "auto", profile: profiles.DeviceProfile | None = None, allow_unknown: bool = True
) -> ScreenTarget:
    """找到屏幕上传通道，并确定这次上传使用的型号。

    ``profile`` 指定型号时只在它的 VID/PID 里找；否则优先在所有已知型号的
    VID/PID 里找，再按接口特征挑通道。若已知设备没有可用通道
    （``allow_unknown`` 为真），则退回到按 HID 接口特征匹配任意厂商接口——
    这样同一套方案、尚未登记的新型号也能用。
    """
    if mode not in ("auto", "usb", "2.4g"):
        raise ValueError("mode 必须是 auto / usb / 2.4g")

    all_devices = hid.enumerate_devices()
    if profile is not None:
        candidates = [d for d in all_devices if profile.matches(d)]
    else:
        known = profiles.known_vidpids()
        candidates = [d for d in all_devices if (d.vid, d.pid) in known]

    matched = _match_target(candidates, mode)
    if matched is None and profile is None and allow_unknown:
        matched = _match_target([d for d in all_devices if d.usage_page >= 0xFF00], mode)

    if matched is not None:
        kind, ctrl, bulk = matched
        chosen = profile
        if chosen is None:
            chosen = profiles.for_device(ctrl)
            if chosen is None and bulk is not None:
                chosen = profiles.for_device(bulk)
        return ScreenTarget(kind, ctrl, bulk, chosen or profiles.default_profile())

    hint = ""
    if profile is not None:
        hint = "\n指定型号：%s（%s）" % (profile.key, profile.screen_text())
    if mode == "usb":
        raise DeviceNotFound(
            "没有找到有线模式的上传通道。\n"
            "请把键盘切换到有线/USB 模式（USB 线直连），确认出现\n"
            "  Feature=64 字节的控制接口 + Output=4096 字节的批量接口。" + hint
        )
    if mode == "2.4g":
        raise DeviceNotFound(
            "没有找到 2.4G 上传通道。\n请确认 2.4G 接收器已连接，且键盘处于 2.4G 模式。" + hint
        )
    raise DeviceNotFound(
        "没有找到可用的屏幕上传通道。\n"
        "有线模式需要 Feature=64 字节控制接口 + Output=4096 字节批量接口；\n"
        "2.4G 模式需要 32/32 字节厂商接口。\n"
        "可运行 `ganss-open-driver.py list --all` 查看当前接口。" + hint
    )


def pick_device(
    interface: int | None = None,
    path: str | None = None,
    profile: profiles.DeviceProfile | None = None,
) -> DeviceInfo:
    """按接口号或设备路径选择一个 HID 接口。

    同一个接口号可能同时出现在有线控制接口和 2.4G 接口上，因此匹配到多个
    设备时会报错并列出候选，而不是随便选一个。指定 ``profile`` 时只在其
    VID/PID 里选（自定义型号也能用）。
    """
    devices = list_devices(only_known=profile is None)
    if profile is not None:
        devices = [d for d in devices if profile.matches(d)]
    if path is not None:
        devices = [d for d in devices if d.path == path]
    if interface is not None:
        devices = [d for d in devices if d.interface == interface]
    if not devices:
        raise DeviceNotFound("没有找到设备。")
    if len(devices) > 1:
        raise DeviceNotFound(
            "匹配到多个接口，请用 path 指定：\n"
            + "\n".join(
                "  if=%-2d usage=%04x:%-4x %s" % (d.interface, d.usage_page, d.usage, d.path)
                for d in devices
            )
        )
    return devices[0]


# --------------------------------------------------------------------------
# 命令
# --------------------------------------------------------------------------


def probe(dev: DeviceInfo, opcode: int = 0x18, timeout: float = 1.0):
    """发送只读命令并返回 ``(ok, request, response)``。"""
    with hid.open_feature(dev.path) as ch:
        return hid.send_command(ch, opcode, timeout=timeout)


def send_command(
    dev: DeviceInfo, opcode: int, params: bytes | str = b"", retries: int = 3, timeout: float = 1.0
):
    with hid.open_feature(dev.path) as ch:
        return hid.send_command(ch, opcode, params, retries=retries, timeout=timeout)


# --------------------------------------------------------------------------
# 屏幕上传
# --------------------------------------------------------------------------


def build_payload_from_image(
    image_path: str,
    delay: int | None = None,
    max_frames: int | None = None,
    stretch: bool = False,
    profile: profiles.DeviceProfile | None = None,
) -> tuple[bytes, int, list[int]]:
    """读取图片并生成屏幕缓冲区，返回 ``(数据, 帧数, 延迟列表)``。

    ``profile`` 决定屏幕尺寸与帧数上限（见 :mod:`ganss_open_driver.profiles`）。
    ``max_frames`` 会覆盖 profile 里的上限。
    """
    if profile is None:
        profile = profiles.default_profile()
    if max_frames is None:
        max_frames = profile.max_frames

    frames = images.load_frames(
        image_path, stretch=stretch, width=profile.screen_width, height=profile.screen_height
    )
    if delay is not None:
        delays = [max(1, int(delay))] * len(frames)
    else:
        delays = [max(1, f.delay_ms) for f in frames]
    if len(frames) > max_frames:
        frames = frames[:max_frames]
        delays = delays[:max_frames]
    data, n = protocol.build_screen_buffer(
        [f.rgb for f in frames], delays, profile=profile, max_frames=max_frames
    )
    return data, n, delays[:n]


def upload_screen(
    image_path: str,
    mode: str = "auto",
    slot: int = 1,
    delay: int | None = None,
    max_frames: int | None = None,
    stretch: bool = False,
    verify: bool = True,
    progress: ProgressFn | None = None,
    save: str | None = None,
    profile: profiles.DeviceProfile | None = None,
) -> UploadResult:
    """把图片上传到键盘屏幕。

    先找设备以确定型号，再按该型号的屏幕尺寸和帧数上限打包，避免“按默认
    型号打包、却上传到另一个型号”的错位。``progress(stage, done, total)``
    会在准备、每个数据块/包、结束时调用。
    """
    if not 1 <= slot <= 255:
        raise ValueError("槽位必须在 1..255 之间")

    target = find_screen_target(mode, profile=profile)
    data, frames, delays = build_payload_from_image(
        image_path, delay=delay, max_frames=max_frames, stretch=stretch, profile=target.profile
    )
    return _upload_to_target(
        target, data, frames, delays, slot=slot, verify=verify, progress=progress, save=save
    )


def upload_buffer(
    data: bytes,
    frames: int,
    delays: list[int],
    mode: str = "auto",
    slot: int = 1,
    verify: bool = True,
    progress: ProgressFn | None = None,
    save: str | None = None,
    profile: profiles.DeviceProfile | None = None,
    target: ScreenTarget | None = None,
) -> UploadResult:
    """上传已经打包好的屏幕缓冲区。

    ``data`` / ``frames`` / ``delays`` 通常来自 :func:`build_payload_from_image`，
    这样可以避免界面层为了预览而重复解码图片。``profile`` 或 ``target``
    用于校验缓冲区与型号匹配；都不传时会自动找设备并采用检测到的型号。
    """
    if not 1 <= slot <= 255:
        raise ValueError("槽位必须在 1..255 之间")
    if not data:
        raise ValueError("缓冲区为空")
    if frames < 1:
        raise ValueError("帧数必须大于 0")

    if target is None:
        target = find_screen_target(mode, profile=profile)
    elif profile is not None and target.profile != profile:
        raise ValueError(
            "传入的 target 型号（%s）与 profile（%s）不一致" % (target.profile.key, profile.key)
        )

    protocol.validate_screen_buffer(data, frames, target.profile)

    if save:
        with open(save, "wb") as fh:
            fh.write(data)

    return _upload_to_target(
        target, data, frames, delays, slot=slot, verify=verify, progress=progress, save=None
    )


def _upload_to_target(
    target: ScreenTarget,
    data: bytes,
    frames: int,
    delays: list[int],
    *,
    slot: int,
    verify: bool,
    progress: ProgressFn | None,
    save: str | None,
) -> UploadResult:
    """把已经校验过的缓冲区发到 ``target`` 指定的通道。"""
    if save:
        with open(save, "wb") as fh:
            fh.write(data)

    started = time.monotonic()
    if target.mode == "usb":
        if target.bulk is None:
            raise UploadError("有线模式缺少批量通道")
        units = protocol.usb_block_count(len(data))
        unit_name = "块"
        _upload_usb(target.ctrl, target.bulk, data, slot, progress)
    else:
        units = protocol.stream_packet_count(len(data))
        unit_name = "包"
        _upload_stream(target.ctrl, data, slot, progress, verify=verify)

    return UploadResult(
        mode=target.mode,
        frames=frames,
        delays=delays,
        data_len=len(data),
        slot=slot,
        seconds=time.monotonic() - started,
        units=units,
        unit_name=unit_name,
        data=data,
        ctrl=target.ctrl,
        bulk=target.bulk,
        profile=target.profile,
    )


def _report(text: str, done: int, total: int, progress: ProgressFn | None):
    if progress:
        progress(text, done, total)


def _upload_usb(
    ctrl: DeviceInfo, bulk: DeviceInfo, data: bytes, slot: int, progress: ProgressFn | None
) -> None:
    blocks = protocol.usb_block_count(len(data))
    params = protocol.usb_upload_params(slot, blocks)

    _report("准备", 0, blocks, progress)
    with hid.open_feature(ctrl.path) as ch:
        ok, _, resp = hid.send_command(ch, 0x18)
        if not ok:
            raise UploadError("设备拒绝准备命令 04 18：%s" % protocol.describe_response(resp))
        ok, _, resp = hid.send_command(ch, 0x72, params)
        if not ok:
            raise UploadError("设备拒绝上传参数 04 72：%s" % protocol.describe_response(resp))
        time.sleep(0.02)

    padded = protocol.pad_usb_data(data)
    with hid.open_raw(bulk.path, input_len=bulk.report_in + 1) as raw:
        for i in range(blocks):
            raw.write(padded[i * protocol.USB_CHUNK : (i + 1) * protocol.USB_CHUNK])
            raw.read(protocol.USB_CHUNK, 300)
            _report("上传", i + 1, blocks, progress)

    with hid.open_feature(ctrl.path) as ch:
        ok, _, resp = hid.send_command(ch, 0x02)
        if not ok:
            raise UploadError("设备拒绝结束命令 04 02：%s" % protocol.describe_response(resp))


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


def _upload_stream(
    dev: DeviceInfo, data: bytes, slot: int, progress: ProgressFn | None, verify: bool = True
) -> None:
    count = protocol.stream_packet_count(len(data))
    with hid.open_raw(dev.path, input_len=dev.report_in + 1) as raw:
        header = protocol.stream_header(slot, count)
        _stream_send(raw, header, "头部", verify)
        for idx in range(count):
            chunk = data[idx * protocol.STREAM_PACKET : (idx + 1) * protocol.STREAM_PACKET]
            pkt = protocol.stream_data_packet(idx, chunk)
            _stream_send(raw, pkt, "数据 %d/%d" % (idx + 1, count), verify)
            time.sleep(0.002)
            _report("上传", idx + 1, count, progress)


# --------------------------------------------------------------------------
# 键盘灯光（官方 DeviceDriver.exe 旧版协议，只支持写入）
# --------------------------------------------------------------------------


class LightingTarget(NamedTuple):
    """一次灯光操作要用的接口与型号。"""

    mode: str  # "usb" / "2.4g"
    dev: DeviceInfo
    profile: profiles.DeviceProfile


def find_lighting_target(
    mode: str = "auto",
    profile: profiles.DeviceProfile | None = None,
) -> LightingTarget:
    """找到键盘灯光接口。

    接口识别规则与官方驱动一致：

    * USB 有线：64 字节 Feature，usage_page=0xFF13 或产品名含 SONiX
    * 2.4G：32 字节 Output，usage_page=0xFF60 或产品名含 2.4G

    ``auto`` 时优先 USB，找不到再用 2.4G。旧版灯光协议没有读取命令，
    所以这里不再发送探测包，只根据接口描述判断。
    """
    if mode not in ("auto", "usb", "2.4g"):
        raise ValueError("mode 必须是 auto / usb / 2.4g")

    all_devices = hid.enumerate_devices()
    if profile is not None:
        candidates = [d for d in all_devices if profile.matches(d)]
    else:
        known = profiles.known_vidpids()
        candidates = [d for d in all_devices if (d.vid, d.pid) in known]

    def pick(devices: list[DeviceInfo]) -> tuple[str, DeviceInfo] | None:
        usb = next((d for d in devices if lighting.is_usb_lighting_interface(d)), None)
        wireless = next((d for d in devices if lighting.is_wireless_lighting_interface(d)), None)
        if mode in ("auto", "usb") and usb is not None:
            return "usb", usb
        if mode in ("auto", "2.4g") and wireless is not None:
            return "2.4g", wireless
        return None

    matched = pick(candidates)
    if matched is None and profile is None:
        matched = pick([d for d in all_devices if d.usage_page >= 0xFF00])

    if matched is not None:
        kind, dev = matched
        chosen = profile or profiles.for_device(dev) or profiles.default_profile()
        return LightingTarget(kind, dev, chosen)

    hint = ""
    if profile is not None:
        hint = "\n指定型号：%s（%s）" % (profile.key, profile.screen_text())
    if mode == "usb":
        raise DeviceNotFound(
            "没有找到 USB 有线灯光接口。\n"
            "请插上 USB 线并把键盘切到有线模式，确认出现 Feature=64 字节、\n"
            "usage_page=0xFF13（或产品名含 SONiX）的接口。" + hint
        )
    if mode == "2.4g":
        raise DeviceNotFound(
            "没有找到 2.4G 灯光接口。\n"
            "请确认 2.4G 接收器已连接、键盘处于 2.4G 模式（FN+4），并出现\n"
            "Output=32 字节、usage_page=0xFF60 的接口。" + hint
        )
    raise DeviceNotFound(
        "没有找到键盘灯光接口。\n"
        "有线模式需要 Feature=64 字节、usage_page=0xFF13 的接口；\n"
        "2.4G 模式需要 Output=32 字节、usage_page=0xFF60 的接口。\n"
        "可运行 `ganss-open-driver.py list --all` 查看当前接口。" + hint
    )


def set_light(
    effect: lighting.LightEffect,
    *,
    mode: str = "auto",
    profile: profiles.DeviceProfile | None = None,
    target: LightingTarget | None = None,
) -> lighting.LightEffect:
    """把一条完整的灯效设置写到键盘，返回写入的设置。

    这是灯光功能最底层的写接口：USB 走 64 字节 Feature 命令序列，
    2.4G 走 32 字节 Output 帧。键盘没有读取命令，所以不会返回键盘里
    原有的设置，调用方需要自己准备完整的 ``effect``。
    """
    target = target or find_lighting_target(mode, profile)
    effect.validate(target.profile)
    if target.mode == "usb":
        with hid.open_feature(target.dev.path) as ch:
            lighting.send_light_usb(ch, effect)
    else:
        with hid.open_raw(target.dev.path, input_len=target.dev.report_in + 1) as raw:
            lighting.send_light_wireless(raw, effect)
    return effect


def _build_effect(
    *,
    effect_mode: int | str | None,
    color,
    colorful,
    brightness: int | None,
    speed: int | None,
    direction: int | None,
    base: lighting.LightEffect | None,
) -> lighting.LightEffect:
    """在 ``base`` 基础上合并本次要改的字段，未指定的字段保持 base 原值。"""
    if base is None:
        effect = lighting.default_effect()
    else:
        effect = lighting.LightEffect(
            mode=base.mode,
            red=base.red,
            green=base.green,
            blue=base.blue,
            colorful=base.colorful,
            brightness=base.brightness,
            speed=base.speed,
            direction=base.direction,
        )
    if effect_mode is not None:
        effect.mode = lighting.resolve_mode(effect_mode)
    if color is not None:
        red, green, blue = lighting.parse_color(color)
        effect.red, effect.green, effect.blue = red, green, blue
        if colorful is None:
            # 指定了颜色却没指定多彩开关时，默认关掉多彩让颜色能显示出来
            effect.colorful = 0
    if colorful is not None:
        effect.colorful = lighting.parse_colorful(colorful)
    if brightness is not None:
        effect.brightness = int(brightness)
    if speed is not None:
        effect.speed = int(speed)
    if direction is not None:
        effect.direction = int(direction)
    return effect


def set_led_effect(
    *,
    effect_mode: int | str | None = None,
    color=None,
    colorful=None,
    brightness: int | None = None,
    speed: int | None = None,
    direction: int | None = None,
    base: lighting.LightEffect | None = None,
    mode: str = "auto",
    profile: profiles.DeviceProfile | None = None,
    target: LightingTarget | None = None,
) -> lighting.LightEffect:
    """设置灯效，只修改传入的字段，其余字段取 ``base`` 或默认值。

    注意：键盘没有读取当前灯效的命令，``base`` 必须由调用方提供（例如
    界面上的当前状态）；不传时使用 :func:`lighting.default_effect` 的
    默认值（静态恒亮、红色、亮度 5、速度 3、方向 0、多彩关闭），不会
    保留键盘里之前设置的值。
    """
    target = target or find_lighting_target(mode, profile)
    effect = _build_effect(
        effect_mode=effect_mode,
        color=color,
        colorful=colorful,
        brightness=brightness,
        speed=speed,
        direction=direction,
        base=base,
    )
    effect.validate(target.profile)
    return set_light(effect, target=target)


def set_light_off(
    mode: str = "auto",
    profile: profiles.DeviceProfile | None = None,
    target: LightingTarget | None = None,
) -> lighting.LightEffect:
    """关闭键盘背光（灯效模式 20）。"""
    target = target or find_lighting_target(mode, profile)
    effect = lighting.default_effect()
    effect.mode = lighting.MODE_OFF
    effect.validate(target.profile)
    return set_light(effect, target=target)


def _require_usb_lighting(target: LightingTarget) -> None:
    if target.mode != "usb":
        raise lighting.LightingError(
            "逐键灯光只能通过 USB 有线写入。\n"
            "请插上 USB 线并把键盘切到有线模式（2.4G 模式不支持逐键 RGB）。"
        )


def apply_per_key_colors(
    colors,
    *,
    mode: str = "auto",
    profile: profiles.DeviceProfile | None = None,
    target: LightingTarget | None = None,
) -> list[lighting.Rgb]:
    """把 144 项逐键颜色表写到键盘（仅 USB 有线）。

    ``colors`` 可以是 ``{记录编号: 颜色}`` 映射或完整序列，未提供的记录
    按黑色处理。写入后键盘会切到实时灯光模式 0x80，按 FN+(-)/FN+(+)
    可退出回键盘自己保存的灯效。
    """
    target = target or find_lighting_target(mode, profile)
    _require_usb_lighting(target)
    table = lighting.normalize_key_colors(colors)
    with hid.open_feature(target.dev.path) as ch:
        lighting.apply_per_key_usb(ch, table)
    return table


def clear_per_key_colors(
    mode: str = "auto",
    profile: profiles.DeviceProfile | None = None,
    target: LightingTarget | None = None,
) -> None:
    """清空键盘里的逐键灯光数据（仅 USB 有线）。"""
    target = target or find_lighting_target(mode, profile)
    _require_usb_lighting(target)
    with hid.open_feature(target.dev.path) as ch:
        lighting.clear_per_key_usb(ch)


# --------------------------------------------------------------------------
# 杂项
# --------------------------------------------------------------------------


def udev_rules(group: str = "wheel") -> str:
    """按当前型号表生成 udev 规则（新增型号后无需手改规则文件）。"""
    lines = [
        "# /etc/udev/rules.d/99-ganss-open-driver.rules",
        "# GANSS 带屏键盘 / 2.4G 接收器 / Sonix SN8F2250 ISP",
        "#",
        "# 安装：",
        "#   sudo install -m 0644 99-ganss-open-driver.rules /etc/udev/rules.d/",
        "#   sudo udevadm control --reload-rules",
        "#   sudo udevadm trigger",
        "#",
        "# 规则把设备分给 %s 组并设为 0660。若你的用户不在该组，" % group,
        '# 请把 GROUP 改成自己的组；也可以改用 TAG+="uaccess"（依赖 systemd-logind）。',
        "#",
        "# 已支持型号：%s" % "、".join(p.key for p in profiles.all_profiles()),
        "",
    ]
    for vid, pid in sorted(profiles.known_vidpids()):
        lines.append(
            'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="%04x", '
            'ATTRS{idProduct}=="%04x", MODE="0660", GROUP="%s"' % (vid, pid, group)
        )
    return "\n".join(lines) + "\n"


UDEV_RULE = udev_rules()


def node_permissions(path: str) -> str:
    if not path.startswith("/dev/"):
        return ""
    try:
        st = os.stat(path)
    except OSError as exc:
        return "stat 失败: %s" % exc
    return "%04o uid=%d gid=%d 可读=%s 可写=%s" % (
        st.st_mode & 0o777,
        st.st_uid,
        st.st_gid,
        os.access(path, os.R_OK),
        os.access(path, os.W_OK),
    )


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
