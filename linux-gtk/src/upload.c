/* upload.c —— 通道选择与上传流程。
 *
 * 对应 docs/protocol.md 第 5、6 节。
 */
#include "ganss_open_driver.h"
#include "ganss_open_driver_internal.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static double now_seconds(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static void msleep(int ms)
{
    struct timespec ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = (long)(ms % 1000) * 1000000L;
    nanosleep(&ts, NULL);
}

static void copy_device(ganss_open_driver_device *dst, const ganss_open_driver_device *src)
{
    *dst = *src;
    dst->path = src->path ? strdup(src->path) : NULL;
    dst->product = src->product ? strdup(src->product) : NULL;
}

int ganss_open_driver_find_target(const char *mode,
                      const ganss_open_driver_profile *profile,
                      ganss_open_driver_device *ctrl, ganss_open_driver_device *bulk, char **err)
{
    if (strcmp(mode, "auto") && strcmp(mode, "usb") && strcmp(mode, "2.4g")) {
        ganss_open_driver_set_error(err, "mode 必须是 auto / usb / 2.4g");
        return -1;
    }

    ganss_open_driver_device_list list;
    /* 取全部 HID 接口，再按下面的规则筛选，便于适配尚未登记的新型号。 */
    if (ganss_open_driver_list_devices(&list, 0, err) != 0)
        return -1;

    /* 没有指定型号时，先看场上有没有任何已知型号；有就只认已知，避免误配
     * 到无关的厂商接口；没有才放宽到“任意厂商接口特征匹配”。 */
    int restrict_known = 0;
    if (!profile) {
        for (size_t i = 0; i < list.count; i++) {
            if (ganss_open_driver_known_vidpid(list.items[i].vid, list.items[i].pid)) {
                restrict_known = 1;
                break;
            }
        }
    }

    const ganss_open_driver_device *usb_ctrl = NULL, *usb_bulk = NULL, *stream = NULL;
    for (size_t i = 0; i < list.count; i++) {
        const ganss_open_driver_device *d = &list.items[i];
        if (profile) {
            if (!ganss_open_driver_profile_has_vidpid(profile, d->vid, d->pid))
                continue;
        } else if (restrict_known) {
            if (!ganss_open_driver_known_vidpid(d->vid, d->pid))
                continue;
        }
        if (d->usage_page < 0xFF00)
            continue;
        if (d->report_feat >= GANSS_OPEN_DRIVER_CTRL_FEATURE_LEN && !usb_ctrl)
            usb_ctrl = d;
        if (d->report_out >= GANSS_OPEN_DRIVER_BULK_OUTPUT_LEN && !usb_bulk)
            usb_bulk = d;
        if (d->report_in == GANSS_OPEN_DRIVER_STREAM_LEN &&
            d->report_out == GANSS_OPEN_DRIVER_STREAM_LEN && !stream)
            stream = d;
    }

    int use_usb = (!strcmp(mode, "auto") || !strcmp(mode, "usb")) &&
                  usb_ctrl && usb_bulk;
    int use_stream = (!strcmp(mode, "auto") || !strcmp(mode, "2.4g")) && stream;

    int rc = -1;
    if (use_usb) {
        copy_device(ctrl, usb_ctrl);
        copy_device(bulk, usb_bulk);
        rc = 0;
    } else if (use_stream) {
        copy_device(ctrl, stream);
        memset(bulk, 0, sizeof(*bulk));
        bulk->path = strdup("");
        rc = 0;
    } else if (!strcmp(mode, "usb")) {
        ganss_open_driver_set_error(err,
            "没有找到有线模式的上传通道。请把键盘切到有线/USB 模式直连，"
            "确认出现 Feature=64 字节控制接口 + Output=4096 字节批量接口。");
    } else if (!strcmp(mode, "2.4g")) {
        ganss_open_driver_set_error(err,
            "没有找到 2.4G 上传通道。请确认 2.4G 接收器已连接，"
            "且键盘处于 2.4G 模式。");
    } else {
        ganss_open_driver_set_error(err,
            "没有找到可用的屏幕上传通道。有线需要 Feature=64 + Output=4096，"
            "2.4G 需要 32/32 字节厂商接口。可用 `list --all` 查看当前接口。");
    }

    ganss_open_driver_device_list_free(&list);
    return rc;
}

/* --------------------------------------------------------- 有线模式 */

