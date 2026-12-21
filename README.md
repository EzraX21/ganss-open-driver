# ganss-open-driver

在 **Linux** 和 **Windows** 上给 GANSS 带屏键盘的 TFT 屏幕换图（当前真机验证型号：**GS3108T-PRO**，240×135），
**不刷固件、不使用 Wine、不修改官方 Windows 程序**，只调用固件里已有的 HID 接口。

工具用 Python 标准库实现，两个平台各自走原生 HID API：

| 平台 | 设备枚举 | Feature 通道 | 批量 / 流式通道 |
| --- | --- | --- | --- |
| Linux | sysfs（`/sys/class/hidraw`） | `/dev/hidraw*` + `HIDIOCSFEATURE` / `HIDIOCGFEATURE` | `read()` / `write()` + `select()` |
| Windows | SetupAPI | `hid.dll` 的 `HidD_SetFeature` / `HidD_GetFeature` | `kernel32` 的 `ReadFile` / `WriteFile`（Overlapped I/O） |

> 协议来自对官方 `DeviceDriver.exe` 的静态分析，属于社区实现。
> **Linux 的有线模式与 2.4G 模式均已在本机真机验证；Windows 后端已实现，但尚未在真机上验证。**

---

## 三种实现

仓库里有三套实现，协议完全一致（同一份事实来源：`docs/protocol.md`）：

| 实现 | 语言 / 界面 | 入口 | 说明 |
| --- | --- | --- | --- |
| **Python 版** | Python 3 标准库，命令行 + 中文交互菜单 | `ganss-open-driver.py` | 参考实现，支持多型号 / 自定义型号，Linux 真机验证最完整 |
| **Linux 原生版** | C + GTK4 + libadwaita，原生图形界面 | `linux-gtk/` | 不依赖 Python；另有 `ganss-open-driver-cli` |
| **Windows 原生版** | C# + WPF（.NET 8），原生图形界面 | `windows-wpf/` | 不依赖 Python；另有 `ganss-open-driver` 命令行 |

三套实现都支持**内置型号表**（当前为 GS3108T-PRO），并可用 `--profile` 指定
型号。**Python 版**还支持用 JSON 文件描述尚未内置的型号；C/GTK 与 C#/WPF 新增
型号时需要修改各自的 `profiles.c` / `Profiles.cs` 表。

后两套是“一个文件提供接口、一个文件做交互界面”的标准分层：

- 提供接口：`linux-gtk/src/ganss_open_driver.h`（C 库）、`windows-wpf/GanssOpenDriver.Core`（C# 类库）。
- 做交互界面：`linux-gtk/src/main.c`（GTK 窗口）、`windows-wpf/GanssOpenDriver.Wpf`（WPF 窗口）。

各自的编译与使用见 [`linux-gtk/README.md`](linux-gtk/README.md) 与
[`windows-wpf/README.md`](windows-wpf/README.md)。本文档其余部分描述 Python 版。


---

## 目录

