/* protocol.c —— 与操作系统无关的打包逻辑。
 *
 * 对应文档 docs/protocol.md 第 3、4、5、6 节。
 */
#include "ganss_open_driver.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ---------------------------------------------------------------- 错误 */

static char g_errbuf[512];

void ganss_open_driver_set_error(char **err, const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(g_errbuf, sizeof(g_errbuf), fmt, ap);
    va_end(ap);
    if (err)
        *err = g_errbuf;
}

void ganss_open_driver_free_error(char **err)
{
    if (err)
        *err = NULL; /* 静态缓冲区，无需释放 */
}

/* ---------------------------------------------------------------- 命令 */

#define MAGIC 0x04

void ganss_open_driver_make_payload(uint8_t out[64], uint8_t opcode,
                        const uint8_t *params, size_t params_len)
{
    memset(out, 0, 64);
    out[0] = MAGIC;
    out[1] = opcode;
    if (params && params_len) {
        if (params_len > 62)
            params_len = 62;
        memcpy(out + 2, params, params_len);
    }
}

int ganss_open_driver_minimal_response_ok(const uint8_t resp[64])
{
    return resp[0] == MAGIC && resp[3] == 0x01;
}

/* ---------------------------------------------------------------- 协议 */

void ganss_open_driver_rgb_to_565(const uint8_t *rgb, size_t npixels, uint8_t *out)
{
    size_t i, j = 0;
    for (i = 0; i < npixels; i++) {
        uint8_t r = rgb[i * 3 + 0];
        uint8_t g = rgb[i * 3 + 1];
        uint8_t b = rgb[i * 3 + 2];
        uint16_t v = (uint16_t)(((r & 0xF8) << 8) |
                                ((g & 0xFC) << 3) |
                                (b >> 3));
        out[j++] = (uint8_t)(v & 0xFF);
        out[j++] = (uint8_t)(v >> 8);
    }
}

static int delay_to_byte(int delay_ms)
{
    int v = delay_ms / 2;
    if (v < 1)
        v = 1;
    if (v > 255)
        v = 255;
    return v;
}

int ganss_open_driver_build_buffer(const uint8_t *const *frames, const int *delays,
                       int nframes, const ganss_open_driver_profile *profile,
                       uint8_t **out, size_t *out_len, char **err)
{
    if (!profile)
        profile = ganss_open_driver_default_profile();

    if (nframes < 1) {
        ganss_open_driver_set_error(err, "没有可上传的帧");
        return -1;
    }
    if (profile->max_frames > 0 && nframes > profile->max_frames)
        nframes = profile->max_frames;

    size_t frame_bytes = (size_t)profile->screen_w * profile->screen_h * 2;
    size_t npixels = (size_t)profile->screen_w * profile->screen_h;
    size_t total = profile->head + (size_t)nframes * frame_bytes;
    uint8_t *buf = malloc(total);
    if (!buf) {
        ganss_open_driver_set_error(err, "内存不足");
        return -1;
    }
    memset(buf, 0xFF, total);
    buf[0] = (uint8_t)nframes;
    for (int i = 0; i < nframes; i++)
        buf[1 + i] = (uint8_t)delay_to_byte(delays ? delays[i] : 100);

    uint8_t *dst = buf + profile->head;
    for (int i = 0; i < nframes; i++) {
        if (!frames[i]) {
            free(buf);
            ganss_open_driver_set_error(err, "第 %d 帧为空", i + 1);
            return -1;
        }
        ganss_open_driver_rgb_to_565(frames[i], npixels, dst);
        dst += frame_bytes;
    }

    *out = buf;
    *out_len = total;
    return 0;
}

/* ------------------------------- 有线模式 ------------------------------ */

int ganss_open_driver_usb_block_count(size_t data_len)
{
    return (int)((data_len + GANSS_OPEN_DRIVER_USB_CHUNK - 1) / GANSS_OPEN_DRIVER_USB_CHUNK);
}

void ganss_open_driver_usb_upload_params(uint8_t out[8], int slot, int blocks)
{
    memset(out, 0, 8);
    out[0] = (uint8_t)(slot & 0xFF);
    out[6] = (uint8_t)(blocks & 0xFF);
    out[7] = (uint8_t)((blocks >> 8) & 0xFF);
}

/* ------------------------------- 2.4G -------------------------------- */

int ganss_open_driver_stream_packet_count(size_t data_len)
{
    return (int)((data_len + GANSS_OPEN_DRIVER_STREAM_PACKET - 1) / GANSS_OPEN_DRIVER_STREAM_PACKET);
}

static void stream_checksum(uint8_t pkt[32])
{
    unsigned sum = 0;
    for (int i = 0; i < 31; i++)
        sum += pkt[i];
    pkt[31] = (uint8_t)(sum & 0xFF);
}

void ganss_open_driver_stream_header(uint8_t pkt[32], int slot, int count)
{
    memset(pkt, 0, 32);
    pkt[0] = 0x7F;
    pkt[1] = 0x03;
    pkt[2] = 0x00;
    pkt[3] = (uint8_t)(slot & 0xFF);
    pkt[4] = (uint8_t)(count & 0xFF);
    pkt[5] = (uint8_t)((count >> 8) & 0xFF);
    pkt[6] = (uint8_t)((count >> 16) & 0xFF);
    stream_checksum(pkt);
}

void ganss_open_driver_stream_data_packet(uint8_t pkt[32], int index,
                              const uint8_t *chunk, size_t chunk_len)
{
    if (chunk_len > GANSS_OPEN_DRIVER_STREAM_PACKET)
        chunk_len = GANSS_OPEN_DRIVER_STREAM_PACKET;
    memset(pkt, 0, 32);
    pkt[0] = (uint8_t)(0x80 | ((index >> 16) & 0x7F));
    pkt[1] = (uint8_t)(index & 0xFF);
    pkt[2] = (uint8_t)((index >> 8) & 0xFF);
    memcpy(pkt + 3, chunk, chunk_len);
    for (size_t i = 3 + chunk_len; i < 31; i++)
        pkt[i] = 0xFF;
    stream_checksum(pkt);
}