static int upload_usb(const ganss_open_driver_device *ctrl, const ganss_open_driver_device *bulk,
                      const uint8_t *data, size_t len, int slot,
                      ganss_open_driver_progress_fn cb, void *user, char **err)
{
    int blocks = ganss_open_driver_usb_block_count(len);
    uint8_t params[8];
    ganss_open_driver_usb_upload_params(params, slot, blocks);

    if (cb)
        cb("准备", 0, blocks, user);

    int fd = ganss_open_driver_feature_open(ctrl->path);
    if (fd < 0) {
        ganss_open_driver_set_error(err, "无法打开控制接口 %s（检查 udev 权限）", ctrl->path);
        return -1;
    }
    uint8_t resp[64];
    if (ganss_open_driver_send_command(fd, 0x18, NULL, 0, resp, 3, 1000) != 0) {
        ganss_open_driver_set_error(err, "设备拒绝准备命令 04 18（%s）", ctrl->path);
        ganss_open_driver_feature_close(fd);
        return -1;
    }
    if (ganss_open_driver_send_command(fd, 0x72, params, sizeof(params), resp, 3, 1000) != 0) {
        ganss_open_driver_set_error(err, "设备拒绝上传参数 04 72（%s）", ctrl->path);
        ganss_open_driver_feature_close(fd);
        return -1;
    }
    ganss_open_driver_feature_close(fd);
    msleep(20);

    /* 补齐到整块 */
    size_t padded_len = (size_t)blocks * GANSS_OPEN_DRIVER_USB_CHUNK;
    uint8_t *padded = malloc(padded_len);
    if (!padded) {
        ganss_open_driver_set_error(err, "内存不足");
        return -1;
    }
    memcpy(padded, data, len);
    memset(padded + len, 0xFF, padded_len - len);

    int raw = ganss_open_driver_raw_open(bulk->path);
    if (raw < 0) {
        free(padded);
        ganss_open_driver_set_error(err, "无法打开批量接口 %s（检查 udev 权限）", bulk->path);
        return -1;
    }
    uint8_t *sink = malloc(GANSS_OPEN_DRIVER_USB_CHUNK);
    for (int i = 0; i < blocks; i++) {
        if (ganss_open_driver_raw_write(raw, padded + (size_t)i * GANSS_OPEN_DRIVER_USB_CHUNK,
                            GANSS_OPEN_DRIVER_USB_CHUNK) != 0) {
            free(sink);
            free(padded);
            ganss_open_driver_raw_close(raw);
            ganss_open_driver_set_error(err, "写入第 %d/%d 块失败", i + 1, blocks);
            return -1;
        }
        ganss_open_driver_raw_read(raw, sink, GANSS_OPEN_DRIVER_USB_CHUNK, 300);
        if (cb)
            cb("上传", i + 1, blocks, user);
    }
    free(sink);
    free(padded);
    ganss_open_driver_raw_close(raw);

    fd = ganss_open_driver_feature_open(ctrl->path);
    if (fd < 0) {
        ganss_open_driver_set_error(err, "无法重新打开控制接口 %s", ctrl->path);
        return -1;
    }
    if (ganss_open_driver_send_command(fd, 0x02, NULL, 0, resp, 3, 1000) != 0) {
        ganss_open_driver_set_error(err, "设备拒绝结束命令 04 02（%s）", ctrl->path);
        ganss_open_driver_feature_close(fd);
        return -1;
    }
    ganss_open_driver_feature_close(fd);
    return 0;
}

/* ---------------------------------------------------------- 2.4G ---- */

static int stream_send(int raw, const uint8_t pkt[32], const char *label,
                       int verify, char **err)
{
    if (ganss_open_driver_raw_write(raw, pkt, 32) != 0) {
        msleep(10);
        if (ganss_open_driver_raw_write(raw, pkt, 32) != 0) {
            ganss_open_driver_set_error(err, "写入包 %s 失败", label);
            return -1;
        }
    }
    if (!verify)
        return 0;

    uint8_t resp[64];
    for (int i = 0; i < 20; i++) {
        int n = ganss_open_driver_raw_read(raw, resp, 32, 5);
        if (n >= 3 && memcmp(resp, pkt, 3) == 0)
            return 0;
        msleep(10);
    }
    ganss_open_driver_set_error(err, "包 %s 未收到设备回显，上传中止", label);
    return -1;
}

static int upload_stream(const ganss_open_driver_device *dev, const uint8_t *data,
                         size_t len, int slot, int verify,
                         ganss_open_driver_progress_fn cb, void *user, char **err)
{
    int count = ganss_open_driver_stream_packet_count(len);

    int raw = ganss_open_driver_raw_open(dev->path);
    if (raw < 0) {
        ganss_open_driver_set_error(err, "无法打开 2.4G 接口 %s（检查 udev 权限）",
                        dev->path);
        return -1;
    }

    uint8_t pkt[32];
    ganss_open_driver_stream_header(pkt, slot, count);
    if (stream_send(raw, pkt, "头部", verify, err) != 0) {
        ganss_open_driver_raw_close(raw);
        return -1;
    }

    for (int i = 0; i < count; i++) {
        size_t off = (size_t)i * GANSS_OPEN_DRIVER_STREAM_PACKET;
        size_t chunk = len - off;
        if (chunk > GANSS_OPEN_DRIVER_STREAM_PACKET)
            chunk = GANSS_OPEN_DRIVER_STREAM_PACKET;
        ganss_open_driver_stream_data_packet(pkt, i, data + off, chunk);

        char label[32];
        snprintf(label, sizeof(label), "数据 %d/%d", i + 1, count);
        if (stream_send(raw, pkt, label, verify, err) != 0) {
            ganss_open_driver_raw_close(raw);
            return -1;
        }
        msleep(2);
        if (cb)
            cb("上传", i + 1, count, user);
    }

    ganss_open_driver_raw_close(raw);
    return 0;
}

