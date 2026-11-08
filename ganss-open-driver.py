#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GANSS 带屏键盘屏幕工具入口。

直接运行本文件即可：

    python3 ganss-open-driver.py                # 交互式菜单
    python3 ganss-open-driver.py list           # 列出设备
    python3 ganss-open-driver.py lcd-upload x.gif

真正的实现位于 ``ganss_open_driver/`` 包：

    ganss_open_driver/api.py      高层接口（给其它程序调用）
    ganss_open_driver/ui.py       命令行与交互界面
    ganss_open_driver/profiles.py 键盘型号参数
    ganss_open_driver/protocol.py 屏幕协议
    ganss_open_driver/images.py   纯 Python 图片解码
    ganss_open_driver/hid.py      HID 抽象层
    ganss_open_driver/linux_hidraw.py   Linux 原生后端
    ganss_open_driver/windows_hid.py    Windows 原生后端
"""

import sys

from ganss_open_driver.ui import main

if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
