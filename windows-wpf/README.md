# GANSS 屏幕工具 —— Windows 原生版（C# + WPF）

给 GANSS 带屏键盘的 TFT 屏幕换图（当前真机验证型号：**GS3108T-PRO**，240×135）。
**纯 .NET，原生 WPF 界面**，
不依赖 Python、hidapi、pywin32 或 libusb：设备通过 SetupAPI 枚举，报告通过
`hid.dll` 的 `HidD_SetFeature` / `HidD_GetFeature`，批量数据通过 `kernel32` 的
`ReadFile` / `WriteFile`（Overlapped I/O 实现超时）。

> 只写屏幕内容，**不刷固件**、不修改官方程序。

> 本原生版支持内置型号表，可用 `--profile GS3108T-PRO` 指定型号。
> 自定义 JSON 型号目前只在 Python 版提供。

---

## 组成

代码分成“提供接口”和“做交互界面”两层：

| 项目 | 作用 |
| --- | --- |
| `GanssOpenDriver.Core` | **核心库**（提供接口）。不含界面，可被任何 .NET 程序引用。 |
| ├ `Profiles.cs` | 内置型号表（VID/PID、屏幕尺寸、头部长度、最大帧数）。 |
| ├ `Protocol.cs` | 帧缓冲打包、RGB565、有线 / 2.4G 数据包（平台无关）。 |
| ├ `Lighting.cs` | 键盘灯光协议（模式 / 颜色 / 逐键 RGB，纯协议层）。 |
| ├ `Hid.cs` | Windows 原生 HID 后端（SetupAPI + hid.dll + kernel32）。 |
| ├ `Images.cs` | 用 WPF `BitmapDecoder` 解码图片并统一成型号屏幕尺寸的 RGB888。 |
| └ `Api.cs` | 高层接口 `ListDevices` / `FindTarget` / `UploadImage` / `SendCommand` / `SetLight`。 |
| `GanssOpenDriver.Wpf` | **图形界面**（WPF 窗口）。 |
| `GanssOpenDriver.Cli` | 命令行前端 `ganss-open-driver`（脚本化 / 真机验证）。 |
| `GanssOpenDriver.Tests` | 协议层回归测试（纯 `net8.0`，任何平台可跑）。 |

---

## 依赖

- **.NET SDK 8.0** 或更高（`dotnet build` / `dotnet run` 需要 SDK，不是只装运行库）
- Windows 10 / 11（x64 或 x86）

> 界面使用 WPF，**运行时必须在 Windows 上**。核心库中的 `Protocol.cs` 与
> `Hid.cs` 没有界面依赖，可在 Linux/macOS 上交叉编译做语法检查（见下）。

---

## 编译与运行

```powershell
cd windows-wpf

# 图形界面
dotnet run --project GanssOpenDriver.Wpf

# 命令行
dotnet run --project GanssOpenDriver.Cli -- list
dotnet run --project GanssOpenDriver.Cli -- probe
dotnet run --project GanssOpenDriver.Cli -- upload 图片.gif --mode usb --slot 1

# 只编译
dotnet build -c Release
```

发布成独立可执行文件（不需要目标机装 .NET）：

```powershell
dotnet publish GanssOpenDriver.Wpf -c Release -r win-x64 --self-contained true `
    -p:PublishSingleFile=true
```

### 在 Linux / CI 上做语法检查

WPF 官方不支持在非 Windows 上运行，但可以交叉编译验证代码能过编译：

```bash
dotnet build GanssOpenDriver.sln          # Directory.Build.props 已设 EnableWindowsTargeting
dotnet test  GanssOpenDriver.Tests        # 纯 net8.0，任何平台可跑
```

---

## 使用

### 图形界面

```
dotnet run --project GanssOpenDriver.Wpf
```

刷新设备 → 选择型号 → 选择图片 → 选择连接方式 → 设置槽位 / 延迟 / 最大帧数
→ 开始上传。

“键盘灯光”区域可以设置灯效模式、颜色、多彩、亮度、速度、方向并应用到键盘，
也可以关闭背光。旧版协议只能写入、不能读取当前灯效；逐键 RGB 请用命令行
`lighting keys`。

### 命令行

```powershell
ganss-open-driver list                          # 只列已知型号的设备
ganss-open-driver list --all                    # 列出全部 HID 接口
ganss-open-driver probe --mode usb --profile GS3108T-PRO
ganss-open-driver upload 图片.gif --mode auto --slot 1 --profile GS3108T-PRO
ganss-open-driver upload 图片.png --stretch --dry-run

