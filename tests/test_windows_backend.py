#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 后端的结构冒烟测试（可以在 Linux / macOS 上运行）。

真实的 ``windows_hid`` 只能在 Windows 上导入，因为它需要 ``ctypes.WinDLL``。
这个脚本用假的 kernel32 / hid / setupapi 替换掉这些 DLL，从而在没有 Windows
的机器上检查：

* SetupAPI 路径解析与接口号提取
* ``_inspect`` 在读写打开失败时回退到 0 访问权限
* Windows caps 长度 → 内部“不含 report ID”长度的换算
* Overlapped 读写时 report ID 的补齐与剥离
* Feature 通道的缓冲区长度

它不能替代真机测试，但能在改动 Windows 代码后快速发现结构性问题。

用法::

    python3 tests/test_windows_backend.py
"""

import ctypes
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

calls = []


class Func:
    def __init__(self, name, fn=None):
        self.name = name
        self.fn = fn
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        calls.append((self.name, args))
        if self.fn:
            return self.fn(*args)
        return 0


class Dll:
    def __init__(self, name):
        self.name = name
        self.funcs = {}

    def __getattr__(self, item):
        if item.startswith("_"):
            raise AttributeError(item)
        if item not in self.funcs:
            self.funcs[item] = Func(self.name + "!" + item)
        return self.funcs[item]


# 必须在导入 windows_hid 之前替换掉 WinDLL
ctypes.WinDLL = lambda name, use_last_error=False: Dll(name)
ctypes.get_last_error = lambda: 0

import ganss_open_driver.windows_hid as wh  # noqa: E402

kernel32, hid, setupapi = wh.kernel32, wh.hid, wh.setupapi
FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else "  " + detail))
    if not cond:
        FAILS.append(name)


# ---------------------------------------------------------------- 基本解析
check("interface mi_03", wh._interface_number(
    r"\\?\hid#vid_05ac&pid_024f&mi_03#7&1&0&0000#{x}") == 3)
check("interface 无 mi_", wh._interface_number(
    r"\\?\hid#vid_32c2&pid_0066#7&1&0&0000#{x}") == -1)

# ---------------------------------------------------------------- 详情路径
PATH = (r"\\?\hid#vid_05ac&pid_024f&mi_03"
        r"#7&1f2e3d4c&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}")


def detail(hdev, did, buf, size, req, devinfo):
    ctypes.memmove(ctypes.addressof(buf) + 4, PATH,
                   (len(PATH) + 1) * ctypes.sizeof(ctypes.c_wchar))
    return 1


setupapi.SetupDiGetDeviceInterfaceDetailW.fn = detail
got = wh._interface_detail_path(1, wh.SP_DEVICE_INTERFACE_DATA())
check("detail path", got == PATH, repr(got))

# ---------------------------------------------------------------- _inspect
open_calls = []


def create_file(path, access, share, sa, disp, flags, templ):
    open_calls.append((access, flags))
    # 第一次（读写）失败，第二次（0 访问）成功，模拟系统独占的键盘接口
    if len(open_calls) == 1:
        return 0
    return 0x1234


def get_attrs(handle, ptr):
    a = ptr._obj
    a.VendorID = 0x05AC
    a.ProductID = 0x024F
    return 1


def get_preparsed(handle, ptr):
    ptr._obj.value = 0x5000
    return 1


def get_caps(preparsed, ptr):
    c = ptr._obj
    c.UsagePage = 0xFF13
    c.Usage = 0x0001
    c.InputReportByteLength = 65
    c.OutputReportByteLength = 65
    c.FeatureReportByteLength = 65
    return 0


def get_product(handle, buf, size):
    buf.value = "SONiX GS3108T-PRO"
    return 1


kernel32.CreateFileW.fn = create_file
hid.HidD_GetAttributes.fn = get_attrs
hid.HidD_GetPreparsedData.fn = get_preparsed
hid.HidP_GetCaps.fn = get_caps
hid.HidD_GetProductString.fn = get_product
hid.HidD_FreePreparsedData.fn = lambda p: 1

info = wh._inspect(PATH)
check("inspect 返回对象", info is not None)
check("inspect vid/pid", info.vid == 0x05AC and info.pid == 0x024F)
check("inspect iface", info.interface == 3, str(info.interface))
check("inspect usage", info.usage_page == 0xFF13 and info.usage == 1)
check("inspect 长度去 report ID",
      (info.report_in, info.report_out, info.report_feat) == (64, 64, 64),
      str((info.report_in, info.report_out, info.report_feat)))
check("inspect 回退到 0 访问", info.extra["query_only"] is True)
check("inspect 第二次访问权限为 0", open_calls[1][0] == 0, str(open_calls))
check("inspect product", info.product == "SONiX GS3108T-PRO")

# ---------------------------------------------------------------- 枚举
def enum_iface(hdev, devinfo, guid, index, did):
    return 1 if index == 0 else 0


setupapi.SetupDiGetClassDevsW.fn = lambda *a: 0x777
setupapi.SetupDiEnumDeviceInterfaces.fn = enum_iface
setupapi.SetupDiDestroyDeviceInfoList.fn = lambda h: 1
open_calls.clear()
devices = wh.enumerate_devices()
check("enumerate 数量", len(devices) == 1, str(len(devices)))
if devices:
    check("enumerate 路径", devices[0].path == PATH, devices[0].path)

# ---------------------------------------------------------------- Raw 读写
events = []


def create_event(sa, manual, initial, name):
    return 0x9000 + len(events)


def write_file(handle, buf, length, written_ptr, ov_ptr):
    written_ptr._obj.value = length
    events.append(("write", length))
    return 1


def read_file(handle, buf, length, got_ptr, ov_ptr):
    # 模拟 2.4G：33 字节输入报告，首字节是 report ID 0
    data = b"\x00" + bytes(range(32))
    ctypes.memmove(buf, data, len(data))
    got_ptr._obj.value = len(data)
    events.append(("read", length))
    return 1


kernel32.CreateEventW.fn = create_event
kernel32.CloseHandle.fn = lambda h: 1
kernel32.WriteFile.fn = write_file
kernel32.ReadFile.fn = read_file
kernel32.WaitForSingleObject.fn = lambda h, ms: wh.WAIT_OBJECT_0
kernel32.GetOverlappedResult.fn = lambda h, ov, got, wait: 1
kernel32.CancelIoEx.fn = lambda h, ov: 1

ch = wh.WindowsRawChannel(PATH, input_len=33)
ch.write(b"\x7f" + bytes(31))
check("raw 写入补 report ID", events[-1] == ("write", 33), str(events[-1]))
data = ch.read(32, 100)
check("raw 读取剥离 report ID",
      data == bytes(range(32)), "%d 字节 %s" % (len(data), data[:4].hex()))
ch.close()

# ---------------------------------------------------------------- Feature
feature_events = []


def set_feature(handle, buf, length):
    feature_events.append(("set", buf, length))
    return 1


def get_feature(handle, buf, length):
    buf.raw = b"\x00" + b"\x04\x18\x00\x01" + bytes(60)
    feature_events.append(("get", length))
    return 1


hid.HidD_SetFeature.fn = set_feature
hid.HidD_GetFeature.fn = get_feature
kernel32.CreateFileW.fn = lambda *a: 0x1234
fc = wh.WindowsFeatureChannel(PATH)
fc.send_payload(b"\x04\x18" + bytes(62))
check("feature SetFeature 长度 65",
      feature_events[-1] == ("set", b"\x00\x04\x18" + bytes(62), 65),
      repr(feature_events[-1][2]))
resp = fc.get_payload()
check("feature GetFeature 去 report ID", resp[:4] == b"\x04\x18\x00\x01",
      resp[:4].hex())
fc.close()

print()
if FAILS:
    print("失败：", FAILS)
    sys.exit(1)
print("全部通过")
