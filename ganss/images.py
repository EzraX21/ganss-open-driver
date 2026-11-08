# -*- coding: utf-8 -*-
"""纯 Python 的 GIF / PNG 解码与缩放。

工具的目标是“零第三方依赖”：GIF 和 PNG 用标准库直接解码，不依赖
Pillow / ImageMagick。其它格式（JPEG、WebP、BMP……）只有在系统装了
ImageMagick 时才会作为回退方案使用。

解码结果统一为 240x135 的 RGB888 帧列表。
"""

from __future__ import annotations

import shutil
import subprocess
import zlib
from typing import NamedTuple


class ImageError(Exception):
    """图片无法解码时抛出。"""


class Frame(NamedTuple):
    rgb: bytes          # width*height*3
    delay_ms: int       # 建议显示时长


DEFAULT_DELAY_MS = 100


# ==========================================================================
# 对外接口
# ==========================================================================

def load_frames(path: str, stretch: bool = False,
                width: int = 240, height: int = 135) -> list[Frame]:
    """读取图片并返回统一尺寸的帧列表。"""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise ImageError("无法读取图片 %s：%s" % (path, exc)) from exc
    if not data:
        raise ImageError("图片是空文件：%s" % path)

    if data[:6] in (b"GIF87a", b"GIF89a"):
        sw, sh, frames = _decode_gif(data)
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        sw, sh, rgb = _decode_png(data)
        frames = [(rgb, DEFAULT_DELAY_MS)]
    else:
        return _decode_with_imagemagick(path, width, height, stretch)

    out = []
    for rgb, delay in frames:
        out.append(Frame(_fit_frame(rgb, sw, sh, width, height, stretch),
                         delay if delay > 0 else DEFAULT_DELAY_MS))
    return out


# ==========================================================================
# 缩放
# ==========================================================================

def _resize_bilinear(src: bytes, sw: int, sh: int, dw: int, dh: int) -> bytes:
    if sw == dw and sh == dh:
        return bytes(src)
    if dw <= 0 or dh <= 0:
        raise ImageError("目标尺寸非法：%dx%d" % (dw, dh))

    xs = []
    for x in range(dw):
        sx = (x + 0.5) * sw / dw - 0.5
        if sx < 0.0:
            sx = 0.0
        x0 = int(sx)
        if x0 >= sw - 1:
            x0 = sw - 1
            x1 = x0
            fx = 0
        else:
            x1 = x0 + 1
            fx = int((sx - x0) * 256)
        xs.append((x0, x1, fx))

    out = bytearray(dw * dh * 3)
    o = 0
    for y in range(dh):
        sy = (y + 0.5) * sh / dh - 0.5
        if sy < 0.0:
            sy = 0.0
        y0 = int(sy)
        if y0 >= sh - 1:
            y0 = sh - 1
            y1 = y0
            fy = 0
        else:
            y1 = y0 + 1
            fy = int((sy - y0) * 256)
        row0 = y0 * sw * 3
        row1 = y1 * sw * 3
        for x0, x1, fx in xs:
            a = row0 + x0 * 3
            b = row0 + x1 * 3
            c = row1 + x0 * 3
            d = row1 + x1 * 3
            for k in range(3):
                top = src[a + k] * (256 - fx) + src[b + k] * fx
                bot = src[c + k] * (256 - fx) + src[d + k] * fx
                out[o] = (top * (256 - fy) + bot * fy) >> 16
                o += 1
    return bytes(out)