# 键盘灯光
ganss-open-driver lighting modes
ganss-open-driver lighting set --effect breathing --color ff0000 --brightness 5 --speed 3
ganss-open-driver lighting off
ganss-open-driver lighting keys --key W=ff0000 --key A=00ff00
ganss-open-driver lighting keys --show
```

`lighting set` 选项：`--effect`、`--color`、`--colorful`、`--brightness`、
`--speed`、`--direction`、`--mode`、`--profile`。`lighting keys` 支持
`--key KEY=COLOR`、`--all COLOR`、`--clear`、`--show`，仅 USB 有线；本机颜色表
保存在 `%APPDATA%\ganss-open-driver\per-key-colors.json`。

`upload` 选项：`--mode auto|usb|2.4g`、`--profile 型号`、`--slot N`、
`--delay MS`、`--max-frames N`、`--stretch`、`--no-verify`、`--dry-run`。
`probe` 也支持 `--profile`。不指定 `--profile` 时按设备 VID/PID 自动识别型号。
新增型号时往 `GanssOpenDriver.Core/Profiles.cs` 的 `Builtin` 表里加一条即可。

---

## 在自己的 .NET 程序里使用

```csharp
using GanssOpenDriver.Core;

// 1. 枚举设备
foreach (var d in Api.ListDevices())
    Console.WriteLine($"{d.Name}  {d.Label}  {d.Path}");

// 2. 找上传通道
Api.FindTarget("auto", out var ctrl, out var bulk);

// 3. 解码 + 上传
var result = Api.UploadImage("animation.gif", mode: "auto", slot: 1,
    progress: (stage, done, total) => Console.WriteLine($"{stage} {done}/{total}"));
Console.WriteLine($"{result.Mode} 模式，{result.Units} {result.UnitName}，{result.Seconds:F1}s");

// 4. 发送底层命令
using var ch = Hid.OpenFeature(ctrl.Path);
Api.SendCommand(ch, 0x18, ReadOnlySpan<byte>.Empty, out var resp);
Console.WriteLine(Convert.ToHexString(resp));
```

完整接口见 `GanssOpenDriver.Core/Api.cs` 与 `GanssOpenDriver.Core/Hid.cs`。

---

## 验证状态

| 功能 | 状态 |
| --- | --- |
| 三个工程编译 | ✅ Linux 交叉编译通过（0 警告 0 错误） |
| 协议层回归测试 | ✅ 8/8 通过，与已验证的 Python 实现逐字节一致 |
| 内置型号表 / `--profile` | ✅ 编译 0 警告，`list --all` / `probe --profile` / `upload --profile` 已接线 |
| 设备枚举 / `list` | ⚠️ 已实现，待 Windows 真机验证 |
| 有线模式屏幕上传 | ⚠️ 已实现，待 Windows 真机验证 |
| 2.4G 模式屏幕上传 | ⚠️ 已实现，待 Windows 真机验证 |
| 图片解码（GIF / PNG / …） | ⚠️ 用系统 `BitmapDecoder`，待真机验证 |
| 键盘灯光（USB / 2.4G / 逐键） | ⚠️ 已实现并补协议测试，当前环境无 dotnet 未编译运行 |

协议本身（帧缓冲、RGB565、有线与 2.4G 数据包、校验和）已由 `GanssOpenDriver.Tests`
对照真机验证过的 Python 实现逐字节确认；剩下待验证的是 Windows 端的
SetupAPI / hid.dll / kernel32 调用，以及 WPF 的图片解码与渲染。
