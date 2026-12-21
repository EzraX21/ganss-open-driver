# GANSS 屏幕工具 —— Linux 原生版（C + GTK4 + libadwaita）

给 GANSS 带屏键盘的 TFT 屏幕换图（当前真机验证型号：**GS3108T-PRO**，240×135）。
**纯 C，原生 GTK4 界面**，
不依赖 Python、hidapi 或 libusb：设备通过 sysfs 枚举，数据通过 `/dev/hidraw*`
读写，Feature Report 用 `HIDIOCSFEATURE` / `HIDIOCGFEATURE` ioctl。

> 只写屏幕内容，**不刷固件**、不修改官方程序。

> 本原生版支持内置型号表，可用 `--profile GS3108T-PRO` 指定型号。
> 自定义 JSON 型号目前只在 Python 版提供。

---

## 组成

代码分成“提供接口”和“做交互界面”两层：

| 文件 | 作用 |
| --- | --- |
| `src/ganss_open_driver.h` | **公共接口**（`libganss_open_driver`）。任何 C 程序链接即可用，不依赖 GTK。 |
| `src/profiles.c` | 内置型号表（VID/PID、屏幕尺寸、头部长度、最大帧数）。 |
| `src/protocol.c` | 帧缓冲打包、RGB565、有线 / 2.4G 数据包（操作系统无关）。 |
| `src/hid.c` | Linux 原生 HID 后端（sysfs + hidraw + ioctl）。 |
| `src/image.c` | 用 gdk-pixbuf 解码图片并统一成型号屏幕尺寸的 RGB888。 |
| `src/upload.c` | 通道选择与上传流程（有线 / 2.4G）。 |
| `src/lighting.c` | 键盘灯光协议（USB / 2.4G / 逐键 RGB）、模式表与按键表。 |
| `src/cli.c` | 命令行前端 `ganss-open-driver-cli`（脚本化 / 真机验证）。 |
| `src/main.c` | **图形界面** `ganss-open-driver-gtk`（GTK4 + libadwaita）。 |

分层原则与 Python 版一致：`protocol.c` 不碰系统 API，`hid.c` 只做平台 I/O，
`upload.c` 组合二者，界面只负责输入输出。

---

## 依赖

- GCC / Clang（C11）
- `gtk4`、`libadwaita-1`、`gdk-pixbuf-2.0`（用 `pkg-config` 探测）

Arch：

```bash
sudo pacman -S --needed base-devel gtk4 libadwaita gdk-pixbuf2
```

Debian / Ubuntu：

```bash
sudo apt install build-essential libgtk-4-dev libadwaita-1-dev libgdk-pixbuf-2.0-dev
```

---

## 编译

```bash
cd linux-gtk
make            # 生成 ganss-open-driver-gtk（GUI）与 ganss-open-driver-cli（命令行）
make cli        # 只生成命令行版本
```

---

## 安装 udev 规则（让普通用户能读写设备）

```bash
sudo install -m 0644 ../99-ganss-open-driver.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
```

重新插拔键盘 / 接收器后生效。

---

## 使用

### 图形界面

```bash
./ganss-open-driver-gtk
```

界面里：刷新设备 → 选择型号 → 选择图片 → 选择连接方式 → 设置槽位 / 延迟 /
最大帧数 → 开始上传；下方日志会显示每个接口信息和上传结果。

“键盘灯光”区域可以设置灯效模式、颜色、多彩、亮度、速度、方向并应用到键盘，
也可以关闭背光。旧版协议只能写入、不能读取当前灯效；逐键 RGB 请用命令行
`lighting keys`。

安装桌面入口与命令：

```bash
sudo make install          # 装到 /usr/local/bin 与 /usr/local/share/applications
```

### 命令行

```bash
./ganss-open-driver-cli list            # 只列已知型号的设备
./ganss-open-driver-cli list --all      # 列出全部 HID 接口
./ganss-open-driver-cli probe --mode usb --profile GS3108T-PRO
./ganss-open-driver-cli upload 图片.gif --mode usb --slot 1 --profile GS3108T-PRO
./ganss-open-driver-cli upload 图片.png --stretch --dry-run

# 键盘灯光
./ganss-open-driver-cli lighting modes
./ganss-open-driver-cli lighting set --effect breathing --color ff0000 --brightness 5 --speed 3
./ganss-open-driver-cli lighting off
./ganss-open-driver-cli lighting keys --key W=ff0000 --key A=00ff00
./ganss-open-driver-cli lighting keys --show
```

`lighting set` 选项：`--effect`、`--color`、`--colorful`、`--brightness`、
`--speed`、`--direction`、`--mode`、`--profile`。`lighting keys` 支持
`--key KEY=COLOR`、`--all COLOR`、`--clear`、`--show`，仅 USB 有线；本机颜色表
保存在 `~/.config/ganss-open-driver/per-key-colors.txt`。

`upload` 选项：`--mode auto|usb|2.4g`、`--profile 型号`、`--slot N`、
`--delay MS`、`--max-frames N`、`--stretch`、`--no-verify`、`--dry-run`。
`probe` 也支持 `--profile`。不指定 `--profile` 时按设备 VID/PID 自动识别型号。
新增型号时往 `src/profiles.c` 的 `BUILTIN[]` 表里加一条即可。

---

## 在自己的 C 程序里使用

```c
#include "ganss_open_driver.h"

char *err = NULL;

/* 1. 枚举设备 */
ganss_open_driver_device_list list;
if (ganss_open_driver_list_devices(&list, 1, &err) == 0) {
    for (size_t i = 0; i < list.count; i++) {
        char label[160];
        ganss_open_driver_device_label(&list.items[i], label, sizeof(label));
        printf("%s  %s\n", ganss_open_driver_device_name(&list.items[i]), label);
    }
    ganss_open_driver_device_list_free(&list);
}

/* 2. 解码并上传（profile 传 NULL 时按设备 VID/PID 自动识别型号） */
ganss_open_driver_upload_result res;
if (ganss_open_driver_upload_image("animation.gif", "auto", 1, 0,
                       GANSS_OPEN_DRIVER_MAX_FRAMES, 0, 1, NULL,
                       NULL, NULL, &res, &err) == 0) {
    printf("完成：%s 模式，%d 单位，用时 %.1f 秒\n",
           res.mode, res.units, res.seconds);
} else {
    fprintf(stderr, "%s\n", err);
    ganss_open_driver_free_error(&err);
}
```

完整接口见 `src/ganss_open_driver.h`。

---

## 验证状态

| 功能 | 状态 |
| --- | --- |
| 设备枚举 / `list` | ✅ 真机验证 |
| Feature 命令 `04 18` | ✅ 真机验证 |
| 有线模式屏幕上传 | ✅ 真机验证（单帧 + 官方 34 帧 GIF） |
| 2.4G 模式屏幕上传 | ✅ 真机验证（含回显校验） |
| 协议层与 Python 版一致性 | ✅ 缓冲区 SHA256、RGB565、全部数据包逐字节一致 |
| 内置型号表 / `--profile` | ✅ 编译 0 警告，`list --all` / `probe --profile` / `upload --profile` 正常 |
| GIF 帧数与延迟 | ✅ 与 Python 版一致（34 帧，80/90ms） |
| 键盘灯光协议与 CLI | ⚠️ 已编译通过，单元测试未建立，待真机确认灯效 |