def _fit_frame(rgb: bytes, sw: int, sh: int,
               dw: int, dh: int, stretch: bool) -> bytes:
    if stretch:
        return _resize_bilinear(rgb, sw, sh, dw, dh)
    if sw <= 0 or sh <= 0:
        raise ImageError("图片尺寸非法：%dx%d" % (sw, sh))
    scale = min(dw / sw, dh / sh)
    nw = max(1, min(dw, int(round(sw * scale))))
    nh = max(1, min(dh, int(round(sh * scale))))
    scaled = _resize_bilinear(rgb, sw, sh, nw, nh)
    if nw == dw and nh == dh:
        return scaled
    out = bytearray(dw * dh * 3)
    ox = (dw - nw) // 2
    oy = (dh - nh) // 2
    for y in range(nh):
        dst = ((oy + y) * dw + ox) * 3
        out[dst:dst + nw * 3] = scaled[y * nw * 3:(y + 1) * nw * 3]
    return bytes(out)


# ==========================================================================
# GIF
# ==========================================================================

def _read_subblocks(data: bytes, pos: int) -> tuple[bytes, int]:
    out = bytearray()
    while pos < len(data):
        n = data[pos]
        pos += 1
        if n == 0:
            break
        out += data[pos:pos + n]
        pos += n
    return bytes(out), pos


def _lzw_decode(min_code_size: int, data: bytes, expected: int) -> bytes:
    if not 1 <= min_code_size <= 11:
        raise ImageError("GIF LZW 码长非法：%d" % min_code_size)
    clear = 1 << min_code_size
    end = clear + 1
    code_size = min_code_size + 1

    table: dict[int, bytes] = {i: bytes([i]) for i in range(clear)}
    next_code = end + 1
    prev: bytes | None = None
    out = bytearray()

    buf = 0
    nbits = 0
    idx = 0
    n = len(data)

    while True:
        while nbits < code_size and idx < n:
            buf |= data[idx] << nbits
            nbits += 8
            idx += 1
        if nbits < code_size:
            break
        code = buf & ((1 << code_size) - 1)
        buf >>= code_size
        nbits -= code_size

        if code == clear:
            table = {i: bytes([i]) for i in range(clear)}
            next_code = end + 1
            code_size = min_code_size + 1
            prev = None
            continue
        if code == end:
            break

        if code in table:
            entry = table[code]
        elif code == next_code and prev is not None:
            entry = prev + prev[:1]
        else:
            # 数据损坏：尽量返回已经解出的部分
            break

        out += entry
        if prev is not None and next_code < 4096:
            table[next_code] = prev + entry[:1]
            next_code += 1
            if next_code == (1 << code_size) and code_size < 12:
                code_size += 1
        prev = entry
        if len(out) >= expected:
            break

    return bytes(out[:expected])


def _gif_row_order(height: int, interlaced: bool) -> list[int]:
    if not interlaced:
        return list(range(height))
    order = []
    for start, step in ((0, 8), (4, 8), (2, 4), (1, 2)):
        order.extend(range(start, height, step))
    return order