- [功能](#功能)
- [工作原理](#工作原理)
- [三种实现](#三种实现)
- [平台与依赖](#平台与依赖)
- [安装](#安装)
- [快速开始](#快速开始)
- [命令参考](#命令参考)
- [图片要求](#图片要求)
- [Python API](#python-api)
- [项目结构](#项目结构)
- [协议参考](#协议参考)
- [回滚与安全](#回滚与安全)
- [常见问题](#常见问题)
- [验证状态](#验证状态)
- [开发](#开发)
- [许可](#许可)

---

## 功能

- **屏幕换图**：把 GIF / PNG 上传到键盘 TFT，支持多帧动画与逐帧延迟。
- **键盘灯光**：设置灯效模式（1..20）、颜色、多彩、亮度、速度、方向，支持关闭背光；
  USB 有线与 2.4G 都支持，逐键 RGB 仅支持 USB 有线。
- **多型号**：内置 GS3108T-PRO；用 `--profile` 选择型号，或用 JSON 文件描述
  尚未内置的型号（VID/PID、屏幕尺寸、缓冲区头部、最大帧数）。
- **两种连接方式**：有线 USB（4096 字节批量通道）与 2.4G（32 字节流式通道）。
- **纯标准库**：GIF / PNG 由内置解码器处理，不需要 Pillow、ImageMagick 或 hidapi。
- **原生 HID**：Linux 直接操作 `/dev/hidraw*`，Windows 直接调用 `hid.dll` / `kernel32`。
- **交互式界面**：不带参数运行会进入中文菜单，适合日常使用。
- **命令行**：`list` / `probe` / `raw` / `init` / `lcd-upload` / `lighting` / `udev` / `profiles`，方便脚本化。
- **安全回滚**：保留上传官方示例 GIF 的入口；上传前可 `--dry-run` 检查数据。

---

## 支持型号

| 型号 | 有线 VID/PID | 2.4G VID/PID | 屏幕 | 最大帧数 | 状态 |
| --- | --- | --- | --- | --- | --- |
| **GS3108T-PRO** | `05ac:024f` | `05ac:024f`（键盘）/ `32c2:0066`（接收器） | 240×135 | 108 | ✅ Linux 真机验证 |

```bash
python3 ganss-open-driver.py profiles                 # 查看内置型号
python3 ganss-open-driver.py lcd-upload x.gif --profile GS3108T-PRO
```

### 添加尚未内置的型号

准备一个 JSON 文件（字段含义见下表），然后用 `--profile @文件` 加载：

```json
{
  "key": "MY-KEYBOARD",
  "name": "My GANSS Keyboard",
  "usb": "05ac:024f",
  "wireless": "05ac:024f",
  "receiver": "32c2:0066",
  "product_names": ["MY-KEYBOARD"],
  "screen_width": 240,
  "screen_height": 135,
  "max_frames": 108,
  "head": 256
}
```

```bash
python3 ganss-open-driver.py lcd-upload x.gif --profile @my-keyboard.json
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `key` | 是 | 稳定标识，命令行里显示的名字 |
| `name` | 是 | 展示名 |
| `usb` / `wireless` / `receiver` | 否 | `"05ac:024f"` 或 `[0x05ac, 0x024f]` |
| `product_names` | 否 | 产品字符串关键字；同一 VID/PID 有多个型号时用来区分 |
| `screen_width` / `screen_height` | 否 | 屏幕分辨率，默认 240×135 |
| `max_frames` | 否 | 最大帧数，默认 108；不能超过 `head - 1` 和 255 |
| `head` | 否 | 缓冲区头部长度，默认 256（`0x100`）；不能小于 2 |

如果不确定 VID/PID 或报告长度，先运行 `python3 ganss-open-driver.py list --all`
查看当前接口。自定义型号只影响**打包参数**，底层 USB / 2.4G 协议必须与
GS3108T-PRO 兼容。

---

## 工作原理

键盘屏幕的内容由固件从一块 **RGB565 帧缓冲区** 读取。官方配置工具把图片编码成
这块缓冲区，再通过 HID 接口写进键盘。本工具复现的就是最后这一步。

### 屏幕缓冲区格式

```
偏移 0x000        1 字节     帧数 n（最大 108）
偏移 0x001..0x0FF 255 字节   每帧延迟，单位 2ms（写入 max(1, 毫秒/2)）
偏移 0x100 起     每帧 W×H×2 字节，RGB565 小端（默认 240×135）
```

RGB565 转换：

```
value = ((R & 0xF8) << 8) | ((G & 0xFC) << 3) | (B >> 3)
字节流 = value 的低字节, 高字节
```

### 有线模式（USB）

控制通道是 `FeatureReportByteLength = 0x41`（64 字节）的厂商接口，
批量通道是 `OutputReportByteLength = 0x1001`（4096 字节）的厂商接口。

```
Feature 0x18                                     准备
Feature 0x72 <slot> 00 00 00 00 <lo> <hi>        上传参数（块数）
批量写 4096 字节 × 块数（最后一块用 0xFF 补齐）
Feature 0x02                                     结束
```

### 2.4G 模式

使用 32 字节的厂商接口（`ff60:0061`），先发一个头部包，再逐包发送数据：

```
头部  7F 03 00 <slot> <count_lo> <count_mid> <count_hi> ... <checksum>
数据  80 <idx_lo> <idx_mid> <28 字节数据> <checksum>
```

每个包的 `payload[31] = sum(payload[0:31]) & 0xFF`。写入后设备会回显前 3 字节，
工具默认校验回显，失败立即中止（`--no-verify` 可关闭）。

---

## 平台与依赖

### 共同要求

- Python **3.9+**（不需要任何 pip 包）
- 键盘 / 接收器已连接

### Linux

- 内核自带 `hidraw`（现代发行版默认开启）
- 可选的 udev 规则，让普通用户读写 `/dev/hidraw*`
- 无需 `libhidapi`、`pyusb` 或 root 权限

### Windows

- Windows 10 / 11（x64 或 x86）
- 无需安装驱动，系统自带 HID 驱动
- 无需 hidapi、pywin32、libusb

> 图片解码：内置 GIF / PNG 解码器覆盖了屏幕动画的绝大多数场景。
> 如需上传 JPEG / WebP / BMP，可安装 [ImageMagick](https://imagemagick.org/) 作为回退。

---

## 安装

### 1. 获取代码

```bash
git clone <本仓库地址> ganss-open-driver
cd ganss-open-driver
```

也可以直接复制目录，工具没有安装步骤，`python3 ganss-open-driver.py` 即可运行。

### 2. 安装 udev 规则（仅 Linux）

```bash
sudo install -m 0644 99-ganss-open-driver.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
```

重新插拔键盘 / 接收器后，`python3 ganss-open-driver.py list` 应显示：

```
0660 uid=0 gid=<wheel 组的 GID> 可读=True 可写=True
```

规则内容：

```udev
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="05ac", ATTRS{idProduct}=="024f", MODE="0660", GROUP="wheel"
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0c45", ATTRS{idProduct}=="8009", MODE="0660", GROUP="wheel"
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0c45", ATTRS{idProduct}=="8801", MODE="0660", GROUP="wheel"
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="32c2", ATTRS{idProduct}=="0066", MODE="0660", GROUP="wheel"
```

规则由型号表自动生成；新增型号后重新运行 `python3 ganss-open-driver.py udev`
即可。需要换用户组时用 `udev --group <组名>`。

> 规则把设备分给 `wheel` 组。若你的用户不在 `wheel` 组，请改成自己的组，
> 或改用 `TAG+="uaccess"`（需要 systemd-logind 正常工作）。

### 3. 可选：安装为命令

```bash
python3 -m pip install --user .
ganss-open-driver --help
```

安装后可以直接使用 `ganss-open-driver` 代替 `python3 ganss-open-driver.py`。

---

## 快速开始

### 交互式界面（推荐）

```bash
python3 ganss-open-driver.py
```

```
==============================================================
 GANSS 带屏键盘屏幕工具  v2.1.0
 只修改 TFT 屏幕图片，不刷固件、不改原 Windows 程序
==============================================================

  当前连接：有线 / USB

  1  查看设备与接口
  2  探测控制通道
  3  上传图片到屏幕
  4  恢复官方示例
  5  显示 udev 规则
  6  查看支持的型号
  7  设置键盘灯光
  8  设置单键颜色
  9  列出灯效模式
  0  退出
```

选择 `3`，按提示输入图片路径、连接方式、槽位和延迟即可。上传过程会显示进度条、
速度和剩余时间。选择 `7` 设置灯效模式 / 颜色 / 亮度 / 速度 / 方向，选择 `8`
设置逐键 RGB（仅 USB 有线）。

### 命令行

```bash
# 查看设备
python3 ganss-open-driver.py list

# 上传一张图（自动识别有线 / 2.4G）
python3 ganss-open-driver.py lcd-upload my_image.png

# 上传 GIF，保留 GIF 自带的逐帧延迟
python3 ganss-open-driver.py lcd-upload animation.gif

# 强制使用有线模式
python3 ganss-open-driver.py lcd-upload animation.gif --mode usb

# 强制使用 2.4G 模式
python3 ganss-open-driver.py lcd-upload animation.gif --mode 2.4g

# 只生成数据、不上传（调试）
python3 ganss-open-driver.py lcd-upload animation.gif --dry-run --save out.bin

# 设置键盘灯光（自动识别有线 / 2.4G）
python3 ganss-open-driver.py lighting set --effect breathing --color ff0000 --brightness 5 --speed 3

# 查看可用灯效模式
python3 ganss-open-driver.py lighting modes

# 关闭背光
python3 ganss-open-driver.py lighting off

# 设置逐键 RGB（仅 USB 有线，颜色表保存在本机）
python3 ganss-open-driver.py lighting keys --key W=ff0000 --key A=00ff00
```

---

## 命令参考

### `tui`

显式进入交互式菜单，等价于不带任何参数运行 `python3 ganss-open-driver.py`。

```bash
python3 ganss-open-driver.py tui
```

### `list`

列出已知设备的 HID 接口、usage、报告长度和节点权限。

```bash
python3 ganss-open-driver.py list          # 只列已知型号的设备
python3 ganss-open-driver.py list --all    # 列出全部 HID 接口（排查未知型号）
```

`--all` 会显示所有厂商接口，便于确认尚未内置型号的 VID/PID 与报告长度。

### `probe`

向厂商自定义接口发送只读命令 `04 18`，找出真正有应答的控制通道。

```bash
python3 ganss-open-driver.py probe
python3 ganss-open-driver.py probe --iface 3
```

### `raw`

发送任意 `0x04` 命令并读取响应，用于协议调试。

```bash
python3 ganss-open-driver.py raw 0x18 --path /dev/hidraw10
python3 ganss-open-driver.py raw 0x72 "01 00 00 00 00 00 10 00" --path /dev/hidraw10
python3 ganss-open-driver.py raw 0x18 --no-read --path /dev/hidraw10
```

> 同一个接口号可能对应多个 HID 设备（例如 `if=3` 同时出现在 2.4G 和有线
> 控制通道上），因此 `raw` / `init` 在匹配到多个设备时会报错并列出候选，
> 此时请用 `--path` 指定具体节点。

### `init`

执行官方工具的握手序列：`0x18 → 0x13 → 0x02 → 0xF0`。

```bash
python3 ganss-open-driver.py init
```

### `lcd-upload`

```text
usage: ganss-open-driver.py lcd-upload [-h] [--mode {auto,usb,2.4g}]
                              [--profile PROFILE] [--slot SLOT]
                              [--delay DELAY] [--max-frames MAX_FRAMES]
                              [--stretch] [--no-verify] [--dry-run]
                              [--save FILE]
                              image
```

| 参数 | 说明 |
| --- | --- |
| `image` | 图片路径，支持 GIF / PNG；安装 ImageMagick 后支持更多格式 |
| `--mode` | `auto`（默认）、`usb`、`2.4g` |
| `--slot` | 屏幕槽位，默认 `1` |
| `--delay` | 统一帧延迟（毫秒）；默认使用 GIF 自带延迟 |
| `--profile` | 型号，默认 `GS3108T-PRO`；也支持 `@my-keyboard.json` |
| `--max-frames` | 最大帧数，默认按型号（GS3108T-PRO 为 `108`） |
| `--stretch` | 拉伸铺满型号分辨率；默认保持比例并加黑边 |
| `--no-verify` | 2.4G 模式不校验设备回显（不推荐） |
| `--dry-run` | 只生成数据，不连接设备 |
| `--save FILE` | 把生成的 RGB565 缓冲区保存到文件 |

### `profiles`

列出内置型号表（key、展示名、VID/PID、屏幕尺寸、最大帧数），也就是 `--profile`
可以接受的型号名。

```bash
python3 ganss-open-driver.py profiles
```

### `udev`

打印 udev 规则，便于 `sudo tee` 安装。

```bash
python3 ganss-open-driver.py udev | sudo tee /etc/udev/rules.d/99-ganss-open-driver.rules
```

### `lighting`

设置键盘 RGB 灯效。旧版官方驱动协议只能写入，**不能读取键盘当前灯效**，所以
`lighting set` 未指定的字段使用默认值（静态恒亮、红色、亮度 5、速度 3、方向 0、多彩关闭）。

```bash
python3 ganss-open-driver.py lighting modes
python3 ganss-open-driver.py lighting set --effect breathing --color ff0000 \
    --brightness 5 --speed 3 --direction 0 --colorful 0 --mode 2.4g
python3 ganss-open-driver.py lighting off
python3 ganss-open-driver.py lighting theme --dry-run
python3 ganss-open-driver.py lighting theme
python3 ganss-open-driver.py lighting keys --key W=ff0000 --key Space=00ff00
python3 ganss-open-driver.py lighting keys --all ff0000
python3 ganss-open-driver.py lighting keys --clear
python3 ganss-open-driver.py lighting keys --show
```

`set` 选项：`--effect`（模式编号 / 英文 key / 中文名，见 `lighting modes`）、
`--color`（`#rrggbb`、`r,g,b` 或颜色名）、`--colorful`（0/1）、`--brightness`（0..5）、
`--speed`（0..5）、`--direction`（0..3）、`--mode auto|usb|2.4g`、`--profile`、`--json`。

`keys` 选项：`--key KEY=COLOR`（可重复，按键名不区分大小写，也可用 `#记录编号`）、
`--all COLOR`、`--clear`、`--show`、`--mode`、`--profile`、`--json`。逐键 RGB 仅支持
USB 有线；本机颜色表保存在 `~/.config/ganss-open-driver/per-key-colors.json`。

`theme` 读取桌面主题已经提取好的壁纸颜色，把它设为键盘的静态单色灯效：
优先读取 `~/.local/state/quickshell/user/generated/color.txt`（matugen 的共享源颜色），
文件不存在或暂时无效时回退到同目录 `colors.json` 的 `primary`。可用 `--color-file`
指定其它颜色文件，`--dry-run` 只读取不写键盘，`--brightness` / `--speed` /
`--direction` 覆盖默认值。仓库里的 `systemd/` 提供用户级 path + service 单元：
`ganss-keyboard-theme.path` 监听 `color.txt` 变化，`ganss-keyboard-theme.service`
在登录时执行一次，两者一起启用。安装示例（仓库不在 `~/project/ganss-open-driver`
时同步修改单元里的路径）：

```bash
mkdir -p ~/.config/systemd/user
cp systemd/ganss-keyboard-theme.service systemd/ganss-keyboard-theme.path ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now ganss-keyboard-theme.service ganss-keyboard-theme.path
systemctl --user status ganss-keyboard-theme.service
```

---

## 图片要求

- 目标分辨率由型号决定；GS3108T-PRO 为 **240×135**（16:9）。
- 默认按比例缩放并居中，空白处填黑；`--stretch` 会强制拉伸。
- GIF 最大帧数由型号决定；GS3108T-PRO 为 **108 帧**，超出部分会被截断。
- 帧延迟写入固件时单位是 2ms，因此实际延迟会向下取整到 2ms 的倍数。
- GIF 的透明像素保留上一帧内容（第一帧为背景色）；PNG 的 alpha 通道与黑底合成。
- 内置解码器支持：
  - GIF87a / GIF89a（含透明、局部调色板、隔行、disposal）
  - PNG（灰度 / RGB / 调色板 / 灰度+Alpha / RGBA，1/2/4/8/16 位，Adam7 隔行）

---

## Python API

`ganss_open_driver/api.py` 是与界面无关的高层接口，可以直接在其它程序里调用：

```python
from ganss_open_driver import api

# 1. 列出设备
for dev in api.list_devices():
    print(dev.label(), dev.path, dev.report_in, dev.report_out, dev.report_feat)

# 2. 找上传通道（同时确定型号）
target = api.find_screen_target("auto")
print(target.mode, target.profile.key, target.ctrl.path, target.bulk.path if target.bulk else None)

# 3. 上传图片（profile=None 表示自动识别型号）
result = api.upload_screen(
    "animation.gif",
    mode="auto",
    slot=1,
    delay=None,  # None = 使用 GIF 自带延迟
    stretch=False,
    profile=None,  # 也可以传 profiles.load_profile_file("my.json")
    progress=lambda stage, done, total: print(stage, done, total),
)
print(result.mode, result.frames, result.units, result.seconds)

# 3b. 如果已经自己打包好了缓冲区，可以直接上传（避免重复解码图片）
data, frames, delays = api.build_payload_from_image("animation.gif")
result = api.upload_buffer(data, frames, delays, mode="auto", slot=1)

# 3c. 自定义型号（不修改代码）
from ganss_open_driver import profiles

prof = profiles.load_profile_file("my-keyboard.json")
data, frames, delays = api.build_payload_from_image("animation.gif", profile=prof)
result = api.upload_buffer(data, frames, delays, mode="auto", slot=1, profile=prof)

# 4. 发送底层命令
dev = api.pick_device(path="/dev/hidraw10")
ok, request, response = api.send_command(dev, 0x18)
print(ok, response.hex())

# 5. 键盘灯光（旧协议只能写入）
from ganss_open_driver import lighting

effect = lighting.LightEffect(
    mode=lighting.resolve_mode("breathing"),
    red=255,
    green=0,
    blue=0,
    colorful=0,
    brightness=5,
    speed=3,
    direction=0,
)
api.set_light(effect, mode="auto")
api.set_led_effect(effect_mode="static", color="#00ff00", brightness=4)

# 逐键 RGB（仅 USB 有线，颜色表保存在本机 JSON）
colors = lighting.apply_key_updates(
    lighting.load_key_colors(), {lighting.resolve_key("W"): lighting.Rgb(255, 0, 0)}
)
api.apply_per_key_colors(colors)
lighting.save_key_colors(colors)
```

主要异常：

| 异常 | 含义 |
| --- | --- |
| `api.DeviceNotFound` | 没有找到设备或对应通道 |
| `api.UploadError` | 设备拒绝了命令 / 回显校验失败 |
| `hid.HidError` | HID 打开或读写失败 |
| `images.ImageError` | 图片格式或数据无法解码 |

---

## 项目结构

```
.
├── ganss-open-driver.py               # Python 版入口（薄封装）
├── pyproject.toml            # 可选的 pip 安装配置
├── 99-ganss-open-driver.rules        # Linux udev 规则
├── README.md
├── .gitignore
├── .github/
│   └── workflows/            # CI（每次提交编译测试）+ Release（打 tag 自动打包）
├── docs/
│   └── protocol.md           # 三套实现共同的协议事实来源
├── samples/
│   └── README.md             # 官方示例 GIF 的放置说明
├── systemd/                  # 桌面主题颜色同步的用户级 systemd 单元
│   ├── ganss-keyboard-theme.path
│   └── ganss-keyboard-theme.service
├── tests/
│   ├── test_windows_backend.py   # 用假 DLL 检查 Windows 后端结构
│   └── test_python_core.py       # 型号、协议、通道选择、CLI 回归测试
├── ganss_open_driver/                    # Python 版
│   ├── __init__.py           # 版本号
│   ├── profiles.py           # 键盘型号参数（VID/PID、屏幕尺寸、帧数）
│   ├── protocol.py           # 屏幕协议、帧缓冲、数据包（平台无关）
│   ├── lighting.py           # 键盘灯光协议（USB / 2.4G / 逐键 RGB）
│   ├── theme.py              # 读取桌面主题提取的壁纸颜色
│   ├── images.py             # 纯 Python GIF/PNG 解码与缩放
│   ├── hid.py                # HID 抽象层、设备信息、命令收发
│   ├── linux_hidraw.py       # Linux 原生后端
│   ├── windows_hid.py        # Windows 原生后端
│   ├── api.py                # 高层接口（给其它程序调用）
│   └── ui.py                 # 命令行 + 交互式界面
├── linux-gtk/                # Linux 原生版（C + GTK4）
│   ├── src/ganss_open_driver.h           # 公共接口（libganss_open_driver）
│   ├── src/ganss_open_driver_internal.h  # 内部共享声明
│   ├── src/profiles.c        # 键盘型号参数（VID/PID、屏幕尺寸、帧数）
│   ├── src/protocol.c        # 协议（平台无关）
│   ├── src/hid.c             # Linux HID 后端
│   ├── src/image.c           # gdk-pixbuf 解码
│   ├── src/upload.c          # 通道选择与上传
│   ├── src/lighting.c        # 键盘灯光协议与按键表
│   ├── src/cli.c             # 命令行 ganss-open-driver-cli
│   ├── src/main.c            # GTK4 图形界面
│   └── Makefile
└── windows-wpf/              # Windows 原生版（C# + WPF）
    ├── GanssOpenDriver.Core/        # 核心库（提供接口）
    │   ├── Profiles.cs              # 键盘型号参数（VID/PID、屏幕尺寸、帧数）
    │   └── Lighting.cs              # 键盘灯光协议（纯协议层）
    ├── GanssOpenDriver.Wpf/         # WPF 图形界面
    ├── GanssOpenDriver.Cli/         # 命令行 ganss-open-driver
    └── GanssOpenDriver.Tests/       # 协议层回归测试
```

分层原则：

- `protocol.py` / `images.py` 不碰操作系统。
- `hid.py` 只定义接口，`linux_hidraw.py` / `windows_hid.py` 提供实现。
- `api.py` 组合协议与后端，不打印任何界面文本。
- `ui.py` 只负责输入输出，不直接操作设备。

---

## 协议参考

以下内容来自对 `DeviceDriver.exe` 的静态分析，供调试与二次开发参考。

### Feature 命令

```
65 字节缓冲区
[0]      report ID = 0x00（内核/驱动会去掉）
[1..64]  64 字节载荷
          载荷[0] = 0x04
          载荷[1] = opcode
          载荷[2..] = 参数
响应载荷[3] == 0x01 表示成功
```

常用命令：

| opcode | 作用 |
| --- | --- |
| `0x18` | 查询 / 握手（只读，可用于探测通道） |
| `0x13` | 初始化参数 |
| `0x02` | 读取设备信息 / 结束上传 |
| `0x72` | 有线模式上传参数 |
| `0xF0` | 结束握手 |

### 设备识别

| 通道 | 条件 |
| --- | --- |
| 控制通道 | 厂商 usage page，`FeatureReportByteLength = 0x41`（原始 64 字节） |
| 批量通道 | 厂商 usage page，`OutputReportByteLength = 0x1001`（原始 4096 字节） |
| 2.4G 通道 | 厂商 usage page，输入 / 输出均为 32 字节 |

Linux 的 sysfs 报告长度不含 report ID，Windows 的 `HIDP_CAPS` 长度含一个
report ID 字节；工具内部统一换算成“不含 report ID”的长度再比较。

### 缓冲区布局

```
0x000  frames
0x001  delay[0]
...
0x0FF  delay[254]
0x100  frame[0] RGB565 (W*H*2 字节；默认 240×135 时为 64800)
0x100 + W*H*2  frame[1]
...
```

### 键盘灯光

- USB 有线：`usage_page=0xFF13`，64 字节 Feature，序列 `04 18 → 04 13 → 灯效数据包 → 04 02 → 04 F0`
- 2.4G：`usage_page=0xFF60`，32 字节 Output，帧 `05 10 00 mode R G B ... AA 55 ... checksum`
- 逐键 RGB：仅 USB 有线，`04 23` + 9 × 64 字节，144 条 `[key_index][R][G][B]` 记录
- 完整字节布局与模式表见 [`docs/protocol.md`](docs/protocol.md) 第 9 节

---

## 回滚与安全

- 工具**只写屏幕图片槽位**，不触碰固件、不修改键盘配置。
- 上传前可以先跑 `--dry-run --save out.bin`，确认帧数、延迟和缓冲区大小。
- 如果屏幕内容异常，重新上传官方示例即可恢复。
- 官方示例 `0.gif` 位于 Windows 配置工具的
  `gif/GS3108T-PRO/0.gif`（240×135，34 帧）。把它放到
  `samples/official.gif`，交互菜单的“恢复官方示例”就会自动使用它：

  ```bash
  mkdir -p samples
  cp /path/to/DeviceDriver/gif/GS3108T-PRO/0.gif samples/official.gif
  python3 ganss-open-driver.py lcd-upload samples/official.gif
  ```

- **不要在固件升级过程中断电**。本工具不包含固件升级功能；如果将来使用官方
  升级工具，请务必在有线 / USB 模式下进行（官方说明的要求）。

---

## 常见问题

### `list` 里权限是 `可读=False 可写=False`

udev 规则没有生效。重新安装规则并插拔设备：

```bash
sudo udevadm control --reload-rules
sudo udevadm trigger
```

或临时用 `sudo` 运行（不推荐长期这样）。

### `probe` 对某些接口返回 `Broken pipe`

正常现象。那些接口没有 Feature Report（例如纯输入接口），
`HIDIOCGFEATURE` 会返回 `EPIPE`。只有控制通道会返回 `04 18 00 01`。

### 找不到有线模式通道

确认：

1. 键盘处于**有线 / USB** 模式，而不是 2.4G 或蓝牙；
2. `list` 中出现 `ff13:0001`（Feature 64）和 `ff68:0061`（Output 4096）；
3. 数据线支持数据传输，不是纯充电线。

### 找不到 2.4G 通道

确认接收器已连接，且键盘切到 2.4G 模式；`list` 中应出现
`ff60:0061` 且报告长度为 `I32/O32`。

### 上传成功但屏幕没变化

- 确认槽位（`--slot`）与键盘当前显示的槽位一致；
- 尝试重新上传并观察进度是否真的走完；
- 部分固件版本可能需要断开重连后刷新屏幕。

### 2.4G 上传很慢

2.4G 通道每包只有 28 字节，并且默认校验回显，2MB 的 34 帧 GIF 需要
数千个包。这是协议限制；有线模式会快很多。

### Windows 上打不开设备

- 关闭可能占用 HID 的软件（官方配置工具、键盘宏软件等）；
- 确认没有以兼容模式运行；
- 如果仍失败，用 `python ganss-open-driver.py list` 查看是否枚举到了设备。

---

## 验证状态

| 功能 | Linux | Windows |
| --- | --- | --- |
| 设备枚举 / `list` | ✅ 真机验证 | ⚠️ 已实现，未真机验证 |
| Feature 命令 `04 18` | ✅ 真机验证 | ⚠️ 已实现，未真机验证 |
| 有线模式屏幕上传 | ✅ 真机验证（单帧 + 4 帧动画） | ⚠️ 已实现，未真机验证 |
| 2.4G 模式屏幕上传 | ✅ 真机验证（含回显校验） | ⚠️ 已实现，未真机验证 |
| 内置 GIF 解码 | ✅ 与 ImageMagick 逐字节一致 | ✅ 同一份代码 |
| 内置 PNG 解码 | ✅ 多种格式与 ImageMagick 逐字节一致 | ✅ 同一份代码 |
| 多型号 / 自定义型号 | ✅ 单元测试 + 本机枚举验证 | ✅ 同一份代码 |
| 键盘灯光（USB 灯效） | ⚠️ 已实现，待有线模式真机验证 | ⚠️ 已实现，未真机验证 |
| 键盘灯光（2.4G 灯效） | ⚠️ 已写入设备，待目视确认灯效变化 | ⚠️ 已实现，未真机验证 |
| 逐键 RGB（仅 USB） | ⚠️ 已实现，待有线模式真机验证 | ⚠️ 已实现，未真机验证 |

Windows 后端在没有 Windows 机器的环境下用 `tests/test_windows_backend.py`
（假的 kernel32 / hid / setupapi）做过结构冒烟测试，覆盖枚举、权限回退、
report ID 处理和 Feature 缓冲区长度；但这不能替代真机验证。

两套原生实现的验证情况：

| 功能 | Linux 原生版（C/GTK4） | Windows 原生版（C#/WPF） |
| --- | --- | --- |
| 编译 | ✅ 通过（0 警告 0 错误） | ⚠️ 当前环境无 dotnet，未编译 |
| 协议层与 Python 版一致性 | ✅ 灯光模式 / 本机颜色表命令已运行 | ⚠️ 新增测试未运行 |
| 设备枚举 / 探测 | ✅ 真机验证 | ⚠️ 待真机验证 |
| 有线模式上传 | ✅ 真机验证 | ⚠️ 待真机验证 |
| 2.4G 模式上传 | ✅ 真机验证 | ⚠️ 待真机验证 |
| 键盘灯光 | ⚠️ 已实现并编译，待真机确认 | ⚠️ 已实现，未编译未真机验证 |

已验证的测试素材：

- 官方 `0.gif`：240×135、34 帧、延迟 80/90ms，解码结果与 ImageMagick 完全一致。
- 自绘 4 帧动画：红/绿/蓝/黄编号 + 移动白条，有线模式上传后屏幕正常轮播。

---

## 开发

### 运行测试

仓库没有引入测试框架，可以直接用 Python 做快速自检：

```bash
# 语法检查
python3 -m compileall -q ganss_open_driver ganss-open-driver.py tests

# Python 核心回归测试（型号、协议、通道选择、CLI）
python3 tests/test_python_core.py

# Windows 后端结构冒烟测试（不需要 Windows）
python3 tests/test_windows_backend.py

# 列出设备
python3 ganss-open-driver.py list

# 只读探测
python3 ganss-open-driver.py probe

# 生成缓冲区但不连接设备
python3 ganss-open-driver.py lcd-upload samples/official.gif --dry-run --save /tmp/out.bin
```

原生实现：

```bash
# Linux（C + GTK4）
cd linux-gtk && make

# Windows（C# + WPF）——在 Windows 上运行；Linux 上可交叉编译做语法检查
cd windows-wpf
dotnet build GanssOpenDriver.sln      # 需要 .NET SDK 8+
dotnet test  GanssOpenDriver.Tests    # 协议层回归测试（纯 net8.0，任何平台可跑）
```

### 持续集成与自动打包

仓库使用 GitHub Actions：

- **CI**（[`.github/workflows/ci.yml`](.github/workflows/ci.yml)）：每次 push / PR 分别编译并测试三套实现
  （Python 打包 + 冒烟测试、Linux C 编译 + 0 警告要求、Windows C# 编译 + 回归测试）。
- **Release**（[`.github/workflows/release.yml`](.github/workflows/release.yml)）：推送形如 `v2.0.0` 的
  tag 时，自动打包三套实现并创建一个附带上达产物的 GitHub Release。

发布流程：

```bash
# 1. 先把版本号改好（tag 必须与 pyproject.toml 的 version 一致）
#    编辑 pyproject.toml 与 ganss_open_driver/__init__.py 的版本号

# 2. 打 tag 并推送，剩下交给 CI
git tag v2.1.0
git push origin v2.1.0
```

每次发布会产出：

| 产物 | 内容 |
| --- | --- |
| `ganss-open-driver-<版本>-source.tar.gz` | 完整源码（`git archive`） |
| `ganss-open-driver-<版本>.tar.gz` / `*.whl` | Python 包（sdist + wheel） |
| `ganss-open-driver-linux-x86_64-<版本>.tar.gz` | Linux 预编译二进制（含 `.desktop` 与 udev 规则，解到 `/` 即可） |
| `ganss-open-driver-windows-win-x64-<版本>.zip` | Windows 自包含单文件（GUI + CLI，无需装 .NET） |
| `ganss-open-driver-windows-win-arm64-<版本>.zip` | 同上，ARM64 |

> Linux 预编译包在 Ubuntu 24.04 上构建（glibc 2.39 / GTK 4.14）。其它发行版请用源码自行编译，
> 见 [`linux-gtk/README.md`](linux-gtk/README.md)。

本地手动打包（与 CI 相同的命令）：

```bash
# Python
python3 -m build

# Linux：组装可安装目录
make -C linux-gtk clean all
make -C linux-gtk install DESTDIR=/tmp/stage PREFIX=/usr

# Windows：自包含单文件
dotnet publish windows-wpf/GanssOpenDriver.Wpf -c Release -r win-x64 \
    --self-contained true -p:PublishSingleFile=true
```

### 添加新平台

实现 `ganss_open_driver/hid.py` 中的三个函数即可：

```python
def enumerate_devices() -> list[DeviceInfo]: ...
def open_feature(path: str) -> FeatureChannel: ...
def open_raw(path: str, input_len: int = 0) -> RawChannel: ...
```

然后在 `hid.get_backend()` 里注册。

### 调试协议

```bash
# 查看原始收发（用 list 里看到的实际节点）
python3 ganss-open-driver.py raw 0x18 --path /dev/hidraw10

# 有线模式手动上传参数
python3 ganss-open-driver.py raw 0x72 "01 00 00 00 00 00 10 00" --path /dev/hidraw10
```

---

## 许可

本项目目前未指定开源许可证。协议信息来自对官方工具的静态分析，
代码为独立实现；如需公开分发，请自行选择合适的许可证，并注意
官方固件、示例 GIF 等资源的版权。

---

## 致谢

- GANSS 官方配置工具 `DeviceDriver.exe`（协议分析对象）
- [ImageMagick](https://imagemagick.org/)（仅作为非 GIF/PNG 格式的可选回退）
- Linux `hidraw` 与 Windows HID 文档