/* ------------------------------------------------------------ 对外 */

int ganss_open_driver_upload_frames(const ganss_open_driver_frame *frames, int count,
                        int delay_override_ms,
                        const char *mode, int slot, int verify,
                        const ganss_open_driver_profile *profile,
                        ganss_open_driver_progress_fn cb, void *user,
                        ganss_open_driver_upload_result *result, char **err)
{
    if (!result)
        return -1;
    memset(result, 0, sizeof(*result));

    if (slot < 1 || slot > 255) {
        ganss_open_driver_set_error(err, "槽位必须在 1..255 之间");
        return -1;
    }
    if (count < 1) {
        ganss_open_driver_set_error(err, "没有可上传的帧");
        return -1;
    }

    ganss_open_driver_device ctrl, bulk;
    if (ganss_open_driver_find_target(mode, profile, &ctrl, &bulk, err) != 0)
        return -1;

    /* 型号：显式指定优先；否则按设备 VID/PID 识别，识别不出用默认型号。 */
    const ganss_open_driver_profile *prof = profile;
    if (!prof)
        prof = ganss_open_driver_profile_for_vidpid(ctrl.vid, ctrl.pid);
    if (!prof)
        prof = ganss_open_driver_default_profile();

    const uint8_t **rgbs = malloc(sizeof(uint8_t *) * count);
    int *delays = malloc(sizeof(int) * count);
    if (!rgbs || !delays) {
        free(rgbs);
        free(delays);
        ganss_open_driver_device_free(&ctrl);
        ganss_open_driver_device_free(&bulk);
        ganss_open_driver_set_error(err, "内存不足");
        return -1;
    }
    for (int i = 0; i < count; i++) {
        rgbs[i] = frames[i].rgb;
        delays[i] = delay_override_ms > 0 ? delay_override_ms
                                          : frames[i].delay_ms;
        if (delays[i] < 1)
            delays[i] = 1;
    }

    uint8_t *data = NULL;
    size_t len = 0;
    if (ganss_open_driver_build_buffer(rgbs, delays, count, prof, &data, &len, err) != 0) {
        free(rgbs);
        free(delays);
        ganss_open_driver_device_free(&ctrl);
        ganss_open_driver_device_free(&bulk);
        return -1;
    }
    free(rgbs);
    free(delays);

    result->frames = count;
    result->data_len = (int)len;
    snprintf(result->profile, sizeof(result->profile), "%s", prof->key);
    snprintf(result->ctrl_path, sizeof(result->ctrl_path), "%s", ctrl.path);
    snprintf(result->bulk_path, sizeof(result->bulk_path), "%s", bulk.path);

    double t0 = now_seconds();
    int rc;
    /* 判断实际模式：有线时 bulk.path 非空；2.4G 时为空 */
    if (bulk.path && bulk.path[0] != '\0') {
        snprintf(result->mode, sizeof(result->mode), "usb");
        result->units = ganss_open_driver_usb_block_count(len);
        rc = upload_usb(&ctrl, &bulk, data, len, slot, cb, user, err);
    } else {
        snprintf(result->mode, sizeof(result->mode), "2.4g");
        result->units = ganss_open_driver_stream_packet_count(len);
        rc = upload_stream(&ctrl, data, len, slot, verify, cb, user, err);
    }
    result->seconds = now_seconds() - t0;

    ganss_open_driver_device_free(&ctrl);
    ganss_open_driver_device_free(&bulk);
    free(data);
    return rc;
}

int ganss_open_driver_upload_image(const char *path, const char *mode, int slot,
                       int delay_override_ms, int max_frames, int stretch,
                       int verify, const ganss_open_driver_profile *profile,
                       ganss_open_driver_progress_fn cb, void *user,
                       ganss_open_driver_upload_result *result, char **err)
{
    ganss_open_driver_frame *frames = NULL;
    int count = 0;
    if (ganss_open_driver_load_image(path, stretch, max_frames, profile,
                                     &frames, &count, err) != 0)
        return -1;
    int rc = ganss_open_driver_upload_frames(frames, count, delay_override_ms, mode, slot,
                                 verify, profile, cb, user, result, err);
    ganss_open_driver_frames_free(frames, count);
    return rc;
}