def _decode_gif(data: bytes) -> tuple[int, int, list[tuple[bytes, int]]]:
    if len(data) < 13:
        raise ImageError("GIF 文件不完整")
    width = data[6] | (data[7] << 8)
    height = data[8] | (data[9] << 8)
    if width <= 0 or height <= 0:
        raise ImageError("GIF 尺寸非法：%dx%d" % (width, height))
    packed = data[10]
    bg_index = data[11]
    pos = 13

    global_palette: list[tuple[int, int, int]] = []
    if packed & 0x80:
        n = 2 << (packed & 0x07)
        raw = data[pos:pos + n * 3]
        pos += n * 3
        global_palette = _gif_palette(raw, n)

    if global_palette and bg_index < len(global_palette):
        bg = global_palette[bg_index]
    else:
        bg = (0, 0, 0)
    canvas = bytearray(bytes(bg) * (width * height))

    frames: list[tuple[bytes, int]] = []
    delay_ms = DEFAULT_DELAY_MS
    transparent: int | None = None
    disposal = 0
    saved: bytes | None = None

    while pos < len(data):
        block = data[pos]
        pos += 1

        if block == 0x3B:              # trailer
            break

        if block == 0x21:              # extension
            if pos >= len(data):
                break
            label = data[pos]
            pos += 1
            if label == 0xF9:          # graphic control
                if pos >= len(data):
                    break
                size = data[pos]
                pos += 1
                gce = data[pos:pos + size]
                pos += size
                if pos < len(data) and data[pos] == 0:
                    pos += 1
                if len(gce) >= 4:
                    disposal = (gce[0] >> 2) & 0x07
                    cs = gce[1] | (gce[2] << 8)
                    delay_ms = cs * 10 if cs > 0 else DEFAULT_DELAY_MS
                    transparent = gce[3] if (gce[0] & 0x01) else None
            else:
                _, pos = _read_subblocks(data, pos)
            continue

        if block != 0x2C:              # unknown block
            break

        if pos + 9 > len(data):
            break
        left = data[pos] | (data[pos + 1] << 8)
        top = data[pos + 2] | (data[pos + 3] << 8)
        iw = data[pos + 4] | (data[pos + 5] << 8)
        ih = data[pos + 6] | (data[pos + 7] << 8)
        ipacked = data[pos + 8]
        pos += 9

        palette = global_palette
        if ipacked & 0x80:
            n = 2 << (ipacked & 0x07)
            raw = data[pos:pos + n * 3]
            pos += n * 3
            palette = _gif_palette(raw, n)
        if not palette:
            raise ImageError("GIF 缺少调色板")

        if pos >= len(data):
            break
        min_code = data[pos]
        pos += 1
        compressed, pos = _read_subblocks(data, pos)
        indices = _lzw_decode(min_code, compressed, iw * ih)

        if disposal == 3:
            saved = bytes(canvas)

        order = _gif_row_order(ih, bool(ipacked & 0x40))
        for src_row, yy in enumerate(order):
            cy = top + yy
            if cy < 0 or cy >= height:
                continue
            row_off = src_row * iw
            base = cy * width
            for xx in range(iw):
                cx = left + xx
                if cx < 0 or cx >= width:
                    continue
                si = row_off + xx
                if si >= len(indices):
                    break
                ci = indices[si]
                if transparent is not None and ci == transparent:
                    continue
                if ci >= len(palette):
                    continue
                r, g, b = palette[ci]
                o = (base + cx) * 3
                canvas[o] = r
                canvas[o + 1] = g
                canvas[o + 2] = b

        frames.append((bytes(canvas), delay_ms))

        # 为下一帧做清理
        if disposal == 2:
            for yy in range(ih):
                cy = top + yy
                if cy < 0 or cy >= height:
                    continue
                base = cy * width
                for xx in range(iw):
                    cx = left + xx
                    if cx < 0 or cx >= width:
                        continue
                    o = (base + cx) * 3
                    canvas[o] = bg[0]
                    canvas[o + 1] = bg[1]
                    canvas[o + 2] = bg[2]
        elif disposal == 3 and saved is not None:
            canvas = bytearray(saved)

        disposal = 0
        transparent = None
        delay_ms = DEFAULT_DELAY_MS
        saved = None

    if not frames:
        frames.append((bytes(canvas), DEFAULT_DELAY_MS))
    return width, height, frames


def _gif_palette(raw: bytes, n: int) -> list[tuple[int, int, int]]:
    pal = []
    for i in range(n):
        o = i * 3
        if o + 2 >= len(raw):
            break
        pal.append((raw[o], raw[o + 1], raw[o + 2]))
    return pal


# ==========================================================================
# PNG
# ==========================================================================

