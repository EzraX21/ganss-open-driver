#!/usr/bin/env python3
# -*- coding: utf-8 -*-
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

from ganss_open_driver import api, profiles, protocol  # noqa: E402
from ganss_open_driver.hid import DeviceInfo  # noqa: E402


def make_device(vid, pid, interface, usage_page, report_in, report_out,
                report_feat, product, path=None):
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
        make_device(0x05AC, 0x024F, 3, 0xFF13, 64, 64, 64,
                    "SONiX GS3108T-PRO", "/dev/hidraw10"),
        make_device(0x05AC, 0x024F, 2, 0xFF68, 64, 4096, 0,
                    "SONiX GS3108T-PRO", "/dev/hidraw9"),
        make_device(0x05AC, 0x024F, 3, 0xFF60, 32, 32, 0,
                    "GS3108T-PRO 2.4G", "/dev/hidraw5"),
        make_device(0x32C2, 0x0066, 0, 0x0001, 6, 1, 0,
                    "2.4G Wireless", "/dev/hidraw0"),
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
        self.assertEqual(profiles.device_name(0x05AC, 0x024F),
                         "GANSS GS3108T-PRO")

    def test_for_device_product_disambiguation(self):
        first = profiles.DeviceProfile(
            key="MODEL-A", name="Model A", usb=(0x05AC, 0x024F),
            product_names=("MODEL-A",))
        second = profiles.DeviceProfile(
            key="MODEL-B", name="Model B", usb=(0x05AC, 0x024F),
            product_names=("MODEL-B",))
        device = make_device(0x05AC, 0x024F, 0, 0xFF00, 0, 0, 0,
                             "SONiX MODEL-B")
        with mock.patch.object(profiles, "BUILTIN_PROFILES", (first, second)):
            self.assertIs(profiles.for_device(device), second)
        with mock.patch.object(profiles, "BUILTIN_PROFILES", (first, second)):
            self.assertIs(profiles.for_device(make_device(
                0x05AC, 0x024F, 0, 0xFF00, 0, 0, 0, "unknown")), first)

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
            profiles.DeviceProfile(key="x", name="x", head=0x20,
                                   max_frames=108)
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
        data, frames = protocol.build_screen_buffer(
            [frame_a, frame_b], [100, 50])
        self.assertEqual(frames, 2)
        self.assertEqual(len(data), 0x100 + 2 * 64800)
        self.assertEqual(data[0], 2)
        self.assertEqual(data[1], 50)   # 100 ms / 2
        self.assertEqual(data[2], 25)   # 50 ms / 2
        self.assertEqual(data[0x100:0x104], b"\x00\x00\x00\x00")

    def test_build_custom_profile_and_truncate(self):
        prof = profiles.DeviceProfile(
            key="SMALL", name="Small", screen_width=8, screen_height=4,
            max_frames=3, head=0x10)
        frame = bytes([255, 0, 0]) * (8 * 4)
        data, frames = protocol.build_screen_buffer(
            [frame, frame, frame, frame], [10, 20, 30, 40], profile=prof)
        self.assertEqual(frames, 3)
        self.assertEqual(len(data), 0x10 + 3 * 8 * 4 * 2)
        self.assertEqual(data[0], 3)
        self.assertEqual(data[1], 5)

    def test_build_rejects_wrong_frame_size(self):
        prof = profiles.DeviceProfile(
            key="SMALL", name="Small", screen_width=8, screen_height=4,
            max_frames=3, head=0x10)
        with self.assertRaises(ValueError):
            protocol.build_screen_buffer([bytes(10)], [100], profile=prof)
        with self.assertRaises(ValueError):
            protocol.build_screen_buffer([], [], profile=prof)

    def test_validate_screen_buffer(self):
        prof = profiles.default_profile()
        data, frames = protocol.build_screen_buffer(
            [bytes(240 * 135 * 3)], [100])
        protocol.validate_screen_buffer(data, frames, prof)
        with self.assertRaises(ValueError):
            protocol.validate_screen_buffer(data[:-1], frames, prof)
        with self.assertRaises(ValueError):
            protocol.validate_screen_buffer(data, frames + 1, prof)


