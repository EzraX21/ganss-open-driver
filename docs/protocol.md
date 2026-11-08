# GANSS 带屏键盘屏幕上传协议

这份文档是 **Python**、**Linux（C + GTK4）** 与 **Windows（C# + WPF）** 三套
实现的共同事实来源。内容来自对官方 `DeviceDriver.exe` 的静态分析，属于社区实现。

> 本工具只写屏幕内容，**不刷固件**、不修改官方程序。

---

## 1. 设备识别

GS3108T-PRO 固件借用 Apple 的 VID/PID：

| VID | PID | 含义 |
| --- | --- | --- |
| `0x05AC` | `0x024F` | GS3108T-PRO 键盘（有线 / 2.4G 模式） |
| `0x32C2` | `0x0066` | 2.4G 接收器 |
| `0x0C45` | `0x8009` | Sonix SN8F2250 ISP（固件升级用，本工具不碰） |
| `0x0C45` | `0x8801` | Sonix SN8F2250 ISP（备用） |

判定“厂商接口”的通用条件：`usage_page >= 0xFF00`。多型号支持由三套实现各自的
**内置型号表**描述：Python 的 `ganss_open_driver/profiles.py`、C 的
`linux-gtk/src/profiles.c`、C# 的 `windows-wpf/GanssOpenDriver.Core/Profiles.cs`。
同一组 VID/PID 可能被多个型号共用，这时用产品字符串（Python 的
`product_names`）区分。

### 型号参数

屏幕协议本身是“宽 × 高 × 头部长度 × 最大帧数”参数化的，内置型号的默认值：

| 型号 | 屏幕 | 头部 | 最大帧数 |
| --- | --- | --- | --- |
| GS3108T-PRO | 240×135 | `0x100` | 108 |

新增型号有三种方式：

- 往上面三张内置表里加一条（随代码分发，三套实现都适用）；
- **仅 Python 版**额外支持用 `--profile @型号.json` 加载自定义型号文件，无需改代码；
- 先用 `list --all` 确认设备的 VID/PID、报告长度和产品名，再填表。

无论哪种方式，型号参数都只影响**打包几何**，底层 USB / 2.4G 命令与数据包格式不变。

---

## 2. 长度约定

两种平台的报告长度语义不同，务必注意：

| | Linux（sysfs / `HIDP_CAPS`） | Windows（`*ReportByteLength`） |
| --- | --- | --- |
| 是否含 report ID | **不含** | **含（多 1 字节）** |
| 控制 Feature 通道 | `64` | `0x41 = 65` |
| 批量 Output 通道 | `4096` | `0x1001 = 4097` |
| 2.4G 流通道 | `32 / 32`（入/出） | `33 / 33` |

内部统一使用 **不含 report ID** 的长度。

所有报告都没有 report ID，因此在写缓冲区时首字节固定填 `0x00`（hidraw 语义），
读 Feature 时首字节是 `0x00`，真实数据从第二个字节开始。

---

## 3. 屏幕缓冲区格式

```
偏移 0x000            1 字节    帧数 n（最大 = min(max_frames, head-1, 255)）
偏移 0x001..0x0FF     255 字节  每帧延迟，单位 = 2ms → 写入 max(1, 毫秒/2)（截断到 255）
偏移 0x100 起         每帧 W*H*2 字节，RGB565 小端
```

整体缓冲区长度 = `head + n * (W*H*2)`，空隙以 `0xFF` 填充。GS3108T-PRO 的
`head=0x100`、`W×H=240×135`，所以单帧 64800 字节；自定义型号按 profile 计算。

RGB565 转换（每像素 3 字节 RGB888 → 2 字节小端）：

```
value = ((R & 0xF8) << 8) | ((G & 0xFC) << 3) | (B >> 3)
字节流 = value 低字节, value 高字节
```

---

## 4. 命令封装（Feature 通道）

发送一条命令 = 64 字节载荷，首字节是 magic：

```
[0] = 0x04        magic
[1] = opcode
[2..] = 参数
其余填 0x00
```

响应解析（64 字节，已去掉 report ID）：

```
ok = (len > 3) && resp[0] == 0x04 && resp[3] == 0x01
opcode = resp[1]
```

发送时补首字节 `0x00`（report ID），用 `HIDIOCSFEATURE(65)`；
读取时用 `HIDIOCGFEATURE(65)`，取 `buf[1..64]`。

---

## 5. 有线（USB）上传

```
1. Feature 0x18                                        准备
2. Feature 0x72 <slot> 00 00 00 00 <lo> <hi>           上传参数（块数，16 位小端，最多 5 字节保留）
   等 20ms
3. 向“批量通道”连续写 4096 字节 × 块数，最后一块用 0xFF 补齐
   每写一块后读一次（丢弃）输入报告，超时 300ms
4. Feature 0x02                                        结束
```

块数 `blocks = ceil(data_len / 4096)`。

关键接口特征：控制 = Feature 64 字节，批量 = Output 4096 字节。

---

## 6. 2.4G 上传

使用 32 字节厂商接口（`usage_page=0xFF60, usage=0x0061`）。

```
头部包   7F 03 00 <slot> <count_lo> <count_mid> <count_hi> ...checksum
数据包   80 <idx_lo> <idx_mid> <28 字节数据> ...checksum
```

- `count = ceil(data_len / 28)`
- 数据包不足 28 字节时用 `0xFF` 补齐到第 31 字节
- 每个包的 `payload[31] = sum(payload[0..30]) & 0xFF`
- 每发一包后，设备会回显前 3 字节；工具默认校验回显（最多重试 20 次、每次 5ms），
  失败立即中止（`--no-verify` 可关闭）
- 每包之间 `sleep 2ms`

---

## 7. 图片处理（各平台用自带图像库）

- Linux：`gdk-pixbuf`（GIF 动画 / PNG / JPEG / WebP / BMP 等）
- Windows：WPF 的 `BitmapDecoder`（GIF / PNG / JPEG / BMP / TIFF 等）

统一输出 profile 指定分辨率的 RGB888 帧（GS3108T-PRO 为 240×135）：

- **保持比例**（默认）：按 `scale = min(W/w, H/h)` 缩放，居中，四周用黑边填充
- **拉伸铺满**：直接缩放到 W×H
- **透明**：与黑底合成
- **延迟**：GIF 用文件自带的每帧延迟；PNG 等静态图用 100ms；可用“统一延迟”覆盖

---

## 8. 已真机验证

- Linux 有线：`04 18` → `04 72` → 4096 字节块 → `04 02`，全部 `status=01`。
- Linux 2.4G：逐包回显校验通过。
- 多型号框架：Python 单元测试覆盖型号查询、自定义 JSON、缓冲区校验、通道选择。
- Windows：待真机验证。
