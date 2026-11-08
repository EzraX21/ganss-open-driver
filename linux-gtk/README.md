# GANSS 屏幕工具 —— Linux 原生版（C + GTK4 + libadwaita）

给 GANSS GS3108T-PRO 键盘的 240×135 TFT 屏幕换图。**纯 C，原生 GTK4 界面**，
不依赖 Python、hidapi 或 libusb：设备通过 sysfs 枚举，数据通过 `/dev/hidraw*`
读写，Feature Report 用 `HIDIOCSFEATURE` / `HIDIOCGFEATURE` ioctl。

> 只写屏幕内容，**不刷固件**、不修改官方程序。

---

## 组成

代码分成“提供接口”和“做交互界面”两层：

| 文件 | 作用 |
| --- | --- |
| `src/ganss.h` | **公共接口**（`libganss`）。任何 C 程序链接即可用，不依赖 GTK。 |
| `src/protocol.c` | 帧缓冲打包、RGB565、有线 / 2.4G 数据包（操作系统无关）。 |
| `src/hid.c` | Linux 原生 HID 后端（sysfs + hidraw + ioctl）。 |
| `src/image.c` | 用 gdk-pixbuf 解码图片并统一成 240×135 RGB888。 |
| `src/upload.c` | 通道选择与上传流程（有线 / 2.4G）。 |
| `src/cli.c` | 命令行前端 `ganssctl-cli`（脚本化 / 真机验证）。 |
| `src/main.c` | **图形界面** `ganssctl-gtk`（GTK4 + libadwaita）。 |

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
make            # 生成 ganssctl-gtk（GUI）与 ganssctl-cli（命令行）
make cli        # 只生成命令行版本
```

---

## 安装 udev 规则（让普通用户能读写设备）

```bash
sudo install -m 0644 ../99-ganss-hid.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
```

重新插拔键盘 / 接收器后生效。

---

## 使用

### 图形界面

```bash
./ganssctl-gtk
```

界面里：刷新设备 → 选择图片 → 选择连接方式 → 设置槽位 / 延迟 / 最大帧数
→ 开始上传；下方日志会显示每个接口信息和上传结果。

安装桌面入口与命令：

```bash
sudo make install          # 装到 /usr/local/bin 与 /usr/local/share/applications
```

### 命令行

```bash
./ganssctl-cli list
./ganssctl-cli probe --mode usb
./ganssctl-cli upload 图片.gif --mode usb --slot 1
./ganssctl-cli upload 图片.png --stretch --dry-run
```

`upload` 选项：`--mode auto|usb|2.4g`、`--slot N`、`--delay MS`、
`--max-frames N`、`--stretch`、`--no-verify`、`--dry-run`。

---

## 在自己的 C 程序里使用

```c
#include "ganss.h"

char *err = NULL;

/* 1. 枚举设备 */
ganss_device_list list;
if (ganss_list_devices(&list, 1, &err) == 0) {
    for (size_t i = 0; i < list.count; i++) {
        char label[160];
        ganss_device_label(&list.items[i], label, sizeof(label));
        printf("%s  %s\n", ganss_device_name(&list.items[i]), label);
    }
    ganss_device_list_free(&list);
}

/* 2. 解码并上传 */
ganss_upload_result res;
if (ganss_upload_image("animation.gif", "auto", 1, 0, GANSS_MAX_FRAMES,
                       0, 1, NULL, NULL, &res, &err) == 0) {
    printf("完成：%s 模式，%d 单位，用时 %.1f 秒\n",
           res.mode, res.units, res.seconds);
} else {
    fprintf(stderr, "%s\n", err);
    ganss_free_error(&err);
}
```

完整接口见 `src/ganss.h`。

---

## 验证状态

| 功能 | 状态 |
| --- | --- |
| 设备枚举 / `list` | ✅ 真机验证 |
| Feature 命令 `04 18` | ✅ 真机验证 |
| 有线模式屏幕上传 | ✅ 真机验证（单帧 + 官方 34 帧 GIF） |
| 2.4G 模式屏幕上传 | ✅ 真机验证（含回显校验） |
| 协议层与 Python 版一致性 | ✅ 缓冲区 SHA256、RGB565、全部数据包逐字节一致 |
| GIF 帧数与延迟 | ✅ 与 Python 版一致（34 帧，80/90ms） |
