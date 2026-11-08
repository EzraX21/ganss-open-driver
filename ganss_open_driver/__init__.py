"""GANSS 带屏键盘屏幕工具的核心包。

模块划分：

    profiles.py       键盘型号参数（VID/PID、屏幕尺寸、帧数上限）
    protocol.py       屏幕上传协议（与平台无关）
    images.py         纯 Python 的 GIF/PNG 解码与缩放
    hid.py            HID 抽象层与设备信息
    linux_hidraw.py   Linux 原生后端（sysfs + /dev/hidraw + ioctl）
    windows_hid.py    Windows 原生后端（SetupAPI + hid.dll）
    api.py            面向使用者的高层接口
    ui.py             命令行与交互式终端界面
"""

__version__ = "2.1.0"
__all__ = ["__version__"]
