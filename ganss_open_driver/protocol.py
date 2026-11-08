# -*- coding: utf-8 -*-
"""GANSS 带屏键盘屏幕上传协议。

这一层不依赖任何操作系统 API，只负责把“帧”打包成固件认识的字节流，
以及生成有线 / 2.4G 两种通道需要的命令与数据包。

屏幕缓冲区格式（来自官方 DeviceDriver.exe 与 rgb-keyboard.xml）::

    偏移 0x000            1 字节   帧数 n
    偏移 0x001..0x0FF     255 字节 每帧延迟，单位 = 2ms
    偏移 0x100 起         每帧 W*H*2 字节，RGB565 小端（默认 240*135）

有线模式（USB 批量通道）::

    Feature 0x18                                  准备
    Feature 0x72 <slot> 00 00 00 00 <blocks_lo> <blocks_hi>
    写 4096 字节 × blocks 到批量通道（最后一块用 0xFF 补齐）
    Feature 0x02                                  结束

2.4G 模式（32 字节厂商通道）::

    头部包  7F 03 00 <slot> <count_lo> <count_mid> <count_hi> ...
    数据包  80 <idx_lo> <idx_mid> <28 字节数据> <checksum>
    每个包的 payload[31] = sum(payload[0:31]) & 0xFF
"""

from __future__ import annotations

from typing import Iterable, NamedTuple, Sequence

from . import profiles

# --------------------------------------------------------------------------
# 设备与屏幕参数
# --------------------------------------------------------------------------

# 屏幕尺寸等型号相关参数集中在 profiles.py；这里保留默认型号的取值，
# 供不关心多型号的调用方直接使用。真正打包时按传入的 profile 走。
SCREEN_W = 240
SCREEN_H = 135
SCREEN_MAX_FRAMES = 108
FRAME_BYTES = SCREEN_W * SCREEN_H * 2      # 64800
SCREEN_HEAD = 0x100

MAGIC = 0x04
PAYLOAD_LEN = 64
REPORT_LEN = 65                            # 含 report ID

USB_CHUNK = 4096
STREAM_PACKET = 28

# 设备 VID/PID 与展示名统一放在 profiles.py，protocol.py 不再重复维护。

# 有线模式各通道的识别条件。sysfs / HIDP_CAPS 里的长度不含 report ID，
# Windows 的 *ReportByteLength 会多一个 report ID 字节：
#   控制通道 FeatureReportByteLength = 0x41   → 64 字节
#   批量通道 OutputReportByteLength  = 0x1001 → 4096 字节
CTRL_FEATURE_LEN = 64
BULK_OUTPUT_LEN = 4096
STREAM_LEN = 32


class Response(NamedTuple):
    ok: bool
    opcode: int
    request: bytes
    response: bytes


# --------------------------------------------------------------------------
# 命令封装
# --------------------------------------------------------------------------

def make_payload(opcode: int, params: bytes | str = b"",
                 size: int = PAYLOAD_LEN) -> bytes:
    """生成 64 字节 Feature 载荷（不含 report ID）。"""
    if isinstance(params, str):
        params = bytes.fromhex(params.replace(" ", ""))
    payload = bytes([MAGIC, opcode]) + bytes(params)
    if len(payload) > size:
        raise ValueError("载荷超长：%d > %d" % (len(payload), size))
    return payload + bytes(size - len(payload))


def parse_response(resp: bytes) -> Response:
    """把 64 字节响应载荷解释成 Response。"""
    ok = len(resp) > 3 and resp[0] == MAGIC and resp[3] == 0x01
    opcode = resp[1] if len(resp) > 1 else -1
    return Response(ok=ok, opcode=opcode, request=b"", response=bytes(resp))


def describe_response(resp: bytes) -> str:
    if not resp:
        return "空响应"
    fields = []
    if len(resp) > 0:
        fields.append("magic=%02x" % resp[0])
    if len(resp) > 1:
        fields.append("opcode=%02x" % resp[1])
    if len(resp) > 3:
        fields.append("status=%02x(%s)" % (resp[3], "OK" if resp[3] == 1 else "?"))
    return "  ".join(fields)


def hexdump(data: bytes, prefix: str = "") -> str:
    return prefix + " ".join("%02x" % b for b in data)


# --------------------------------------------------------------------------
# 像素与帧缓冲
# --------------------------------------------------------------------------