class TargetTests(unittest.TestCase):
    def setUp(self):
        self._patch = mock.patch.object(api.hid, "enumerate_devices",
                                        return_value=usb_devices())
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
            key="WANTED", name="Wanted", usb=(0x1111, 0x2222),
            screen_width=160, screen_height=96, max_frames=30, head=0x80)
        devices = [
            make_device(0x1111, 0x2222, 3, 0xFF13, 64, 64, 64, "WANTED"),
            make_device(0x1111, 0x2222, 2, 0xFF68, 64, 4096, 0, "WANTED"),
            make_device(0x05AC, 0x024F, 3, 0xFF13, 64, 64, 64, "OTHER"),
        ]
        with mock.patch.object(api.hid, "enumerate_devices",
                               return_value=devices):
            target = api.find_screen_target("usb", profile=wanted)
        self.assertIs(target.profile, wanted)
        self.assertEqual(target.ctrl.vid, 0x1111)
        self.assertEqual(target.bulk.report_out, 4096)

    def test_unknown_fallback(self):
        devices = [
            make_device(0xDEAD, 0xBEEF, 3, 0xFF13, 64, 64, 64, "UNKNOWN"),
            make_device(0xDEAD, 0xBEEF, 2, 0xFF68, 64, 4096, 0, "UNKNOWN"),
        ]
        with mock.patch.object(api.hid, "enumerate_devices",
                               return_value=devices):
            target = api.find_screen_target("auto")
        self.assertEqual(target.mode, "usb")
        self.assertEqual(target.profile, profiles.default_profile())

    def test_not_found(self):
        with mock.patch.object(api.hid, "enumerate_devices",
                               return_value=[]):
            with self.assertRaises(api.DeviceNotFound):
                api.find_screen_target("auto")
            with self.assertRaises(api.DeviceNotFound):
                api.find_screen_target("usb")
            with self.assertRaises(api.DeviceNotFound):
                api.find_screen_target("2.4g")

    def test_upload_screen_uses_detected_profile(self):
        custom = profiles.DeviceProfile(
            key="CUSTOM", name="Custom", usb=(0x1111, 0x2222),
            screen_width=160, screen_height=96, max_frames=30, head=0x80)
        target = api.ScreenTarget(
            "usb", usb_devices()[0], usb_devices()[1], custom)
        seen = {}

        def fake_build(image, **kwargs):
            seen["profile"] = kwargs["profile"]
            return b"data", 1, [100]

        def fake_upload(target_arg, data, frames, delays, **kwargs):
            seen["target"] = target_arg
            return api.UploadResult(
                mode=target_arg.mode, frames=frames, delays=delays,
                data_len=len(data), slot=kwargs["slot"], seconds=0.0,
                units=1, unit_name="块", profile=target_arg.profile)

        with mock.patch.object(api, "find_screen_target", return_value=target), \
                mock.patch.object(api, "build_payload_from_image",
                                  side_effect=fake_build), \
                mock.patch.object(api, "_upload_to_target",
                                  side_effect=fake_upload):
            result = api.upload_screen("x.png", slot=1)
        self.assertIs(seen["profile"], custom)
        self.assertIs(seen["target"], target)
        self.assertIs(result.profile, custom)

    def test_upload_buffer_profile_mismatch(self):
        custom = profiles.DeviceProfile(
            key="CUSTOM", name="Custom", usb=(0x1111, 0x2222),
            screen_width=160, screen_height=96, max_frames=30, head=0x80)
        target = api.ScreenTarget(
            "usb", usb_devices()[0], usb_devices()[1], custom)
        data, frames = protocol.build_screen_buffer(
            [bytes(240 * 135 * 3)], [100])
        with self.assertRaises(ValueError):
            api.upload_buffer(data, frames, [100], target=target)


class UdevTests(unittest.TestCase):
    def test_generated_rules_match_repository_file(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(root, "99-ganss-open-driver.rules")
        with open(path, "r", encoding="utf-8") as fh:
            actual = [line for line in fh.read().splitlines()
                      if line.startswith("SUBSYSTEM==")]
        expected = [line for line in api.udev_rules().splitlines()
                    if line.startswith("SUBSYSTEM==")]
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
        args = build_parser().parse_args(["list", "--all", "--profile",
                                          "GS3108T-PRO"])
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
