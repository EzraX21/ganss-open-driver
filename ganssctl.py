#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GANSS GS3108T-PRO 屏幕工具入口。

直接运行本文件即可：

    python3 ganssctl.py                # 交互式菜单
    python3 ganssctl.py list           # 列出设备
    python3 ganssctl.py lcd-upload x.gif

真正的实现位于 ``ganss/`` 包：

    ganss/api.py      高层接口（给其它程序调用）
    ganss/ui.py       命令行与交互界面
    ganss/protocol.py 屏幕协议
    ganss/images.py   纯 Python 图片解码
    ganss/hid.py      HID 抽象层
    ganss/linux_hidraw.py   Linux 原生后端
    ganss/windows_hid.py    Windows 原生后端
"""

import sys

from ganss.ui import main

if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
