"""命令行与交互式终端界面。

两种用法：

* ``python ganss-open-driver.py``            进入交互式菜单
* ``python ganss-open-driver.py lcd-upload …`` 使用命令行子命令

本模块只负责输入输出，真正的设备操作都在 :mod:`ganss_open_driver.api`。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__, api, hid, lighting, profiles, protocol, theme
from .api import DeviceNotFound, UploadError
from .images import ImageError

# --------------------------------------------------------------------------
# 输出辅助
# --------------------------------------------------------------------------


def _print_header() -> None:
    print("=" * 62)
    print(" GANSS 带屏键盘屏幕工具  v%s" % __version__)
    print(" 只修改 TFT 屏幕图片，不刷固件、不改原 Windows 程序")
    print("=" * 62)


def _mode_text(mode: str) -> str:
    return {"usb": "有线 / USB", "2.4g": "2.4G"}.get(mode, mode)


def _profile_choices() -> list[str]:
    return [p.key for p in profiles.all_profiles()]


def _current_mode() -> str:
    try:
        target = api.find_screen_target("auto")
        return "当前连接：%s（%s）" % (_mode_text(target.mode), target.profile.key)
    except DeviceNotFound:
        return "当前连接：未检测到可用通道"


def _progress_printer(label: str = ""):
    started = time.monotonic()
    last = [0.0]

    def cb(stage: str, done: int, total: int) -> None:
        now = time.monotonic()
        if now - last[0] < 0.05 and done < total:
            return
        last[0] = now
        elapsed = max(1e-6, now - started)
        speed = done / elapsed
        eta = (total - done) / speed if speed > 0 else 0
        pct = done * 100.0 / total if total else 100.0
        width = 28
        filled = int(width * pct / 100)
        bar = "#" * filled + "-" * (width - filled)
        sys.stdout.write(
            "\r  %s[%s] %5.1f%%  %d/%d  %.1f/s  剩余 %.0fs   "
            % (label, bar, pct, done, total, speed, eta)
        )
        sys.stdout.flush()

    def finish() -> None:
        sys.stdout.write("\n")
        sys.stdout.flush()

    return cb, finish


# --------------------------------------------------------------------------
# 命令行子命令
# --------------------------------------------------------------------------


def _resolve_arg_profile(args):
    key = getattr(args, "profile", None)
    return api.resolve_profile(key) if key else None


def cmd_list(args) -> int:
    try:
        profile = _resolve_arg_profile(args)
    except ValueError as exc:
        print(exc)
        return 1
    only_known = not getattr(args, "all", False) and profile is None
    devices = api.list_devices(only_known=only_known)
    if profile is not None:
        devices = [d for d in devices if profile.matches(d)]
    if not devices:
        if only_known:
            print("没有找到已知型号的设备。")
            print("可用 `ganss-open-driver.py list --all` 查看全部 HID 接口。")
        else:
            print("没有找到任何 HID 接口。")
        print("请确认键盘已连接，或运行 `ganss-open-driver.py udev` 查看权限规则。")
        return 1

    print(
        "%-6s %-6s %-4s %-10s %-12s %-14s %-24s %s"
        % ("VID", "PID", "IF", "USAGE", "REPORT", "PROFILE", "PRODUCT", "PATH")
    )
    print("-" * 132)
    for dev in devices:
        sizes = "I%d/O%d/F%d" % (dev.report_in, dev.report_out, dev.report_feat)
        prof = profiles.for_device(dev)
        print(
            "%04x   %04x   %-4d %04x:%-4x %-12s %-14s %-24s %s"
            % (
                dev.vid,
                dev.pid,
                dev.interface,
                dev.usage_page,
                dev.usage,
                sizes,
                prof.key if prof else "-",
                api.device_name(dev)[:24],
                dev.path,
            )
        )
        perm = api.node_permissions(dev.path)
        if perm:
            print("       %s" % perm)
    return 0


def cmd_probe(args) -> int:
    try:
        profile = _resolve_arg_profile(args)
    except ValueError as exc:
        print(exc)
        return 1
    devices = api.list_devices(only_known=not getattr(args, "all", False) and profile is None)
    if profile is not None:
        devices = [d for d in devices if profile.matches(d)]
    if args.iface is not None:
        devices = [d for d in devices if d.interface == args.iface]
    vendor = [d for d in devices if d.usage_page >= 0xFF00]
    targets = vendor or devices
    if not targets:
        print("没有可探测的接口。")
        return 1

    print("向 %d 个接口发送只读命令 04 18\n" % len(targets))
    ok_count = 0
    for dev in targets:
        print("== %s  %s" % (dev.label(), dev.path))
        try:
            ok, req, resp = api.probe(dev, 0x18, timeout=args.timeout)
            print("   -> " + protocol.hexdump(req))
            print("   <- " + protocol.hexdump(resp))
            print("   %s" % protocol.describe_response(resp))
            if ok:
                ok_count += 1
                print("   [OK] 该接口有应答")
            else:
                print("   [--] 有数据但状态不是 01")
        except Exception as exc:  # noqa: BLE001 - 逐接口诊断
            print("   [!!] %s" % exc)
        print()
    print("可用控制通道：%d 个" % ok_count)
    return 0 if ok_count else 1


def cmd_raw(args) -> int:
    try:
        profile = _resolve_arg_profile(args)
        dev = api.pick_device(args.iface, args.path, profile=profile)
    except (DeviceNotFound, ValueError) as exc:
        print(exc)
        return 1
    payload = protocol.make_payload(args.opcode, args.params)
    print("接口 %s  %s" % (dev.label(), dev.path))
    print("-> " + protocol.hexdump(payload))
    with hid.open_feature(dev.path) as ch:
        ch.send_payload(payload)
        print("   SetFeature 完成")
        if args.no_read:
            return 0
        try:
            resp = ch.get_payload(args.timeout)
        except Exception as exc:  # noqa: BLE001
            print("读取失败: %s" % exc)
            return 1
        print("<- " + protocol.hexdump(resp))
        print("   " + protocol.describe_response(resp))
    return 0


INIT_STEPS = [
    (0x18, b"", "查询/握手"),
    (0x13, b"\x00\x00\x00\x00\x00\x00\x01", "初始化参数"),
    (0x02, b"", "读取设备信息"),
    (0xF0, b"", "结束握手"),
]


def cmd_init(args) -> int:
    try:
        profile = _resolve_arg_profile(args)
        dev = api.pick_device(args.iface, args.path, profile=profile)
    except (DeviceNotFound, ValueError) as exc:
        print(exc)
        return 1
    print("接口 %s  %s" % (dev.label(), dev.path))
    with hid.open_feature(dev.path) as ch:
        for opcode, params, desc in INIT_STEPS:
            print("\n[%02x] %s" % (opcode, desc))
            try:
                ok, req, resp = hid.send_command(ch, opcode, params, timeout=args.timeout)
                print("  -> " + protocol.hexdump(req))
                print("  <- " + protocol.hexdump(resp))
                print("  %s" % protocol.describe_response(resp))
                if not ok:
                    print("  [--] 状态不是 01")
            except Exception as exc:  # noqa: BLE001
                print("  失败: %s" % exc)
            time.sleep(0.05)
    return 0


def cmd_lcd_upload(args) -> int:
    try:
        requested = _resolve_arg_profile(args)
    except ValueError as exc:
        print(exc)
        return 1

    if args.dry_run:
        profile = requested or profiles.default_profile()
        try:
            data, frames, delays = api.build_payload_from_image(
                args.image,
                delay=args.delay,
                max_frames=args.max_frames,
                stretch=args.stretch,
                profile=profile,
            )
        except (ImageError, ValueError) as exc:
            print("图片处理失败：%s" % exc)
            return 1
        _print_payload(profile, args.image, data, frames, delays)
        if args.save:
            with open(args.save, "wb") as fh:
                fh.write(data)
            print("已保存 RGB565 缓冲区：%s" % args.save)
        print("--dry-run：不连接设备。")
        return 0

    try:
        target = api.find_screen_target(args.mode, profile=requested)
    except DeviceNotFound as exc:
        print(exc)
        return 1

    try:
        data, frames, delays = api.build_payload_from_image(
            args.image,
            delay=args.delay,
            max_frames=args.max_frames,
            stretch=args.stretch,
            profile=target.profile,
        )
    except (ImageError, ValueError) as exc:
        print("图片处理失败：%s" % exc)
        return 1

    _print_payload(target.profile, args.image, data, frames, delays)
    print("通道：%s" % _mode_text(target.mode))
    print("  控制/流式：%s" % target.ctrl.path)
    if target.bulk:
        print("  批量：%s" % target.bulk.path)

    cb, finish = _progress_printer()
    try:
        result = api.upload_buffer(
            data,
            frames,
            delays,
            mode=args.mode,
            slot=args.slot,
            verify=not args.no_verify,
            progress=cb,
            save=args.save,
            profile=target.profile,
            target=target,
        )
    except (DeviceNotFound, UploadError, hid.HidError, OSError, ValueError) as exc:
        finish()
        print("上传失败：%s" % exc)
        return 1
    finish()

    print(
        "完成：%s 模式，%d %s，用时 %.1f 秒，槽位 %d。"
        % (_mode_text(result.mode), result.units, result.unit_name, result.seconds, result.slot)
    )
    if args.save:
        print("已保存 RGB565 缓冲区：%s" % args.save)
    sample = api.official_sample()
    if sample:
        print("如需回滚，可上传官方示例：")
        print("  ganss-open-driver.py lcd-upload %s" % sample)
    return 0


def _print_payload(profile, image, data, frames, delays) -> None:
    print("型号：%s（%s，最多 %d 帧）" % (profile.key, profile.screen_text(), profile.max_frames))
    print("图片：%s" % image)
    print(
        "帧数：%d，延迟：%d..%d ms，缓冲区：%d 字节" % (frames, min(delays), max(delays), len(data))
    )


def cmd_profiles(_args=None) -> int:
    print(
        "%-14s %-26s %-11s %-11s %-11s %-9s %s"
        % ("KEY", "NAME", "USB", "2.4G", "RECEIVER", "SCREEN", "MAX FRAMES")
    )
    print("-" * 104)
    for prof in profiles.all_profiles():

        def vp(value):
            return "%04x:%04x" % value if value else "-"

        print(
            "%-14s %-26s %-11s %-11s %-11s %-9s %d"
            % (
                prof.key,
                prof.name,
                vp(prof.usb),
                vp(prof.wireless),
                vp(prof.receiver),
                prof.screen_text(),
                prof.max_frames,
            )
        )
    print()
    print(
        "自定义型号：python3 ganss-open-driver.py lcd-upload 图片.gif --profile @my-keyboard.json"
    )
    print(
        "格式：key / name / usb / wireless / receiver / screen_width / "
        "screen_height / max_frames / head"
    )
    return 0


def cmd_udev(args) -> int:
    print(api.udev_rules(getattr(args, "group", "wheel")))
    return 0


# --------------------------------------------------------------------------
# 键盘灯光
# --------------------------------------------------------------------------


def _effect_lines(effect: lighting.LightEffect) -> list[str]:
    """把灯效设置格式化成几行人类可读的中文文本"""
    return [
        "灯效：%s（%d）" % (lighting.mode_name(effect.mode), effect.mode),
        "颜色：%s（%d,%d,%d）  多彩：%s"
        % (
            lighting.format_rgb(effect.red, effect.green, effect.blue),
            effect.red,
            effect.green,
            effect.blue,
            "开" if effect.colorful else "关",
        ),
        "亮度：%d  速度：%d  方向：%d" % (effect.brightness, effect.speed, effect.direction),
    ]


def _key_color_lines(colors, only_non_black: bool = True) -> list[str]:
    """按按键名打印逐键颜色表，默认只显示非黑色项"""
    lines = []
    for key in lighting.KEYS:
        color = colors[key.index]
        if only_non_black and tuple(color) == (0, 0, 0):
            continue
        lines.append("  %-12s #%-3d %s" % (key.name, key.index, lighting.format_rgb(*color)))
    return lines


def cmd_lighting_set(args) -> int:
    """lighting set：按命令行参数组装完整灯效并写入键盘"""
    try:
        profile = _resolve_arg_profile(args)
    except ValueError as exc:
        print(exc)
        return 1
    if not any(
        value is not None
        for value in (
            args.effect,
            args.color,
            args.colorful,
            args.brightness,
            args.speed,
            args.direction,
        )
    ):
        print(
            "至少指定一个设置项"
            "（--effect / --color / --colorful / --brightness / --speed / --direction）。"
        )
        return 1
    try:
        target = api.find_lighting_target(args.mode, profile=profile)
        effect = api.set_led_effect(
            effect_mode=args.effect,
            color=args.color,
            colorful=args.colorful,
            brightness=args.brightness,
            speed=args.speed,
            direction=args.direction,
            mode=args.mode,
            profile=profile,
            target=target,
        )
    except (api.DeviceNotFound, lighting.LightingError, hid.HidError, OSError, ValueError) as exc:
        print("设置失败：%s" % exc)
        return 1
    if args.json:
        print(json.dumps(effect.to_dict(), ensure_ascii=False, indent=2))
    else:
        print("已写入（%s，%s）：" % (_mode_text(target.mode), target.dev.path))
        for line in _effect_lines(effect):
            print("  " + line)
        print("  提示：旧协议无法读取键盘当前灯效，未指定的字段使用默认值。")
    return 0


def cmd_lighting_theme(args) -> int:
    """lighting theme：读取桌面主题颜色并设为键盘静态单色灯效"""
    try:
        profile = _resolve_arg_profile(args)
        rgb, source = theme.read_theme_color(args.color_file)
        effect = theme.build_theme_effect(
            rgb,
            brightness=args.brightness,
            speed=args.speed,
            direction=args.direction,
        )
        effect.validate(profile)
        target = None
        if not args.dry_run:
            target = api.find_lighting_target(args.mode, profile=profile)
            api.set_light(effect, target=target)
    except (api.DeviceNotFound, lighting.LightingError, hid.HidError, OSError, ValueError) as exc:
        print("设置主题颜色失败：%s" % exc)
        return 1
    color_text = lighting.format_rgb(effect.red, effect.green, effect.blue)
    if args.json:
        payload = effect.to_dict()
        payload["source"] = source
        if target is not None:
            payload["target"] = target.mode
            payload["device"] = target.dev.label()
        payload["dry_run"] = bool(args.dry_run)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if args.dry_run:
        print("主题颜色：%s（来源：%s）" % (color_text, source))
        print("  （dry-run，未写入键盘）")
    else:
        print(
            "已按主题颜色 %s 设置键盘灯光（%s，%s）："
            % (color_text, _mode_text(target.mode), target.dev.path)
        )
    for line in _effect_lines(effect):
        print("  " + line)
    return 0


def cmd_lighting_keys(args) -> int:
    """lighting keys：更新本机逐键颜色表并整表写入键盘（仅 USB）"""
    try:
        profile = _resolve_arg_profile(args)
    except ValueError as exc:
        print(exc)
        return 1
    if args.show:
        try:
            colors = lighting.load_key_colors()
        except ValueError as exc:
            print(exc)
            return 1
        if args.json:
            print(
                json.dumps(
                    {
                        "saved": lighting.default_key_colors_path(),
                        "colors": {
                            str(i): lighting.format_rgb(*c)
                            for i, c in enumerate(colors)
                            if tuple(c) != (0, 0, 0)
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print("本机保存的逐键颜色（%s）：" % lighting.default_key_colors_path())
            lines = _key_color_lines(colors)
            print("\n".join(lines) if lines else "  全部为黑色")
        return 0
    try:
        target = api.find_lighting_target(args.mode, profile=profile)
        if args.clear:
            api.clear_per_key_colors(target=target)
            path = lighting.save_key_colors([lighting.Rgb(0, 0, 0)] * lighting.PER_KEY_RECORD_COUNT)
            if args.json:
                print(json.dumps({"cleared": True, "saved": path}, ensure_ascii=False, indent=2))
            else:
                print("已清空键盘逐键灯光数据，并重置本机颜色表：%s" % path)
            return 0
        updates: dict[int, lighting.Rgb] = {}
        if args.all is not None:
            color = lighting.parse_color(args.all)
            updates.update({i: color for i in range(lighting.PER_KEY_RECORD_COUNT)})
        for item in args.key or []:
            if "=" not in item:
                raise ValueError("按键颜色格式应为 KEY=COLOR：%r" % item)
            key_text, color_text = item.split("=", 1)
            index = lighting.resolve_key(key_text.strip())
            updates[index] = lighting.parse_color(color_text.strip())
        if not updates:
            print("没有指定要修改的按键（使用 --key KEY=COLOR、--all COLOR 或 --clear）。")
            return 1
        if args.all is not None:
            base = [lighting.Rgb(0, 0, 0)] * lighting.PER_KEY_RECORD_COUNT
        else:
            base = lighting.load_key_colors()
        colors = lighting.apply_key_updates(base, updates)
        api.apply_per_key_colors(colors, target=target)
        path = lighting.save_key_colors(colors)
    except (api.DeviceNotFound, lighting.LightingError, hid.HidError, OSError, ValueError) as exc:
        print("设置失败：%s" % exc)
        return 1
    if args.json:
        print(
            json.dumps(
                {
                    "target": target.mode,
                    "device": target.dev.label(),
                    "colors": {
                        str(i): lighting.format_rgb(*c)
                        for i, c in enumerate(colors)
                        if tuple(c) != (0, 0, 0)
                    },
                    "saved": path,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(
            "已写入 %d 颗灯（%s，%s），本机颜色表：%s"
            % (len(updates), _mode_text(target.mode), target.dev.path, path)
        )
        for index in sorted(updates):
            color = updates[index]
            print(
                "  %-12s #%-3d %s" % (lighting.key_name(index), index, lighting.format_rgb(*color))
            )
        print("  逐键颜色仅支持 USB 有线；按 FN+(-) / FN+(+) 可退出实时灯光模式。")
    return 0


def cmd_lighting_off(args) -> int:
    try:
        profile = _resolve_arg_profile(args)
        target = api.find_lighting_target(args.mode, profile=profile)
        effect = api.set_light_off(target=target)
    except (api.DeviceNotFound, lighting.LightingError, hid.HidError, OSError, ValueError) as exc:
        print("关闭背光失败：%s" % exc)
        return 1
    print("已关闭背光（灯效模式 %d，%s）。" % (effect.mode, _mode_text(target.mode)))
    return 0


def cmd_lighting_modes(_args) -> int:
    """lighting modes：打印支持的灯效模式编号、英文 key 和中文名"""
    print("%-5s %-12s %-10s %s" % ("VALUE", "KEY", "NAME", "ALIASES"))
    print("-" * 72)
    for mode in lighting.LED_MODES:
        print("%-5d %-12s %-10s %s" % (mode.value, mode.key, mode.name, ", ".join(mode.aliases)))
    return 0


# --------------------------------------------------------------------------
# 交互界面
# --------------------------------------------------------------------------


def _ask(prompt: str, default: str = "") -> str:
    suffix = " [%s]" % default if default else ""
    try:
        text = input("  %s%s: " % (prompt, suffix)).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        raise SystemExit(0) from None
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1]
    return text or default


def _ask_int(prompt: str, default: int) -> int:
    while True:
        text = _ask(prompt, str(default))
        try:
            return int(text, 0)
        except ValueError:
            print("    请输入数字。")


def _ask_yes_no(prompt: str, default: bool = False) -> bool:
    text = _ask(prompt + " (y/n)", "y" if default else "n").lower()
    return text in ("y", "yes", "是")


def _pause() -> None:
    try:
        input("\n  按回车返回菜单…")
    except (EOFError, KeyboardInterrupt):
        print()
        raise SystemExit(0) from None


def _menu_upload() -> None:
    print("\n-- 上传图片到屏幕 --")
    path = _ask("图片路径（GIF/PNG）")
    if not path:
        return
    path = os.path.expanduser(path)
    if not os.path.exists(path):
        print("  找不到文件：%s" % path)
        return

    mode_text = _ask("连接方式 auto/usb/2.4g", "auto").lower()
    if mode_text not in ("auto", "usb", "2.4g"):
        print("  连接方式无效。")
        return

    keys = _profile_choices()
    prof_text = _ask("型号（留空自动识别，? 查看列表）")
    if prof_text == "?":
        print("  可用型号：%s" % "、".join(keys))
        return
    try:
        requested = api.resolve_profile(prof_text) if prof_text else None
    except ValueError as exc:
        print("  %s" % exc)
        return

    slot = _ask_int("屏幕槽位", 1)
    delay_text = _ask("统一帧延迟（毫秒，留空使用 GIF 自带）")
    delay = None
    if delay_text:
        try:
            delay = int(delay_text)
        except ValueError:
            print("  延迟必须是整数。")
            return
    stretch = _ask_yes_no("拉伸铺满（否则保持比例加黑边）", False)

    try:
        target = api.find_screen_target(mode_text, profile=requested)
    except DeviceNotFound as exc:
        print("  %s" % exc)
        return

    try:
        data, frames, delays = api.build_payload_from_image(
            path,
            delay=delay,
            max_frames=target.profile.max_frames,
            stretch=stretch,
            profile=target.profile,
        )
    except (ImageError, ValueError) as exc:
        print("  图片处理失败：%s" % exc)
        return

    print(
        "\n  型号：%s（%s，最多 %d 帧）"
        % (target.profile.key, target.profile.screen_text(), target.profile.max_frames)
    )
    print(
        "  帧数：%d，延迟：%d..%d ms，缓冲区：%d 字节"
        % (frames, min(delays), max(delays), len(data))
    )
    print("  通道：%s" % _mode_text(target.mode))
    print("    控制/流式：%s" % target.ctrl.path)
    if target.bulk:
        print("    批量：%s" % target.bulk.path)
    if not _ask_yes_no("开始上传", True):
        return

    cb, finish = _progress_printer()
    try:
        result = api.upload_buffer(
            data,
            frames,
            delays,
            mode=mode_text,
            slot=slot,
            progress=cb,
            profile=target.profile,
            target=target,
        )
    except (DeviceNotFound, UploadError, hid.HidError, OSError, ValueError) as exc:
        finish()
        print("  上传失败：%s" % exc)
        return
    finish()
    print("  完成：%d %s，用时 %.1f 秒。" % (result.units, result.unit_name, result.seconds))


def _menu_probe() -> None:
    print("\n-- 探测控制通道（只读 04 18）--")
    devices = [d for d in api.list_devices() if d.usage_page >= 0xFF00]
    if not devices:
        print("  没有厂商自定义接口。")
        return
    for dev in devices:
        print("\n  %s  %s" % (dev.label(), dev.path))
        try:
            ok, _, resp = api.probe(dev, 0x18, timeout=1.0)
            print("    <- %s" % protocol.describe_response(resp))
            print("    %s" % ("[OK] 有应答" if ok else "[--] 状态不是 01"))
        except Exception as exc:  # noqa: BLE001
            print("    [!!] %s" % exc)


def _menu_rollback() -> None:
    sample = api.official_sample()
    if not sample:
        print("\n  没有找到随仓库附带的官方示例 GIF。")
        print("  可手动指定官方 0.gif 的路径。")
        path = _ask("官方 GIF 路径")
        if not path:
            return
    else:
        print("\n  将上传官方示例：%s" % sample)
        if not _ask_yes_no("继续", False):
            return
        path = sample

    cb, finish = _progress_printer()
    try:
        result = api.upload_screen(path, mode="auto", slot=1, progress=cb)
    except (DeviceNotFound, UploadError, hid.HidError, OSError, ImageError) as exc:
        finish()
        print("  回滚失败：%s" % exc)
        return
    finish()
    print("  已恢复官方示例，用时 %.1f 秒。" % result.seconds)


def _menu_lighting_set() -> None:
    print("\n-- 设置键盘灯光 --")
    try:
        target = api.find_lighting_target("auto")
    except (api.DeviceNotFound, hid.HidError, OSError) as exc:
        print("  未找到灯光接口：%s" % exc)
        return
    print("  接口：%s（%s，%s）" % (_mode_text(target.mode), target.profile.key, target.dev.path))
    print("  可用灯效：%s" % "、".join("%s(%d)" % (m.key, m.value) for m in lighting.LED_MODES))
    defaults = lighting.default_effect()
    mode_text = _ask("灯效 key/编号", "static")
    color_text = _ask("颜色（#rrggbb/颜色名）", "#FF0000")
    colorful_text = _ask("多彩 0/1（开=1）", "0")
    brightness_text = _ask(
        "亮度 %d..%d" % (target.profile.min_brightness, target.profile.max_brightness),
        str(defaults.brightness),
    )
    speed_text = _ask(
        "速度 %d..%d" % (target.profile.min_speed, target.profile.max_speed),
        str(defaults.speed),
    )
    direction_text = _ask("方向 0..3", str(defaults.direction))
    try:
        rgb = lighting.parse_color(color_text)
        effect = lighting.LightEffect(
            mode=lighting.resolve_mode(mode_text),
            red=rgb.red,
            green=rgb.green,
            blue=rgb.blue,
            colorful=lighting.parse_colorful(colorful_text),
            brightness=int(brightness_text, 0),
            speed=int(speed_text, 0),
            direction=int(direction_text, 0),
        )
        effect.validate(target.profile)
    except ValueError as exc:
        print("  输入无效：%s" % exc)
        return
    if not _ask_yes_no("下发到键盘", True):
        return
    try:
        api.set_light(effect, target=target)
    except (api.DeviceNotFound, lighting.LightingError, hid.HidError, OSError, ValueError) as exc:
        print("  设置失败：%s" % exc)
        return
    print("  已写入：")
    for line in _effect_lines(effect):
        print("    " + line)


def _menu_lighting_keys() -> None:
    print("\n-- 设置单键颜色（仅 USB 有线） --")
    print("  示例：W=ff0000,A=00ff00；或 all ff0000；或 clear；或 show")
    text = _ask("按键颜色")
    if not text:
        return
    try:
        target = api.find_lighting_target("auto")
        parts = text.replace(",", " ").split()
        if len(parts) == 1 and parts[0].lower() == "show":
            colors = lighting.load_key_colors()
            lines = _key_color_lines(colors)
            print("\n".join(lines) if lines else "  本机颜色表全部为黑色")
            return
        if len(parts) == 1 and parts[0].lower() == "clear":
            api.clear_per_key_colors(target=target)
            path = lighting.save_key_colors([lighting.Rgb(0, 0, 0)] * lighting.PER_KEY_RECORD_COUNT)
            print("  已清空逐键灯光，本机颜色表：%s" % path)
            return
        updates: dict[int, lighting.Rgb] = {}
        if len(parts) == 2 and parts[0].lower() == "all":
            color = lighting.parse_color(parts[1])
            updates.update({i: color for i in range(lighting.PER_KEY_RECORD_COUNT)})
            base = [lighting.Rgb(0, 0, 0)] * lighting.PER_KEY_RECORD_COUNT
        else:
            base = lighting.load_key_colors()
            for token in parts:
                if "=" not in token:
                    raise ValueError("无法识别的项：%r" % token)
                key_text, color_text = token.split("=", 1)
                updates[lighting.resolve_key(key_text)] = lighting.parse_color(color_text)
        if not updates:
            print("  没有修改任何按键。")
            return
        colors = lighting.apply_key_updates(base, updates)
    except (api.DeviceNotFound, lighting.LightingError, hid.HidError, OSError, ValueError) as exc:
        print("  输入无效：%s" % exc)
        return
    if not _ask_yes_no("写入键盘（会切到实时灯光模式）", True):
        return
    try:
        api.apply_per_key_colors(colors, target=target)
        path = lighting.save_key_colors(colors)
    except (api.DeviceNotFound, lighting.LightingError, hid.HidError, OSError, ValueError) as exc:
        print("  设置失败：%s" % exc)
        return
    print("  已写入 %d 颗灯，本机颜色表：%s" % (len(updates), path))


def run_interactive() -> int:
    _print_header()
    while True:
        print()
        print("  %s" % _current_mode())
        print()
        print("  1  查看设备与接口")
        print("  2  探测控制通道")
        print("  3  上传图片到屏幕")
        print("  4  恢复官方示例")
        print("  5  显示 udev 规则")
        print("  6  查看支持的型号")
        print("  7  设置键盘灯光")
        print("  8  设置单键颜色")
        print("  9  列出灯效模式")
        print("  0  退出")
        choice = _ask("请选择", "0")
        try:
            if choice == "1":
                print()
                cmd_list(None)
                _pause()
            elif choice == "2":
                _menu_probe()
                _pause()
            elif choice == "3":
                _menu_upload()
                _pause()
            elif choice == "4":
                _menu_rollback()
                _pause()
            elif choice == "5":
                print()
                print(api.udev_rules())
                _pause()
            elif choice == "6":
                print()
                cmd_profiles(None)
                _pause()
            elif choice == "7":
                _menu_lighting_set()
                _pause()
            elif choice == "8":
                _menu_lighting_keys()
                _pause()
            elif choice == "9":
                cmd_lighting_modes(None)
                _pause()
            elif choice in ("0", "q", "quit", "exit"):
                return 0
            else:
                print("  无效选择。")
        except KeyboardInterrupt:
            print("\n  已取消。")
            continue


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="ganss-open-driver.py", description="GANSS 带屏键盘的屏幕工具（不刷固件）"
    )
    ap.add_argument("-V", "--version", action="version", version="%(prog)s " + __version__)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("list", help="列出设备与接口")
    p.add_argument("--all", action="store_true", help="列出全部 HID 接口（默认只列已知型号）")
    p.add_argument("--profile", default=None, help="只看指定型号的 VID/PID（支持 @型号.json）")
    p.set_defaults(func=cmd_list)

    sub.add_parser("tui", help="进入交互式菜单").set_defaults(func=lambda _a: run_interactive())

    p = sub.add_parser("probe", help="发送只读查询 04 18，找出控制通道")
    p.add_argument("--iface", type=int, default=None, help="只探测指定接口号")
    p.add_argument("--all", action="store_true", help="同时探测未知 VID/PID 的接口")
    p.add_argument("--profile", default=None, help="只探测指定型号的 VID/PID（支持 @型号.json）")
    p.add_argument("--timeout", type=float, default=1.0, help="读取超时（秒）")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("init", help="执行初始化/握手序列")
    p.add_argument("--iface", type=int, default=None)
    p.add_argument("--path", default=None, help="直接指定设备路径，如 /dev/hidraw10")
    p.add_argument("--profile", default=None, help="只在该型号的 VID/PID 里选设备")
    p.add_argument("--timeout", type=float, default=1.0)
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("raw", help="发送任意 opcode 并读取响应")
    p.add_argument("opcode", type=lambda s: int(s, 0), help="如 0x18")
    p.add_argument("params", nargs="?", default="", help="如 '00 01 02'")
    p.add_argument("--iface", type=int, default=None)
    p.add_argument("--path", default=None, help="直接指定设备路径，如 /dev/hidraw10")
    p.add_argument("--profile", default=None, help="只在该型号的 VID/PID 里选设备")
    p.add_argument("--timeout", type=float, default=1.0)
    p.add_argument("--no-read", action="store_true", help="只发送不读取")
    p.set_defaults(func=cmd_raw)

    p = sub.add_parser("lcd-upload", help="把 GIF/PNG 上传到 TFT 屏幕")
    p.add_argument("image", help="图片路径")
    p.add_argument("--mode", choices=["auto", "usb", "2.4g"], default="auto")
    p.add_argument(
        "--profile",
        default=None,
        help="型号（默认 %s）；可选：%s"
        % (profiles.default_profile().key, "、".join(_profile_choices())),
    )
    p.add_argument("--slot", type=int, default=1, help="屏幕槽位（默认 1）")
    p.add_argument("--delay", type=int, default=None, help="统一帧延迟（毫秒），默认使用 GIF 自带")
    p.add_argument("--max-frames", type=int, default=None, help="最大帧数（默认按型号，如 108）")
    p.add_argument("--stretch", action="store_true", help="拉伸铺满（默认保持比例加黑边）")
    p.add_argument("--no-verify", action="store_true", help="2.4G 模式不校验设备回显")
    p.add_argument("--dry-run", action="store_true", help="只生成数据不上传")
    p.add_argument("--save", metavar="FILE", help="保存生成的缓冲区")
    p.set_defaults(func=cmd_lcd_upload)

    p = sub.add_parser("udev", help="打印 udev 规则")
    p.add_argument("--group", default="wheel", help="规则里的 GROUP（默认 wheel）")
    p.set_defaults(func=cmd_udev)

    sub.add_parser("profiles", help="列出支持的型号").set_defaults(func=cmd_profiles)

    lp = sub.add_parser("lighting", help="键盘 RGB 灯光设置（USB 有线 / 2.4G）")
    lsub = lp.add_subparsers(dest="lighting_cmd")
    lp.set_defaults(func=lambda _a: (lp.print_help(), 2)[1])

    def add_lighting_target_args(p):
        p.add_argument(
            "--mode",
            choices=["auto", "usb", "2.4g"],
            default="auto",
            help="连接方式（默认 auto）",
        )
        p.add_argument("--profile", default=None, help="型号（支持 @型号.json）")

    p = lsub.add_parser("set", help="设置灯效 / 颜色 / 亮度 / 速度 / 方向")
    add_lighting_target_args(p)
    p.add_argument(
        "--effect",
        default=None,
        help="灯效模式编号或名称，如 static/breathing/off/wave，见 lighting modes",
    )
    p.add_argument("--color", default=None, help="主色 #rrggbb / r,g,b / 颜色名")
    p.add_argument("--colorful", default=None, help="多彩开关 0/1 或 on/off（默认关）")
    p.add_argument(
        "--brightness",
        type=int,
        default=None,
        help="亮度（GS3108T-PRO: 0..5，默认 5）",
    )
    p.add_argument("--speed", type=int, default=None, help="速度（GS3108T-PRO: 0..5，默认 3）")
    p.add_argument("--direction", type=int, default=None, help="方向 0..3（默认 0）")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=cmd_lighting_set)

    p = lsub.add_parser("theme", help="读取桌面主题颜色并设为键盘颜色")
    add_lighting_target_args(p)
    p.add_argument(
        "--color-file",
        default=None,
        help="主题颜色文件（默认 ~/.local/state/quickshell/user/generated/color.txt）",
    )
    p.add_argument(
        "--brightness",
        type=int,
        default=None,
        help="亮度（GS3108T-PRO: 0..5，默认 5）",
    )
    p.add_argument("--speed", type=int, default=None, help="速度（GS3108T-PRO: 0..5，默认 3）")
    p.add_argument("--direction", type=int, default=None, help="方向 0..3（默认 0）")
    p.add_argument("--dry-run", action="store_true", help="只读取颜色，不写入键盘")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=cmd_lighting_theme)

    p = lsub.add_parser("keys", help="设置逐键 RGB 颜色（仅 USB 有线）")
    add_lighting_target_args(p)
    p.add_argument(
        "--key",
        action="append",
        default=[],
        metavar="KEY=COLOR",
        help="按键名或 #编号，可重复，如 W=ff0000",
    )
    p.add_argument("--all", default=None, metavar="COLOR", help="把所有灯设为同一颜色")
    p.add_argument("--clear", action="store_true", help="清空键盘逐键灯光数据")
    p.add_argument("--show", action="store_true", help="只显示本机保存的逐键颜色表")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=cmd_lighting_keys)

    p = lsub.add_parser("off", help="关闭键盘背光")
    add_lighting_target_args(p)
    p.set_defaults(func=cmd_lighting_off)

    lsub.add_parser("modes", help="列出灯效模式").set_defaults(func=cmd_lighting_modes)
    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "cmd", None):
        return run_interactive()
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\n已中断。")
        return 130
    except BrokenPipeError:
        return 1
    except ValueError as exc:
        print("参数错误：%s" % exc)
        return 2
