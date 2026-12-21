#!/usr/bin/env python3
"""Python 核心层的回归测试（不需要真实键盘）。

覆盖：

* 型号表查询、自定义 JSON 型号、参数校验
* 屏幕缓冲区打包与型号校验
* 通道选择（有线 / 2.4G / 未知型号回退 / 型号过滤）
* udev 规则生成与仓库里的规则文件一致
* 命令行参数默认值

用法::

    python3 tests/test_python_core.py
    python3 -m unittest discover -s tests -p 'test_*.py'
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ganss_open_driver import api, lighting, profiles, protocol, theme  # noqa: E402
from ganss_open_driver.hid import DeviceInfo  # noqa: E402


def make_device(
    vid, pid, interface, usage_page, report_in, report_out, report_feat, product, path=None
):
    return DeviceInfo(
        path=path or "/dev/hidraw%d" % interface,
        vid=vid,
        pid=pid,
        interface=interface,
        usage_page=usage_page,
        usage=0x61 if usage_page >= 0xFF00 else 1,
        product=product,
        report_in=report_in,
        report_out=report_out,
        report_feat=report_feat,
    )


def usb_devices():
    """一组接近真机的有线 + 2.4G 接口。"""
    return [
        make_device(0x05AC, 0x024F, 3, 0xFF13, 64, 64, 64, "SONiX GS3108T-PRO", "/dev/hidraw10"),
        make_device(0x05AC, 0x024F, 2, 0xFF68, 64, 4096, 0, "SONiX GS3108T-PRO", "/dev/hidraw9"),
        make_device(0x05AC, 0x024F, 3, 0xFF60, 32, 32, 0, "GS3108T-PRO 2.4G", "/dev/hidraw5"),
        make_device(0x32C2, 0x0066, 0, 0x0001, 6, 1, 0, "2.4G Wireless", "/dev/hidraw0"),
    ]


class ProfileTests(unittest.TestCase):
    def test_default_profile(self):
        prof = profiles.default_profile()
        self.assertEqual(prof.key, "GS3108T-PRO")
        self.assertEqual(prof.screen_text(), "240x135")
        self.assertEqual(prof.frame_bytes, 240 * 135 * 2)
        self.assertEqual(prof.buffer_len(2), 0x100 + 2 * 64800)

    def test_lookup_aliases_and_unknown(self):
        self.assertIs(profiles.find("GS3108T-PRO"), profiles.default_profile())
        self.assertIs(profiles.find("gs3108t-pro"), profiles.default_profile())
        self.assertIs(profiles.find("3108T"), profiles.default_profile())
        self.assertIs(profiles.find(" gs3108t "), profiles.default_profile())
        self.assertIsNone(profiles.find("no-such-model"))

    def test_vidpids(self):
        prof = profiles.default_profile()
        self.assertIn((0x05AC, 0x024F), prof.vidpids)
        self.assertIn((0x32C2, 0x0066), prof.vidpids)
        self.assertIs(profiles.for_vidpid(0x32C2, 0x0066), prof)
        self.assertEqual(profiles.device_name(0x32C2, 0x0066), "2.4G 接收器")
        self.assertEqual(profiles.device_name(0x05AC, 0x024F), "GANSS GS3108T-PRO")

    def test_for_device_product_disambiguation(self):
        first = profiles.DeviceProfile(
            key="MODEL-A", name="Model A", usb=(0x05AC, 0x024F), product_names=("MODEL-A",)
        )
        second = profiles.DeviceProfile(
            key="MODEL-B", name="Model B", usb=(0x05AC, 0x024F), product_names=("MODEL-B",)
        )
        device = make_device(0x05AC, 0x024F, 0, 0xFF00, 0, 0, 0, "SONiX MODEL-B")
        with mock.patch.object(profiles, "BUILTIN_PROFILES", (first, second)):
            self.assertIs(profiles.for_device(device), second)
        with mock.patch.object(profiles, "BUILTIN_PROFILES", (first, second)):
            self.assertIs(
                profiles.for_device(make_device(0x05AC, 0x024F, 0, 0xFF00, 0, 0, 0, "unknown")),
                first,
            )

    def test_custom_profile_file(self):
        data = {
            "key": "TEST-160x96",
            "name": "Test 160x96",
            "usb": "1234:5678",
            "wireless": [0x1234, 0x5679],
            "receiver": ["0x9abc", "0xdef0"],
            "aliases": ["test"],
            "product_names": ["TEST"],
            "screen_width": 160,
            "screen_height": 96,
            "max_frames": 30,
            "head": "0x80",
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "test.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            prof = profiles.load_profile_file(path)
            self.assertEqual(prof.key, "TEST-160x96")
            self.assertEqual(prof.usb, (0x1234, 0x5678))
            self.assertEqual(prof.wireless, (0x1234, 0x5679))
            self.assertEqual(prof.receiver, (0x9ABC, 0xDEF0))
            self.assertEqual(prof.max_frames, 30)
            self.assertEqual(prof.head, 0x80)
            self.assertEqual(prof.frame_bytes, 160 * 96 * 2)
            self.assertEqual(profiles.load_profile("@" + path).key, prof.key)
            self.assertEqual(prof.to_dict()["usb"], ["1234", "5678"])

    def test_invalid_profiles(self):
        with self.assertRaises(ValueError):
            profiles.DeviceProfile(key="", name="x")
        with self.assertRaises(ValueError):
            profiles.DeviceProfile(key="x", name="x", max_frames=300)
        with self.assertRaises(ValueError):
            profiles.DeviceProfile(key="x", name="x", head=0x20, max_frames=108)
        with self.assertRaises(ValueError):
            profiles.DeviceProfile(key="x", name="x", screen_width=0)
        with self.assertRaises(ValueError):
            profiles.load_profile("no-such-model")
        with self.assertRaises(ValueError):
            profiles.load_profile("@/no/such/file.json")


class ProtocolTests(unittest.TestCase):
    def test_rgb_to_565(self):
        self.assertEqual(protocol.rgb_to_565(b"\xff\x00\x00"), b"\x00\xf8")
        self.assertEqual(protocol.rgb_to_565(b"\x00\xff\x00"), b"\xe0\x07")
        self.assertEqual(protocol.rgb_to_565(b"\x00\x00\xff"), b"\x1f\x00")
        with self.assertRaises(ValueError):
            protocol.rgb_to_565(b"\x00\x00")

    def test_build_default_buffer(self):
        frame_a = bytes(240 * 135 * 3)
        frame_b = bytes(240 * 135 * 3)
        data, frames = protocol.build_screen_buffer([frame_a, frame_b], [100, 50])
        self.assertEqual(frames, 2)
        self.assertEqual(len(data), 0x100 + 2 * 64800)
        self.assertEqual(data[0], 2)
        self.assertEqual(data[1], 50)  # 100 ms / 2
        self.assertEqual(data[2], 25)  # 50 ms / 2
        self.assertEqual(data[0x100:0x104], b"\x00\x00\x00\x00")

    def test_build_custom_profile_and_truncate(self):
        prof = profiles.DeviceProfile(
            key="SMALL", name="Small", screen_width=8, screen_height=4, max_frames=3, head=0x10
        )
        frame = bytes([255, 0, 0]) * (8 * 4)
        data, frames = protocol.build_screen_buffer(
            [frame, frame, frame, frame], [10, 20, 30, 40], profile=prof
        )
        self.assertEqual(frames, 3)
        self.assertEqual(len(data), 0x10 + 3 * 8 * 4 * 2)
        self.assertEqual(data[0], 3)
        self.assertEqual(data[1], 5)

    def test_build_rejects_wrong_frame_size(self):
        prof = profiles.DeviceProfile(
            key="SMALL", name="Small", screen_width=8, screen_height=4, max_frames=3, head=0x10
        )
        with self.assertRaises(ValueError):
            protocol.build_screen_buffer([bytes(10)], [100], profile=prof)
        with self.assertRaises(ValueError):
            protocol.build_screen_buffer([], [], profile=prof)

    def test_validate_screen_buffer(self):
        prof = profiles.default_profile()
        data, frames = protocol.build_screen_buffer([bytes(240 * 135 * 3)], [100])
        protocol.validate_screen_buffer(data, frames, prof)
        with self.assertRaises(ValueError):
            protocol.validate_screen_buffer(data[:-1], frames, prof)
        with self.assertRaises(ValueError):
            protocol.validate_screen_buffer(data, frames + 1, prof)


class TargetTests(unittest.TestCase):
    def setUp(self):
        self._patch = mock.patch.object(api.hid, "enumerate_devices", return_value=usb_devices())
        self._patch.start()
        self.addCleanup(self._patch.stop)

    def test_usb_target(self):
        target = api.find_screen_target("auto")
        self.assertEqual(target.mode, "usb")
        self.assertEqual(target.ctrl.report_feat, 64)
        self.assertEqual(target.bulk.report_out, 4096)
        self.assertEqual(target.profile.key, "GS3108T-PRO")

    def test_2_4g_target(self):
        target = api.find_screen_target("2.4g")
        self.assertEqual(target.mode, "2.4g")
        self.assertIsNone(target.bulk)
        self.assertEqual(target.ctrl.report_in, 32)
        self.assertEqual(target.profile.key, "GS3108T-PRO")

    def test_profile_filter(self):
        wanted = profiles.DeviceProfile(
            key="WANTED",
            name="Wanted",
            usb=(0x1111, 0x2222),
            screen_width=160,
            screen_height=96,
            max_frames=30,
            head=0x80,
        )
        devices = [
            make_device(0x1111, 0x2222, 3, 0xFF13, 64, 64, 64, "WANTED"),
            make_device(0x1111, 0x2222, 2, 0xFF68, 64, 4096, 0, "WANTED"),
            make_device(0x05AC, 0x024F, 3, 0xFF13, 64, 64, 64, "OTHER"),
        ]
        with mock.patch.object(api.hid, "enumerate_devices", return_value=devices):
            target = api.find_screen_target("usb", profile=wanted)
        self.assertIs(target.profile, wanted)
        self.assertEqual(target.ctrl.vid, 0x1111)
        self.assertEqual(target.bulk.report_out, 4096)

    def test_unknown_fallback(self):
        devices = [
            make_device(0xDEAD, 0xBEEF, 3, 0xFF13, 64, 64, 64, "UNKNOWN"),
            make_device(0xDEAD, 0xBEEF, 2, 0xFF68, 64, 4096, 0, "UNKNOWN"),
        ]
        with mock.patch.object(api.hid, "enumerate_devices", return_value=devices):
            target = api.find_screen_target("auto")
        self.assertEqual(target.mode, "usb")
        self.assertEqual(target.profile, profiles.default_profile())

    def test_not_found(self):
        with mock.patch.object(api.hid, "enumerate_devices", return_value=[]):
            with self.assertRaises(api.DeviceNotFound):
                api.find_screen_target("auto")
            with self.assertRaises(api.DeviceNotFound):
                api.find_screen_target("usb")
            with self.assertRaises(api.DeviceNotFound):
                api.find_screen_target("2.4g")

    def test_upload_screen_uses_detected_profile(self):
        custom = profiles.DeviceProfile(
            key="CUSTOM",
            name="Custom",
            usb=(0x1111, 0x2222),
            screen_width=160,
            screen_height=96,
            max_frames=30,
            head=0x80,
        )
        target = api.ScreenTarget("usb", usb_devices()[0], usb_devices()[1], custom)
        seen = {}

        def fake_build(image, **kwargs):
            seen["profile"] = kwargs["profile"]
            return b"data", 1, [100]

        def fake_upload(target_arg, data, frames, delays, **kwargs):
            seen["target"] = target_arg
            return api.UploadResult(
                mode=target_arg.mode,
                frames=frames,
                delays=delays,
                data_len=len(data),
                slot=kwargs["slot"],
                seconds=0.0,
                units=1,
                unit_name="块",
                profile=target_arg.profile,
            )

        with (
            mock.patch.object(api, "find_screen_target", return_value=target),
            mock.patch.object(api, "build_payload_from_image", side_effect=fake_build),
            mock.patch.object(api, "_upload_to_target", side_effect=fake_upload),
        ):
            result = api.upload_screen("x.png", slot=1)
        self.assertIs(seen["profile"], custom)
        self.assertIs(seen["target"], target)
        self.assertIs(result.profile, custom)

    def test_upload_buffer_profile_mismatch(self):
        custom = profiles.DeviceProfile(
            key="CUSTOM",
            name="Custom",
            usb=(0x1111, 0x2222),
            screen_width=160,
            screen_height=96,
            max_frames=30,
            head=0x80,
        )
        target = api.ScreenTarget("usb", usb_devices()[0], usb_devices()[1], custom)
        data, frames = protocol.build_screen_buffer([bytes(240 * 135 * 3)], [100])
        with self.assertRaises(ValueError):
            api.upload_buffer(data, frames, [100], target=target)


class UdevTests(unittest.TestCase):
    def test_generated_rules_match_repository_file(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(root, "99-ganss-open-driver.rules")
        with open(path, encoding="utf-8") as fh:
            actual = [line for line in fh.read().splitlines() if line.startswith("SUBSYSTEM==")]
        expected = [
            line for line in api.udev_rules().splitlines() if line.startswith("SUBSYSTEM==")
        ]
        self.assertEqual(actual, expected)
        self.assertIn('ATTRS{idVendor}=="05ac"', "\n".join(actual))
        self.assertIn('ATTRS{idVendor}=="32c2"', "\n".join(actual))

    def test_group_is_parameterized(self):
        rules = api.udev_rules("users")
        self.assertIn('GROUP="users"', rules)
        self.assertNotIn('GROUP="wheel"', rules)


class CliTests(unittest.TestCase):
    def test_lcd_upload_defaults(self):
        from ganss_open_driver.ui import build_parser

        args = build_parser().parse_args(["lcd-upload", "x.gif"])
        self.assertIsNone(args.max_frames)
        self.assertIsNone(args.profile)
        self.assertEqual(args.mode, "auto")

    def test_list_all_and_profile(self):
        from ganss_open_driver.ui import build_parser

        args = build_parser().parse_args(["list", "--all", "--profile", "GS3108T-PRO"])
        self.assertTrue(args.all)
        self.assertEqual(args.profile, "GS3108T-PRO")

    def test_profiles_command(self):
        from ganss_open_driver.ui import build_parser, cmd_profiles

        args = build_parser().parse_args(["profiles"])
        self.assertIs(args.func, cmd_profiles)

    def test_udev_group(self):
        from ganss_open_driver.ui import build_parser

        args = build_parser().parse_args(["udev", "--group", "users"])
        self.assertEqual(args.group, "users")


class FakeFeatureChannel:
    """记录 Feature 写入并返回 64 字节假回执的通道。"""

    def __init__(self, response=None):
        self.writes = []
        self.reads = 0
        self.response = (
            response if response is not None else bytes([0x04, 0x00, 0x00, 0x01] + [0] * 60)
        )

    def send_payload(self, payload):
        self.writes.append(bytes(payload))

    def get_payload(self, timeout=1.0):
        self.reads += 1
        return self.response

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeRawChannel:
    """记录 Output 写入的假 2.4G 通道。"""

    def __init__(self):
        self.writes = []

    def write(self, payload):
        self.writes.append(bytes(payload))

    def read(self, length, timeout_ms):
        return b""

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class LightingProtocolTests(unittest.TestCase):
    def test_usb_payload_layout(self):
        effect = lighting.LightEffect(
            mode=7,
            red=1,
            green=2,
            blue=3,
            colorful=1,
            brightness=4,
            speed=2,
            direction=1,
        )
        payload = effect.to_usb_payload()
        self.assertEqual(len(payload), 64)
        self.assertEqual(payload[0], 7)
        self.assertEqual(payload[1:4], bytes([1, 2, 3]))
        self.assertEqual(payload[8], 1)
        self.assertEqual(payload[9], 4)
        self.assertEqual(payload[10], 2)
        self.assertEqual(payload[11], 1)
        self.assertEqual(payload[14:16], bytes([0xAA, 0x55]))
        self.assertEqual(payload[4:8], bytes(4))
        self.assertEqual(payload[16:], bytes(48))

    def test_wireless_payload_layout_and_checksum(self):
        effect = lighting.LightEffect(
            mode=11,
            red=255,
            green=128,
            blue=0,
            colorful=1,
            brightness=5,
            speed=3,
            direction=2,
        )
        payload = effect.to_wireless_payload()
        self.assertEqual(len(payload), 32)
        self.assertEqual(payload[0:4], bytes([0x05, 0x10, 0x00, 11]))
        self.assertEqual(payload[4:7], bytes([255, 128, 0]))
        self.assertEqual(payload[11], 1)
        self.assertEqual(payload[12], 5)
        self.assertEqual(payload[13], 3)
        self.assertEqual(payload[14], 2)
        self.assertEqual(payload[17:19], bytes([0xAA, 0x55]))
        self.assertEqual(payload[31], sum(payload[:31]) & 0xFF)

    def test_send_light_usb_sequence(self):
        ch = FakeFeatureChannel()
        effect = lighting.LightEffect(mode=1, red=255, green=0, blue=0)
        lighting.send_light_usb(ch, effect, delay=0)
        self.assertEqual(len(ch.writes), 5)
        self.assertEqual(ch.writes[0][:2], bytes([0x04, 0x18]))
        self.assertEqual(ch.writes[1][:2], bytes([0x04, 0x13]))
        self.assertEqual(ch.writes[1][8], 0x01)
        self.assertEqual(ch.writes[2], effect.to_usb_payload())
        self.assertEqual(ch.writes[3][:2], bytes([0x04, 0x02]))
        self.assertEqual(ch.writes[4][:2], bytes([0x04, 0xF0]))
        self.assertEqual(len(ch.writes[0]), 64)
        self.assertEqual(len(ch.writes[1]), 64)
        self.assertEqual(len(ch.writes[3]), 64)
        self.assertEqual(len(ch.writes[4]), 64)
        self.assertEqual(ch.reads, 4)

    def test_send_light_wireless_sequence(self):
        raw = FakeRawChannel()
        effect = lighting.LightEffect(mode=1, red=0, green=255, blue=0)
        lighting.send_light_wireless(raw, effect, delay=0)
        self.assertEqual(raw.writes, [effect.to_wireless_payload()])

    def test_per_key_payload_layout(self):
        colors = [lighting.Rgb(0, 0, 0)] * lighting.PER_KEY_RECORD_COUNT
        colors[39] = lighting.Rgb(255, 0, 0)
        payload = lighting.build_per_key_payload(colors)
        self.assertEqual(len(payload), 576)
        self.assertEqual(payload[0:4], bytes([0, 0, 0, 0]))
        offset = 39 * 4
        self.assertEqual(payload[offset : offset + 4], bytes([39, 255, 0, 0]))
        self.assertEqual(payload[572], 143)
        self.assertEqual(payload[574:576], bytes([0xAA, 0x55]))

    def test_apply_per_key_usb_sequence(self):
        ch = FakeFeatureChannel()
        payload = lighting.apply_per_key_usb(ch, {39: "ff0000"}, delay=0)
        self.assertEqual(len(ch.writes), 17)
        self.assertEqual(ch.writes[0][:2], bytes([0x04, 0x18]))
        self.assertEqual(ch.writes[1][:2], bytes([0x04, 0x13]))
        self.assertEqual(ch.writes[1][8], 0x01)
        self.assertEqual(ch.writes[2][0], 0x80)
        self.assertEqual(ch.writes[2][5], 0x05)
        self.assertEqual(ch.writes[2][9], 0xAA)
        self.assertEqual(ch.writes[2][10], 0x55)
        self.assertEqual(ch.writes[3][:2], bytes([0x04, 0x02]))
        self.assertEqual(ch.writes[4][:2], bytes([0x04, 0xF0]))
        self.assertEqual(ch.writes[5][:2], bytes([0x04, 0x18]))
        self.assertEqual(ch.writes[6][:2], bytes([0x04, 0x23]))
        self.assertEqual(ch.writes[6][2], 0x00)
        self.assertEqual(ch.writes[6][8], 0x09)
        chunks = b"".join(ch.writes[7:16])
        self.assertEqual(chunks, payload)
        self.assertEqual(ch.writes[16][:2], bytes([0x04, 0x02]))
        self.assertEqual(ch.reads, 7)

    def test_clear_per_key_usb_sequence(self):
        ch = FakeFeatureChannel()
        lighting.clear_per_key_usb(ch, delay=0)
        self.assertEqual(len(ch.writes), 11)
        self.assertEqual(ch.writes[0][:2], bytes([0x04, 0x19]))
        self.assertEqual(ch.writes[1][:2], bytes([0x04, 0x15]))
        self.assertEqual(ch.writes[1][8], 0x08)
        for chunk in ch.writes[2:10]:
            self.assertEqual(chunk, bytes(64))
        self.assertEqual(ch.writes[10][:2], bytes([0x04, 0x02]))
        self.assertEqual(ch.reads, 3)

    def test_mode_color_and_key_resolution(self):
        self.assertEqual(lighting.resolve_mode("static"), 1)
        self.assertEqual(lighting.resolve_mode("breathing"), 7)
        self.assertEqual(lighting.resolve_mode("动态呼吸"), 7)
        self.assertEqual(lighting.resolve_mode("wave"), 11)
        self.assertEqual(lighting.resolve_mode("off"), 20)
        self.assertEqual(lighting.resolve_mode("1"), 1)
        self.assertEqual(lighting.resolve_mode("0x14"), 20)
        self.assertEqual(lighting.resolve_mode(20), 20)
        with self.assertRaises(ValueError):
            lighting.resolve_mode(0)
        with self.assertRaises(ValueError):
            lighting.resolve_mode(21)
        with self.assertRaises(ValueError):
            lighting.resolve_mode("no-such-mode")
        self.assertEqual(lighting.parse_color("#ff8000"), (255, 128, 0))
        self.assertEqual(lighting.parse_color("f00"), (255, 0, 0))
        self.assertEqual(lighting.parse_color("255,0,1"), (255, 0, 1))
        self.assertEqual(lighting.parse_color("red"), (255, 0, 0))
        self.assertEqual(lighting.parse_color("红"), (255, 0, 0))
        with self.assertRaises(ValueError):
            lighting.parse_color("#12")
        with self.assertRaises(ValueError):
            lighting.parse_color("256,0,0")
        self.assertEqual(lighting.parse_colorful("0"), 0)
        self.assertEqual(lighting.parse_colorful("1"), 1)
        self.assertEqual(lighting.parse_colorful(True), 1)
        self.assertEqual(lighting.parse_colorful("on"), 1)
        self.assertEqual(lighting.parse_colorful("off"), 0)
        self.assertEqual(lighting.parse_colorful("多彩"), 1)
        self.assertEqual(lighting.parse_colorful("单色"), 0)
        with self.assertRaises(ValueError):
            lighting.parse_colorful("2")
        self.assertEqual(lighting.resolve_key("W"), 39)
        self.assertEqual(lighting.resolve_key("w"), 39)
        self.assertEqual(lighting.resolve_key("Space"), 94)
        self.assertEqual(lighting.resolve_key("Esc"), 1)
        self.assertEqual(lighting.resolve_key("↑"), 101)
        self.assertEqual(lighting.resolve_key("left"), 99)
        self.assertEqual(lighting.resolve_key("Enter"), 85)
        self.assertEqual(lighting.resolve_key("numpad_enter"), 106)
        self.assertEqual(lighting.resolve_key("!1"), 20)
        self.assertEqual(lighting.resolve_key("1"), 86)
        self.assertEqual(lighting.resolve_key("#34"), 34)
        self.assertEqual(lighting.resolve_key("led34"), 34)
        with self.assertRaises(ValueError):
            lighting.resolve_key("NoSuchKey")
        with self.assertRaises(ValueError):
            lighting.resolve_key("#144")

    def test_validate_effect_ranges(self):
        prof = profiles.default_profile()
        effect = lighting.LightEffect(brightness=5, speed=5)
        effect.validate(prof)
        effect.brightness = 0
        effect.speed = 0
        effect.validate(prof)
        effect.brightness = 6
        with self.assertRaises(ValueError):
            effect.validate(prof)
        effect.brightness = 5
        effect.speed = 6
        with self.assertRaises(ValueError):
            effect.validate(prof)
        effect.speed = 3
        effect.direction = 4
        with self.assertRaises(ValueError):
            effect.validate(prof)
        effect.direction = 0
        effect.colorful = 2
        with self.assertRaises(ValueError):
            effect.validate(prof)
        effect.colorful = 0
        effect.mode = 0
        with self.assertRaises(ValueError):
            effect.validate(prof)
        effect.mode = 21
        with self.assertRaises(ValueError):
            effect.validate(prof)

    def test_key_color_store_and_updates(self):
        colors = [lighting.Rgb(0, 0, 0)] * lighting.PER_KEY_RECORD_COUNT
        updated = lighting.apply_key_updates(colors, {39: lighting.Rgb(255, 0, 0)})
        self.assertEqual(updated[39], (255, 0, 0))
        self.assertEqual(updated[38], (0, 0, 0))
        with self.assertRaises(ValueError):
            lighting.apply_key_updates(colors, {144: lighting.Rgb(1, 1, 1)})
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "per-key.json")
            self.assertEqual(lighting.load_key_colors(path)[39], (0, 0, 0))
            lighting.save_key_colors(updated, path)
            loaded = lighting.load_key_colors(path)
            self.assertEqual(loaded[39], (255, 0, 0))
            self.assertEqual(loaded[38], (0, 0, 0))
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(data["colors"], {"39": "#FF0000"})

    def test_interface_predicates(self):
        devices = usb_devices()
        self.assertTrue(lighting.is_usb_lighting_interface(devices[0]))
        self.assertFalse(lighting.is_usb_lighting_interface(devices[1]))
        self.assertFalse(lighting.is_usb_lighting_interface(devices[2]))
        self.assertTrue(lighting.is_wireless_lighting_interface(devices[2]))
        self.assertFalse(lighting.is_wireless_lighting_interface(devices[1]))
        self.assertFalse(lighting.is_wireless_lighting_interface(devices[0]))
        sonix = make_device(0x1111, 0x2222, 0, 0xFF00, 0, 0, 64, "SONiX Keyboard")
        self.assertTrue(lighting.is_usb_lighting_interface(sonix))
        wireless = make_device(0x1111, 0x2222, 0, 0xFF00, 32, 32, 0, "GS3108T-PRO 2.4G")
        self.assertTrue(lighting.is_wireless_lighting_interface(wireless))


class LightingTargetTests(unittest.TestCase):
    def setUp(self):
        self._patch = mock.patch.object(api.hid, "enumerate_devices", return_value=usb_devices())
        self._patch.start()
        self.addCleanup(self._patch.stop)

    def test_usb_target(self):
        target = api.find_lighting_target("usb")
        self.assertEqual(target.mode, "usb")
        self.assertEqual(target.dev.usage_page, 0xFF13)
        self.assertEqual(target.dev.report_feat, 64)
        self.assertEqual(target.profile.key, "GS3108T-PRO")

    def test_2_4g_target(self):
        target = api.find_lighting_target("2.4g")
        self.assertEqual(target.mode, "2.4g")
        self.assertEqual(target.dev.report_in, 32)
        self.assertEqual(target.dev.report_out, 32)
        self.assertEqual(target.dev.usage_page, 0xFF60)

    def test_auto_prefers_usb(self):
        target = api.find_lighting_target("auto")
        self.assertEqual(target.mode, "usb")
        only_wireless = [d for d in usb_devices() if d.usage_page != 0xFF13]
        with mock.patch.object(api.hid, "enumerate_devices", return_value=only_wireless):
            target = api.find_lighting_target("auto")
        self.assertEqual(target.mode, "2.4g")

    def test_profile_filter(self):
        wanted = profiles.DeviceProfile(
            key="WANTED",
            name="Wanted",
            usb=(0x1111, 0x2222),
            screen_width=160,
            screen_height=96,
            max_frames=30,
            head=0x80,
        )
        devices = [
            make_device(0x1111, 0x2222, 3, 0xFF13, 64, 64, 64, "WANTED"),
            make_device(0x05AC, 0x024F, 3, 0xFF13, 64, 64, 64, "OTHER"),
        ]
        with mock.patch.object(api.hid, "enumerate_devices", return_value=devices):
            target = api.find_lighting_target("usb", profile=wanted)
        self.assertIs(target.profile, wanted)
        self.assertEqual(target.dev.vid, 0x1111)

    def test_not_found(self):
        with mock.patch.object(api.hid, "enumerate_devices", return_value=[]):
            with self.assertRaises(api.DeviceNotFound):
                api.find_lighting_target("auto")
            with self.assertRaises(api.DeviceNotFound):
                api.find_lighting_target("usb")
            with self.assertRaises(api.DeviceNotFound):
                api.find_lighting_target("2.4g")

    def test_build_effect_merges_fields(self):
        base = lighting.LightEffect(
            mode=11,
            red=0,
            green=0,
            blue=255,
            colorful=1,
            brightness=2,
            speed=4,
            direction=1,
        )
        effect = api._build_effect(
            effect_mode="static",
            color="ff0000",
            colorful=None,
            brightness=3,
            speed=None,
            direction=2,
            base=base,
        )
        self.assertEqual(effect.mode, 1)
        self.assertEqual(effect.rgb, (255, 0, 0))
        self.assertEqual(effect.colorful, 0)
        self.assertEqual(effect.brightness, 3)
        self.assertEqual(effect.speed, 4)
        self.assertEqual(effect.direction, 2)
        defaulted = api._build_effect(
            effect_mode=None,
            color=None,
            colorful="on",
            brightness=None,
            speed=None,
            direction=None,
            base=None,
        )
        self.assertEqual(defaulted.mode, lighting.DEFAULT_MODE)
        self.assertEqual(defaulted.colorful, 1)
        self.assertEqual(defaulted.brightness, lighting.DEFAULT_BRIGHTNESS)

    def test_set_led_effect_usb_and_wireless(self):
        profile = profiles.default_profile()
        usb_target = api.LightingTarget("usb", usb_devices()[0], profile)
        usb_ch = FakeFeatureChannel()
        with mock.patch.object(api.hid, "open_feature", return_value=usb_ch) as opener:
            effect = api.set_led_effect(
                effect_mode="static",
                color="00ff00",
                brightness=4,
                target=usb_target,
            )
        opener.assert_called_once_with("/dev/hidraw10")
        self.assertEqual(effect.rgb, (0, 255, 0))
        self.assertEqual(effect.brightness, 4)
        self.assertEqual(usb_ch.writes[2], effect.to_usb_payload())

        wireless_target = api.LightingTarget("2.4g", usb_devices()[2], profile)
        raw = FakeRawChannel()
        with mock.patch.object(api.hid, "open_raw", return_value=raw) as opener:
            effect = api.set_led_effect(effect_mode="wave", color="ff0000", target=wireless_target)
        opener.assert_called_once_with("/dev/hidraw5", input_len=33)
        self.assertEqual(effect.mode, 11)
        self.assertEqual(raw.writes, [effect.to_wireless_payload()])

    def test_set_light_off(self):
        target = api.LightingTarget("2.4g", usb_devices()[2], profiles.default_profile())
        raw = FakeRawChannel()
        with mock.patch.object(api.hid, "open_raw", return_value=raw):
            effect = api.set_light_off(target=target)
        self.assertEqual(effect.mode, 20)
        self.assertEqual(raw.writes[0][3], 20)

    def test_per_key_requires_usb(self):
        profile = profiles.default_profile()
        wireless_target = api.LightingTarget("2.4g", usb_devices()[2], profile)
        with self.assertRaises(lighting.LightingError):
            api.apply_per_key_colors({39: "ff0000"}, target=wireless_target)
        with self.assertRaises(lighting.LightingError):
            api.clear_per_key_colors(target=wireless_target)

        usb_target = api.LightingTarget("usb", usb_devices()[0], profile)
        ch = FakeFeatureChannel()
        with mock.patch.object(api.hid, "open_feature", return_value=ch):
            table = api.apply_per_key_colors({39: "ff0000"}, target=usb_target)
        self.assertEqual(table[39], (255, 0, 0))
        self.assertEqual(len(table), 144)
        self.assertEqual(ch.writes[6][:2], bytes([0x04, 0x23]))
        with mock.patch.object(
            api.hid, "open_feature", return_value=FakeFeatureChannel()
        ) as opener:
            api.clear_per_key_colors(target=usb_target)
        opener.assert_called_once_with("/dev/hidraw10")


class ThemeColorTests(unittest.TestCase):
    def test_reads_explicit_color_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "color.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("#DA9180\n")
            rgb, source = theme.read_theme_color(color_file=path)
        self.assertEqual(rgb, (218, 145, 128))
        self.assertEqual(source, path)

    def test_default_color_file_takes_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            generated = os.path.join(tmp, "quickshell", "user", "generated")
            os.makedirs(generated)
            color_path = os.path.join(generated, "color.txt")
            palette_path = os.path.join(generated, "colors.json")
            with open(color_path, "w", encoding="utf-8") as fh:
                fh.write("#112233")
            with open(palette_path, "w", encoding="utf-8") as fh:
                json.dump({"primary": "#ffb5a0"}, fh)
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}):
                rgb, source = theme.read_theme_color()
        self.assertEqual(rgb, (0x11, 0x22, 0x33))
        self.assertEqual(source, color_path)

    def test_palette_fallback_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            generated = os.path.join(tmp, "quickshell", "user", "generated")
            os.makedirs(generated)
            palette_path = os.path.join(generated, "colors.json")
            with open(palette_path, "w", encoding="utf-8") as fh:
                json.dump({"primary": "#ffb5a0", "tertiary": "#112233"}, fh)
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}):
                rgb, source = theme.read_theme_color()
                self.assertEqual(rgb, (255, 181, 160))
                self.assertEqual(source, palette_path)
                with open(palette_path, "w", encoding="utf-8") as fh:
                    json.dump({"tertiary": "#112233"}, fh)
                rgb, _ = theme.read_theme_color()
                self.assertEqual(rgb, (0x11, 0x22, 0x33))
            with (
                mock.patch.dict(os.environ, {"XDG_STATE_HOME": os.path.join(tmp, "none")}),
                self.assertRaises(FileNotFoundError),
            ):
                theme.read_theme_color()

    def test_build_theme_effect(self):
        effect = theme.build_theme_effect("#DA9180", brightness=4, speed=2, direction=1)
        self.assertEqual(effect.mode, lighting.MODE_STATIC)
        self.assertEqual(effect.rgb, (218, 145, 128))
        self.assertEqual(effect.colorful, 0)
        self.assertEqual(effect.brightness, 4)
        self.assertEqual(effect.speed, 2)
        self.assertEqual(effect.direction, 1)
        defaults = theme.build_theme_effect("red")
        self.assertEqual(defaults.brightness, lighting.DEFAULT_BRIGHTNESS)
        self.assertEqual(defaults.speed, lighting.DEFAULT_SPEED)
        self.assertEqual(defaults.direction, lighting.DEFAULT_DIRECTION)


class LightingCliTests(unittest.TestCase):
    def test_lighting_theme_cli(self):
        from ganss_open_driver.ui import build_parser, cmd_lighting_theme

        target = api.LightingTarget("2.4g", usb_devices()[2], profiles.default_profile())
        with tempfile.TemporaryDirectory() as tmp:
            color_path = os.path.join(tmp, "color.txt")
            with open(color_path, "w", encoding="utf-8") as fh:
                fh.write("#DA9180\n")
            args = build_parser().parse_args(["lighting", "theme", "--color-file", color_path])
            self.assertIs(args.func, cmd_lighting_theme)
            with (
                mock.patch.object(api, "find_lighting_target", return_value=target),
                mock.patch.object(api, "set_light") as set_light,
            ):
                self.assertEqual(cmd_lighting_theme(args), 0)
            sent = set_light.call_args.args[0]
            self.assertEqual(sent.rgb, (218, 145, 128))
            self.assertEqual(sent.mode, lighting.MODE_STATIC)
            self.assertEqual(sent.colorful, 0)
            dry_args = build_parser().parse_args(
                ["lighting", "theme", "--color-file", color_path, "--dry-run"]
            )
            with mock.patch.object(api, "find_lighting_target") as finder:
                self.assertEqual(cmd_lighting_theme(dry_args), 0)
            finder.assert_not_called()

    def test_lighting_set_defaults(self):
        from ganss_open_driver.ui import build_parser, cmd_lighting_set

        args = build_parser().parse_args(["lighting", "set", "--color", "ff0000"])
        self.assertIs(args.func, cmd_lighting_set)
        self.assertEqual(args.mode, "auto")
        self.assertEqual(args.color, "ff0000")
        self.assertIsNone(args.effect)
        self.assertIsNone(args.colorful)

    def test_lighting_keys_args(self):
        from ganss_open_driver.ui import build_parser, cmd_lighting_keys

        args = build_parser().parse_args(
            ["lighting", "keys", "--key", "W=ff0000", "--key", "A=00ff00", "--show"]
        )
        self.assertIs(args.func, cmd_lighting_keys)
        self.assertEqual(args.key, ["W=ff0000", "A=00ff00"])
        self.assertTrue(args.show)

    def test_lighting_modes_command(self):
        from ganss_open_driver.ui import build_parser, cmd_lighting_modes

        args = build_parser().parse_args(["lighting", "modes"])
        self.assertIs(args.func, cmd_lighting_modes)

    def test_lighting_off_parser(self):
        from ganss_open_driver.ui import build_parser, cmd_lighting_off

        args = build_parser().parse_args(["lighting", "off", "--mode", "2.4g"])
        self.assertIs(args.func, cmd_lighting_off)
        self.assertEqual(args.mode, "2.4g")

    def test_lighting_keys_merges_local_store(self):
        from ganss_open_driver.ui import build_parser, cmd_lighting_keys

        target = api.LightingTarget("usb", usb_devices()[0], profiles.default_profile())
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}),
            mock.patch.object(api, "find_lighting_target", return_value=target),
            mock.patch.object(api, "apply_per_key_colors", return_value=[]) as apply,
        ):
            args = build_parser().parse_args(["lighting", "keys", "--key", "W=ff0000"])
            self.assertEqual(cmd_lighting_keys(args), 0)
            args = build_parser().parse_args(["lighting", "keys", "--key", "A=00ff00"])
            self.assertEqual(cmd_lighting_keys(args), 0)
            sent = apply.call_args.args[0]
            self.assertEqual(sent[39], (255, 0, 0))
            self.assertEqual(sent[56], (0, 255, 0))
            stored = lighting.load_key_colors()
            self.assertEqual(stored[39], (255, 0, 0))
            self.assertEqual(stored[56], (0, 255, 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