def rgb_to_565(rgb: bytes | bytearray) -> bytes:
    """RGB888（每像素 3 字节）转 RGB565 小端字节串。"""
    if len(rgb) % 3:
        raise ValueError("RGB 数据长度必须是 3 的倍数")
    out = bytearray(len(rgb) // 3 * 2)
    j = 0
    for i in range(0, len(rgb), 3):
        v = ((rgb[i] & 0xF8) << 8) | ((rgb[i + 1] & 0xFC) << 3) | (rgb[i + 2] >> 3)
        out[j] = v & 0xFF
        out[j + 1] = v >> 8
        j += 2
    return bytes(out)


def delay_to_byte(delay_ms: int) -> int:
    """毫秒延迟 → 固件使用的 2ms 单位，至少为 1。"""
    return max(1, min(255, int(delay_ms) // 2))


def build_screen_buffer(frames: Sequence[bytes],
                        delays: Sequence[int],
                        profile: profiles.DeviceProfile | None = None,
                        max_frames: int | None = None) -> tuple[bytes, int]:
    """把若干 RGB 帧打包成完整屏幕缓冲区。

    ``profile`` 决定屏幕尺寸、缓冲区头部长度与帧数上限（见
    :mod:`ganss_open_driver.profiles`）。``max_frames`` 会覆盖 profile
    里的上限。

    返回 ``(缓冲区字节, 实际帧数)``。超过上限的帧会被截断。
    """
    if profile is None:
        profile = profiles.default_profile()

    width = int(profile.screen_width)
    height = int(profile.screen_height)
    head = int(profile.head)
    frame_bytes = profile.frame_bytes
    if max_frames is None:
        max_frames = profile.max_frames
    max_frames = int(max_frames)
    if max_frames < 1:
        raise ValueError("max_frames 必须大于 0")
    # 帧数同时受三个上限约束：调用方、profile、延迟表空间。
    max_frames = min(max_frames, profile.max_frames, head - 1, 255)
    if len(frames) > max_frames:
        frames = frames[:max_frames]
        delays = delays[:max_frames]
    n = len(frames)
    if n == 0:
        raise ValueError("没有可上传的帧")

    for frame in frames:
        if len(frame) != width * height * 3:
            raise ValueError("帧大小错误：%d（应为 %d）"
                             % (len(frame), width * height * 3))

    total = profile.buffer_len(n)
    buf = bytearray(b"\xff" * total)
    buf[0] = n
    for i in range(n):
        ms = delays[i] if i < len(delays) else 100
        buf[1 + i] = delay_to_byte(ms)
    off = head
    for frame in frames:
        buf[off:off + frame_bytes] = rgb_to_565(frame)
        off += frame_bytes
    return bytes(buf), n


def validate_screen_buffer(data: bytes, frames: int,
                           profile: profiles.DeviceProfile) -> None:
    """检查已打包的缓冲区是否与型号参数匹配，不匹配时抛 ``ValueError``。"""
    if frames < 1:
        raise ValueError("帧数必须大于 0")
    expected = profile.buffer_len(frames)
    if len(data) != expected:
        raise ValueError(
            "缓冲区长度 %d 与型号 %s 不匹配（%d 帧应为 %d 字节，%dx%d）"
            % (len(data), profile.key, frames, expected,
               profile.screen_width, profile.screen_height))
    if data[0] != frames:
        raise ValueError("缓冲区帧数字节是 %d，与传入的 %d 不一致"
                         % (data[0], frames))


# --------------------------------------------------------------------------
# 有线模式
# --------------------------------------------------------------------------

def usb_block_count(data_len: int) -> int:
    return (data_len + USB_CHUNK - 1) // USB_CHUNK


def usb_upload_params(slot: int, blocks: int) -> bytes:
    """Feature 0x72 的参数：槽位 + 5 字节保留 + 16 位块数。"""
    return bytes([slot & 0xFF]) + b"\x00" * 5 + bytes(
        [blocks & 0xFF, (blocks >> 8) & 0xFF])


def pad_usb_data(data: bytes) -> bytes:
    blocks = usb_block_count(len(data))
    return data + b"\xff" * (blocks * USB_CHUNK - len(data))


# --------------------------------------------------------------------------
# 2.4G 模式
# --------------------------------------------------------------------------

def stream_packet_count(data_len: int) -> int:
    return (data_len + STREAM_PACKET - 1) // STREAM_PACKET


def _checksum(payload: bytearray) -> None:
    payload[31] = sum(payload[:31]) & 0xFF


def stream_header(slot: int, count: int) -> bytes:
    pkt = bytearray(32)
    pkt[0] = 0x7F
    pkt[1] = 0x03
    pkt[2] = 0x00
    pkt[3] = slot & 0xFF
    pkt[4] = count & 0xFF
    pkt[5] = (count >> 8) & 0xFF
    pkt[6] = (count >> 16) & 0xFF
    _checksum(pkt)
    return bytes(pkt)


def stream_data_packet(index: int, chunk: bytes) -> bytes:
    pkt = bytearray(32)
    pkt[0] = 0x80 | ((index >> 16) & 0x7F)
    pkt[1] = index & 0xFF
    pkt[2] = (index >> 8) & 0xFF
    if len(chunk) > STREAM_PACKET:
        raise ValueError("数据包超过 %d 字节" % STREAM_PACKET)
    pkt[3:3 + len(chunk)] = chunk
    for i in range(3 + len(chunk), 31):
        pkt[i] = 0xFF
    _checksum(pkt)
    return bytes(pkt)


def iter_stream_packets(data: bytes, slot: int) -> Iterable[tuple[str, bytes]]:
    """依次产生 (说明, 32 字节包)。"""
    count = stream_packet_count(len(data))
    yield "头部", stream_header(slot, count)
    for idx in range(count):
        chunk = data[idx * STREAM_PACKET:(idx + 1) * STREAM_PACKET]
        yield "数据 %d/%d" % (idx + 1, count), stream_data_packet(idx, chunk)