_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
          (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _png_unfilter(raw: bytes, pos: int, w: int, h: int,
                  bpp: int, row_bytes: int) -> tuple[bytes, int]:
    out = bytearray(h * row_bytes)
    prev = bytearray(row_bytes)
    o = 0
    for _ in range(h):
        if pos >= len(raw):
            raise ImageError("PNG 像素数据不完整")
        ft = raw[pos]
        pos += 1
        line = bytearray(raw[pos:pos + row_bytes])
        if len(line) < row_bytes:
            raise ImageError("PNG 行数据不完整")
        pos += row_bytes

        if ft == 1:                 # Sub
            for i in range(bpp, row_bytes):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ft == 2:               # Up
            for i in range(row_bytes):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ft == 3:               # Average
            for i in range(row_bytes):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ft == 4:               # Paeth
            for i in range(row_bytes):
                a = line[i - bpp] if i >= bpp else 0
                c = prev[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + _paeth(a, prev[i], c)) & 0xFF
        elif ft != 0:
            raise ImageError("未知的 PNG 过滤类型：%d" % ft)

        out[o:o + row_bytes] = line
        o += row_bytes
        prev = line
    return bytes(out), pos


def _png_row_rgb(row: bytes, w: int, color_type: int, depth: int,
                 palette: bytes, trns: bytes) -> bytes:
    channels = _PNG_CHANNELS[color_type]
    out = bytearray(w * 3)
    maxv = (1 << depth) - 1

    def sample(index: int) -> int:
        if depth == 8:
            return row[index]
        if depth == 16:
            o = index * 2
            return (row[o] << 8) | row[o + 1]
        bit = index * depth
        byte = row[bit >> 3]
        shift = 8 - depth - (bit & 7)
        return (byte >> shift) & maxv

    def to8(value: int) -> int:
        if depth == 16:
            return (value * 255 + 32767) // 65535
        if depth == 8:
            return value
        return (value * 255 + maxv // 2) // maxv

    for x in range(w):
        base = x * channels
        if color_type == 3:
            idx = sample(base)
            o = idx * 3
            if o + 2 < len(palette):
                r, g, b = palette[o], palette[o + 1], palette[o + 2]
            else:
                r = g = b = 0
            a = trns[idx] if idx < len(trns) else 255
            out[x * 3] = (r * a + 127) // 255
            out[x * 3 + 1] = (g * a + 127) // 255
            out[x * 3 + 2] = (b * a + 127) // 255
        elif color_type == 0:
            v = to8(sample(base))
            out[x * 3] = out[x * 3 + 1] = out[x * 3 + 2] = v
        elif color_type == 2:
            out[x * 3] = to8(sample(base))
            out[x * 3 + 1] = to8(sample(base + 1))
            out[x * 3 + 2] = to8(sample(base + 2))
        elif color_type == 4:
            v = to8(sample(base))
            a = to8(sample(base + 1))
            v = (v * a + 127) // 255
            out[x * 3] = out[x * 3 + 1] = out[x * 3 + 2] = v
        else:                       # color_type == 6
            r = to8(sample(base))
            g = to8(sample(base + 1))
            b = to8(sample(base + 2))
            a = to8(sample(base + 3))
            out[x * 3] = (r * a + 127) // 255
            out[x * 3 + 1] = (g * a + 127) // 255
            out[x * 3 + 2] = (b * a + 127) // 255
    return bytes(out)


def _decode_png(data: bytes) -> tuple[int, int, bytes]:
    pos = 8
    width = height = depth = color_type = interlace = None
    palette = b""
    trns = b""
    idat = bytearray()

    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos:pos + 4], "big")
        tag = data[pos + 4:pos + 8]
        pos += 8
        chunk = data[pos:pos + length]
        pos += length + 4          # 跳过 CRC
        if tag == b"IHDR":
            if len(chunk) < 13:
                raise ImageError("PNG IHDR 不完整")
            width = int.from_bytes(chunk[0:4], "big")
            height = int.from_bytes(chunk[4:8], "big")
            depth = chunk[8]
            color_type = chunk[9]
            interlace = chunk[12]
        elif tag == b"PLTE":
            palette = chunk
        elif tag == b"tRNS":
            trns = chunk
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break

    if width is None or depth is None or color_type not in _PNG_CHANNELS:
        raise ImageError("PNG 头信息缺失或格式不支持")
    if depth not in (1, 2, 4, 8, 16):
        raise ImageError("PNG 位深不支持：%d" % depth)
    if color_type == 3 and not palette:
        raise ImageError("调色板 PNG 缺少 PLTE")

    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        raise ImageError("PNG 数据解压失败：%s" % exc) from exc

    channels = _PNG_CHANNELS[color_type]
    bits_per_pixel = channels * depth
    bpp = max(1, (bits_per_pixel + 7) // 8)

    if not interlace:
        row_bytes = (width * bits_per_pixel + 7) // 8
        pixels, _ = _png_unfilter(raw, 0, width, height, bpp, row_bytes)
        rgb = bytearray(width * height * 3)
        for y in range(height):
            row = pixels[y * row_bytes:(y + 1) * row_bytes]
            rgb[y * width * 3:(y + 1) * width * 3] = _png_row_rgb(
                row, width, color_type, depth, palette, trns)
        return width, height, bytes(rgb)

    canvas = bytearray(width * height * 3)
    pos = 0
    for x0, y0, dx, dy in _ADAM7:
        pw = (width - x0 + dx - 1) // dx if width > x0 else 0
        ph = (height - y0 + dy - 1) // dy if height > y0 else 0
        if pw == 0 or ph == 0:
            continue
        row_bytes = (pw * bits_per_pixel + 7) // 8
        pixels, pos = _png_unfilter(raw, pos, pw, ph, bpp, row_bytes)
        for yy in range(ph):
            row = pixels[yy * row_bytes:(yy + 1) * row_bytes]
            line = _png_row_rgb(row, pw, color_type, depth, palette, trns)
            cy = y0 + yy * dy
            for xx in range(pw):
                cx = x0 + xx * dx
                o = (cy * width + cx) * 3
                canvas[o:o + 3] = line[xx * 3:xx * 3 + 3]
    return width, height, bytes(canvas)


# ==========================================================================
# ImageMagick 回退（仅用于 GIF/PNG 之外的格式）
# ==========================================================================

def _im_tool(name: str) -> list[str] | None:
    if shutil.which("magick"):
        return ["magick", name]
    exe = shutil.which(name)
    return [exe] if exe else None


def _decode_with_imagemagick(path: str, width: int, height: int,
                             stretch: bool) -> list[Frame]:
    convert = _im_tool("convert")
    identify = _im_tool("identify")
    if not convert or not identify:
        raise ImageError(
            "无法解码该格式。内置解码器只支持 GIF 和 PNG；"
            "其它格式需要安装 ImageMagick（magick / convert）。")

    cmd = list(convert) + [path, "-coalesce"]
    if stretch:
        cmd += ["-resize", "%dx%d!" % (width, height)]
    else:
        cmd += ["-resize", "%dx%d" % (width, height),
                "-background", "black", "-gravity", "center",
                "-extent", "%dx%d" % (width, height)]
    cmd += ["-depth", "8", "rgb:-"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip()
        raise ImageError("图片解码失败：%s" % (msg or "ImageMagick 返回 %d"
                                              % proc.returncode))

    frame_bytes = width * height * 3
    raw = proc.stdout
    if not raw or len(raw) % frame_bytes:
        raise ImageError("解码结果大小异常：%d 字节" % len(raw))
    frames = [raw[i:i + frame_bytes] for i in range(0, len(raw), frame_bytes)]

    delays: list[int] = []
    proc = subprocess.run(list(identify) + ["-format", "%T\n", path],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if proc.returncode == 0:
        for token in proc.stdout.decode("ascii", "ignore").split():
            try:
                cs = int(token)
            except ValueError:
                continue
            delays.append(cs * 10 if cs > 0 else DEFAULT_DELAY_MS)

    if len(delays) != len(frames):
        delays = [DEFAULT_DELAY_MS] * len(frames)
    return [Frame(rgb, d) for rgb, d in zip(frames, delays)]
