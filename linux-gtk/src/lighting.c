/* lighting.c —— 键盘 RGB 灯光协议（官方 DeviceDriver.exe 旧版协议）。
 *
 * USB 有线走 usage_page=0xFF13 的 64 字节 Feature 通道，2.4G 走
 * usage_page=0xFF60 的 32 字节 Output 通道。逐键 RGB 仅支持 USB 有线。
 * 这套协议没有读取当前灯效的命令，所有接口都是只写。
 */
#include "ganss_open_driver.h"
#include "ganss_open_driver_internal.h"

#include <ctype.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

/* ---------------------------------------------------------------- 工具 */

static void light_msleep(int ms)
{
    struct timespec ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = (long)(ms % 1000) * 1000000L;
    nanosleep(&ts, NULL);
}

static int contains_ci(const char *haystack, const char *needle)
{
    if (!haystack || !needle || !needle[0])
        return 0;
    size_t nlen = strlen(needle);
    for (const char *p = haystack; *p; p++) {
        size_t i = 0;
        while (i < nlen && p[i] &&
               tolower((unsigned char)p[i]) == tolower((unsigned char)needle[i]))
            i++;
        if (i == nlen)
            return 1;
    }
    return 0;
}

static int str_equal_ci(const char *a, const char *b)
{
    if (!a || !b)
        return 0;
    while (*a && *b) {
        if (tolower((unsigned char)*a) != tolower((unsigned char)*b))
            return 0;
        a++;
        b++;
    }
    return *a == '\0' && *b == '\0';
}

/* ---------------------------------------------------------------- 模式表 */

static const ganss_open_driver_light_mode MODES[] = {
    { 1,  "static",     "静态恒亮" },
    { 2,  "single_on",  "单点亮" },
    { 3,  "single_off", "单熄灭" },
    { 4,  "stars",      "繁星点点" },
    { 5,  "flying",     "漫天飞舞" },
    { 6,  "bloom",      "百花争艳" },
    { 7,  "breathing",  "动态呼吸" },
    { 8,  "spectrum",   "光谱循环" },
    { 9,  "spring",     "彩泉涌动" },
    { 10, "cross",      "多彩纵横" },
    { 11, "wave",       "随波逐流" },
    { 12, "winding",    "峰回路转" },
    { 13, "trigger",    "一触即发" },
    { 14, "two_birds",  "一石二鸟" },
    { 15, "ripple",     "涟漪扩散" },
    { 16, "streaming",  "川流不息" },
    { 17, "mountains",  "重峦叠嶂" },
    { 18, "drizzle",    "斜风细雨" },
    { 19, "shuttle",    "来回穿梭" },
    { 20, "off",        "关闭背光" },
};

static const size_t MODE_COUNT = sizeof(MODES) / sizeof(MODES[0]);

size_t ganss_open_driver_light_mode_count(void)
{
    return MODE_COUNT;
}

const ganss_open_driver_light_mode *ganss_open_driver_light_mode_at(size_t index)
{
    if (index >= MODE_COUNT)
        return NULL;
    return &MODES[index];
}

const char *ganss_open_driver_light_mode_name(int mode)
{
    for (size_t i = 0; i < MODE_COUNT; i++) {
        if (MODES[i].value == mode)
            return MODES[i].name;
    }
    static char buf[32];
    snprintf(buf, sizeof(buf), "模式 %d", mode);
    return buf;
}

int ganss_open_driver_light_resolve_mode(const char *text, int *mode, char **err)
{
    if (!text || !text[0]) {
        ganss_open_driver_set_error(err, "灯效模式不能为空");
        return -1;
    }
    char *end = NULL;
    long number = strtol(text, &end, 0);
    if (end && end != text && *end == '\0') {
        if (number >= GANSS_OPEN_DRIVER_LIGHT_MODE_MIN &&
            number <= GANSS_OPEN_DRIVER_LIGHT_MODE_MAX) {
            *mode = (int)number;
            return 0;
        }
        ganss_open_driver_set_error(err, "未知灯效模式：%s（可用值 1..20）", text);
        return -1;
    }
    for (size_t i = 0; i < MODE_COUNT; i++) {
        if (str_equal_ci(text, MODES[i].key) || strcmp(text, MODES[i].name) == 0) {
            *mode = MODES[i].value;
            return 0;
        }
    }
    if (strcmp(text, "恒亮") == 0 || strcmp(text, "常亮") == 0)
        *mode = 1;
    else if (strcmp(text, "呼吸") == 0)
        *mode = 7;
    else if (strcmp(text, "光谱") == 0)
        *mode = 8;
    else if (strcmp(text, "随波") == 0)
        *mode = 11;
    else if (strcmp(text, "关闭") == 0 || strcmp(text, "关灯") == 0)
        *mode = 20;
    else {
        ganss_open_driver_set_error(err, "未知灯效模式：%s（可用 lighting modes 查看）", text);
        return -1;
    }
    return 0;
}

/* ---------------------------------------------------------------- 颜色 */

static int hex_value(char c)
{
    if (c >= '0' && c <= '9')
        return c - '0';
    if (c >= 'a' && c <= 'f')
        return c - 'a' + 10;
    if (c >= 'A' && c <= 'F')
        return c - 'A' + 10;
    return -1;
}

static int parse_hex_pair(const char *s, uint8_t *out)
{
    int hi = hex_value(s[0]);
    int lo = hex_value(s[1]);
    if (hi < 0 || lo < 0)
        return -1;
    *out = (uint8_t)((hi << 4) | lo);
    return 0;
}

int ganss_open_driver_parse_color(const char *text, uint8_t rgb[3], char **err)
{
    if (!text || !text[0]) {
        ganss_open_driver_set_error(err, "颜色不能为空");
        return -1;
    }
    while (isspace((unsigned char)*text))
        text++;
    char buf[64];
    snprintf(buf, sizeof(buf), "%s", text);
    size_t len = strlen(buf);
    while (len > 0 && isspace((unsigned char)buf[len - 1]))
        buf[--len] = '\0';

    static const struct {
        const char *name;
        uint8_t r, g, b;
    } NAMED[] = {
        { "red", 255, 0, 0 }, { "green", 0, 255, 0 }, { "blue", 0, 0, 255 },
        { "white", 255, 255, 255 }, { "black", 0, 0, 0 },
        { "yellow", 255, 255, 0 }, { "cyan", 0, 255, 255 },
        { "magenta", 255, 0, 255 }, { "purple", 255, 0, 255 },
        { "orange", 255, 128, 0 }, { "pink", 255, 192, 203 },
        { "warm", 255, 180, 107 },
        { "红", 255, 0, 0 }, { "绿", 0, 255, 0 }, { "蓝", 0, 0, 255 },
        { "白", 255, 255, 255 }, { "黑", 0, 0, 0 },
        { "黄", 255, 255, 0 }, { "青", 0, 255, 255 },
        { "紫", 255, 0, 255 }, { "橙", 255, 128, 0 },
    };
    for (size_t i = 0; i < sizeof(NAMED) / sizeof(NAMED[0]); i++) {
        if (str_equal_ci(buf, NAMED[i].name)) {
            rgb[0] = NAMED[i].r;
            rgb[1] = NAMED[i].g;
            rgb[2] = NAMED[i].b;
            return 0;
        }
    }
    if (strchr(buf, ',')) {
        int r = -1, g = -1, b = -1;
        char extra = 0;
        if (sscanf(buf, "%i,%i,%i%c", &r, &g, &b, &extra) != 3 ||
            r < 0 || r > 255 || g < 0 || g > 255 || b < 0 || b > 255) {
            ganss_open_driver_set_error(err, "颜色应为 r,g,b 三个 0..255 分量：%s", buf);
            return -1;
        }
        rgb[0] = (uint8_t)r;
        rgb[1] = (uint8_t)g;
        rgb[2] = (uint8_t)b;
        return 0;
    }
    const char *hex = buf[0] == '#' ? buf + 1 : buf;
    size_t hlen = strlen(hex);
    if (hlen == 3) {
        char expanded[7] = { hex[0], hex[0], hex[1], hex[1], hex[2], hex[2], 0 };
        if (parse_hex_pair(expanded, &rgb[0]) != 0 ||
            parse_hex_pair(expanded + 2, &rgb[1]) != 0 ||
            parse_hex_pair(expanded + 4, &rgb[2]) != 0) {
            ganss_open_driver_set_error(err, "无法识别颜色：%s", buf);
            return -1;
        }
        return 0;
    }
    if (hlen == 6 && parse_hex_pair(hex, &rgb[0]) == 0 &&
        parse_hex_pair(hex + 2, &rgb[1]) == 0 &&
        parse_hex_pair(hex + 4, &rgb[2]) == 0)
        return 0;
    ganss_open_driver_set_error(err, "无法识别颜色：%s（示例：#ff0000、f00、255,0,0、red）", buf);
    return -1;
}

int ganss_open_driver_parse_colorful(const char *text, int *colorful, char **err)
{
    if (!text || !text[0]) {
        ganss_open_driver_set_error(err, "多彩开关不能为空");
        return -1;
    }
    if (str_equal_ci(text, "1") || str_equal_ci(text, "on") ||
        str_equal_ci(text, "true") || str_equal_ci(text, "yes") ||
        str_equal_ci(text, "colorful") || str_equal_ci(text, "multi") ||
        strcmp(text, "多彩") == 0 || strcmp(text, "彩色") == 0) {
        *colorful = 1;
        return 0;
    }
    if (str_equal_ci(text, "0") || str_equal_ci(text, "off") ||
        str_equal_ci(text, "false") || str_equal_ci(text, "no") ||
        str_equal_ci(text, "single") || strcmp(text, "单色") == 0) {
        *colorful = 0;
        return 0;
    }
    ganss_open_driver_set_error(err, "多彩开关应为 0/1、on/off 或 单色/多彩：%s", text);
    return -1;
}

/* ---------------------------------------------------------------- 灯效 */

void ganss_open_driver_light_default(ganss_open_driver_light_effect *effect)
{
    if (!effect)
        return;
    effect->mode = 1;
    effect->red = 255;
    effect->green = 0;
    effect->blue = 0;
    effect->colorful = 0;
    effect->brightness = 5;
    effect->speed = 3;
    effect->direction = 0;
}

int ganss_open_driver_light_validate(const ganss_open_driver_light_effect *effect,
                                     const ganss_open_driver_profile *profile, char **err)
{
    if (!effect) {
        ganss_open_driver_set_error(err, "灯效不能为空");
        return -1;
    }
    if (effect->mode < GANSS_OPEN_DRIVER_LIGHT_MODE_MIN ||
        effect->mode > GANSS_OPEN_DRIVER_LIGHT_MODE_MAX) {
        ganss_open_driver_set_error(err, "灯效模式必须在 1..20 之间：%d", effect->mode);
        return -1;
    }
    if (effect->colorful != 0 && effect->colorful != 1) {
        ganss_open_driver_set_error(err, "多彩开关只能是 0 或 1：%d", effect->colorful);
        return -1;
    }
    if (effect->direction < 0 || effect->direction > 3) {
        ganss_open_driver_set_error(err, "方向必须在 0..3 之间：%d", effect->direction);
        return -1;
    }
    int min_b = profile ? profile->min_brightness : 0;
    int max_b = profile ? profile->max_brightness : 255;
    if (effect->brightness < min_b || effect->brightness > max_b) {
        ganss_open_driver_set_error(err, "亮度必须在 %d..%d 之间：%d",
                                    min_b, max_b, effect->brightness);
        return -1;
    }
    int min_s = profile ? profile->min_speed : 0;
    int max_s = profile ? profile->max_speed : 255;
    if (effect->speed < min_s || effect->speed > max_s) {
        ganss_open_driver_set_error(err, "速度必须在 %d..%d 之间：%d",
                                    min_s, max_s, effect->speed);
        return -1;
    }
    return 0;
}

int ganss_open_driver_light_payload_usb(const ganss_open_driver_light_effect *effect,
                                        uint8_t out[64], char **err)
{
    if (ganss_open_driver_light_validate(effect, NULL, err) != 0)
        return -1;
    memset(out, 0, 64);
    out[0] = (uint8_t)(effect->mode & 0xFF);
    out[1] = effect->red;
    out[2] = effect->green;
    out[3] = effect->blue;
    out[8] = (uint8_t)(effect->colorful & 0xFF);
    out[9] = (uint8_t)(effect->brightness & 0xFF);
    out[10] = (uint8_t)(effect->speed & 0xFF);
    out[11] = (uint8_t)(effect->direction & 0xFF);
    out[14] = 0xAA;
    out[15] = 0x55;
    return 0;
}

int ganss_open_driver_light_payload_wireless(const ganss_open_driver_light_effect *effect,
                                             uint8_t out[32], char **err)
{
    if (ganss_open_driver_light_validate(effect, NULL, err) != 0)
        return -1;
    memset(out, 0, 32);
    out[0] = 0x05;
    out[1] = 0x10;
    out[2] = 0x00;
    out[3] = (uint8_t)(effect->mode & 0xFF);
    out[4] = effect->red;
    out[5] = effect->green;
    out[6] = effect->blue;
    out[11] = (uint8_t)(effect->colorful & 0xFF);
    out[12] = (uint8_t)(effect->brightness & 0xFF);
    out[13] = (uint8_t)(effect->speed & 0xFF);
    out[14] = (uint8_t)(effect->direction & 0xFF);
    out[17] = 0xAA;
    out[18] = 0x55;
    unsigned sum = 0;
    for (int i = 0; i < 31; i++)
        sum += out[i];
    out[31] = (uint8_t)(sum & 0xFF);
    return 0;
}

/* ---------------------------------------------------------------- 接口识别 */

static int is_usb_lighting_device(const ganss_open_driver_device *d)
{
    return d->report_feat >= GANSS_OPEN_DRIVER_CTRL_FEATURE_LEN &&
           (d->usage_page == 0xFF13 || contains_ci(d->product, "sonix"));
}

static int is_wireless_lighting_device(const ganss_open_driver_device *d)
{
    return d->report_out == GANSS_OPEN_DRIVER_WIRELESS_FRAME_LEN &&
           (d->usage_page == 0xFF60 || contains_ci(d->product, "2.4g"));
}

static void copy_device(ganss_open_driver_device *dst, const ganss_open_driver_device *src)
{
    *dst = *src;
    dst->path = src->path ? strdup(src->path) : NULL;
    dst->product = src->product ? strdup(src->product) : NULL;
}

static int pick_lighting_device(const ganss_open_driver_device_list *list,
                                const char *mode,
                                const ganss_open_driver_profile *profile,
                                int restrict_known,
                                const ganss_open_driver_device **out_dev,
                                int *out_usb)
{
    const ganss_open_driver_device *usb = NULL, *wireless = NULL;
    for (size_t i = 0; i < list->count; i++) {
        const ganss_open_driver_device *d = &list->items[i];
        if (profile) {
            if (!ganss_open_driver_profile_has_vidpid(profile, d->vid, d->pid))
                continue;
        } else if (restrict_known) {
            if (!ganss_open_driver_known_vidpid(d->vid, d->pid))
                continue;
        }
        if (d->usage_page < 0xFF00)
            continue;
        if (!usb && is_usb_lighting_device(d))
            usb = d;
        if (!wireless && is_wireless_lighting_device(d))
            wireless = d;
    }
    if ((!strcmp(mode, "auto") || !strcmp(mode, "usb")) && usb) {
        *out_dev = usb;
        *out_usb = 1;
        return 1;
    }
    if ((!strcmp(mode, "auto") || !strcmp(mode, "2.4g")) && wireless) {
        *out_dev = wireless;
        *out_usb = 0;
        return 1;
    }
    return 0;
}

int ganss_open_driver_find_lighting_target(const char *mode,
                                           const ganss_open_driver_profile *profile,
                                           ganss_open_driver_lighting_target *target,
                                           char **err)
{
    if (!target)
        return -1;
    memset(target, 0, sizeof(*target));
    if (!mode || (strcmp(mode, "auto") && strcmp(mode, "usb") && strcmp(mode, "2.4g"))) {
        ganss_open_driver_set_error(err, "mode 必须是 auto / usb / 2.4g");
        return -1;
    }
    ganss_open_driver_device_list list;
    if (ganss_open_driver_list_devices(&list, 0, err) != 0)
        return -1;

    int restrict_known = 0;
    if (!profile) {
        for (size_t i = 0; i < list.count; i++) {
            if (ganss_open_driver_known_vidpid(list.items[i].vid, list.items[i].pid)) {
                restrict_known = 1;
                break;
            }
        }
    }

    const ganss_open_driver_device *dev = NULL;
    int is_usb = 0;
    int found = pick_lighting_device(&list, mode, profile, restrict_known, &dev, &is_usb);
    if (!found && !profile) {
        /* 已知型号没有匹配的灯光接口时，再放宽到任意厂商接口 */
        found = pick_lighting_device(&list, mode, NULL, 0, &dev, &is_usb);
    }
    if (!found) {
        if (!strcmp(mode, "usb")) {
            ganss_open_driver_set_error(err,
                "没有找到 USB 有线灯光接口。请插上 USB 线并把键盘切到有线模式，"
                "确认出现 Feature=64 字节、usage_page=0xFF13（或产品名含 SONiX）的接口。");
        } else if (!strcmp(mode, "2.4g")) {
            ganss_open_driver_set_error(err,
                "没有找到 2.4G 灯光接口。请确认 2.4G 接收器已连接、键盘处于 2.4G 模式（FN+4），"
                "并出现 Output=32 字节、usage_page=0xFF60 的接口。");
        } else {
            ganss_open_driver_set_error(err,
                "没有找到键盘灯光接口。有线需要 Feature=64、usage_page=0xFF13；"
                "2.4G 需要 Output=32、usage_page=0xFF60。");
        }
        ganss_open_driver_device_list_free(&list);
        return -1;
    }

    snprintf(target->mode, sizeof(target->mode), "%s", is_usb ? "usb" : "2.4g");
    const ganss_open_driver_profile *chosen = profile;
    if (!chosen)
        chosen = ganss_open_driver_profile_for_vidpid(dev->vid, dev->pid);
    if (!chosen)
        chosen = ganss_open_driver_default_profile();
    snprintf(target->profile, sizeof(target->profile), "%s", chosen->key);
    copy_device(&target->dev, dev);

    ganss_open_driver_device_list_free(&list);
    return 0;
}

void ganss_open_driver_lighting_target_free(ganss_open_driver_lighting_target *target)
{
    if (!target)
        return;
    ganss_open_driver_device_free(&target->dev);
    memset(target, 0, sizeof(*target));
}

/* ---------------------------------------------------------------- 报文发送 */

static int light_send_payload(int fd, const uint8_t payload[64], int readback, char **err)
{
    if (ganss_open_driver_feature_send(fd, payload) != 0) {
        ganss_open_driver_set_error(err, "SetFeature 失败");
        return -1;
    }
    if (!readback)
        return 0;
    light_msleep(20);
    uint8_t resp[64];
    if (ganss_open_driver_feature_get(fd, resp, 1000) != 0) {
        ganss_open_driver_set_error(err, "GetFeature 失败");
        return -1;
    }
    return 0;
}

static int light_send_control(int fd, uint8_t opcode, const uint8_t *params,
                              size_t params_len, int readback, char **err)
{
    uint8_t payload[64];
    ganss_open_driver_make_payload(payload, opcode, params, params_len);
    return light_send_payload(fd, payload, readback, err);
}

int ganss_open_driver_set_light(const char *mode,
                                const ganss_open_driver_light_effect *effect,
                                const ganss_open_driver_profile *profile,
                                ganss_open_driver_lighting_target *used, char **err)
{
    ganss_open_driver_lighting_target target;
    if (ganss_open_driver_find_lighting_target(mode, profile, &target, err) != 0)
        return -1;
    const ganss_open_driver_profile *prof = profile;
    if (!prof) {
        prof = ganss_open_driver_profile_find(target.profile);
        if (!prof)
            prof = ganss_open_driver_default_profile();
    }
    if (ganss_open_driver_light_validate(effect, prof, err) != 0) {
        ganss_open_driver_lighting_target_free(&target);
        return -1;
    }

    int rc = 0;
    if (!strcmp(target.mode, "usb")) {
        uint8_t payload[64];
        if (ganss_open_driver_light_payload_usb(effect, payload, err) != 0) {
            ganss_open_driver_lighting_target_free(&target);
            return -1;
        }
        int fd = ganss_open_driver_feature_open(target.dev.path);
        if (fd < 0) {
            ganss_open_driver_set_error(err, "无法打开灯光接口 %s（检查 udev 权限）",
                                        target.dev.path);
            ganss_open_driver_lighting_target_free(&target);
            return -1;
        }
        static const uint8_t PREPARE[7] = { 0, 0, 0, 0, 0, 0, 1 };
        if (light_send_control(fd, 0x18, NULL, 0, 1, err) != 0 ||
            light_send_control(fd, 0x13, PREPARE, sizeof(PREPARE), 1, err) != 0 ||
            light_send_payload(fd, payload, 1, err) != 0 ||
            light_send_control(fd, 0x02, NULL, 0, 1, err) != 0 ||
            light_send_control(fd, 0xF0, NULL, 0, 0, err) != 0)
            rc = -1;
        ganss_open_driver_feature_close(fd);
    } else {
        uint8_t frame[32];
        if (ganss_open_driver_light_payload_wireless(effect, frame, err) != 0) {
            ganss_open_driver_lighting_target_free(&target);
            return -1;
        }
        int fd = ganss_open_driver_raw_open(target.dev.path);
        if (fd < 0) {
            ganss_open_driver_set_error(err, "无法打开 2.4G 接口 %s（检查 udev 权限）",
                                        target.dev.path);
            ganss_open_driver_lighting_target_free(&target);
            return -1;
        }
        if (ganss_open_driver_raw_write(fd, frame, sizeof(frame)) != 0) {
            ganss_open_driver_set_error(err, "写入 2.4G 灯光帧失败");
            rc = -1;
        }
        light_msleep(10);
        ganss_open_driver_raw_close(fd);
    }

    if (rc == 0 && used) {
        *used = target;
    } else {
        ganss_open_driver_lighting_target_free(&target);
    }
    return rc;
}

int ganss_open_driver_set_light_off(const char *mode,
                                    const ganss_open_driver_profile *profile,
                                    ganss_open_driver_lighting_target *used, char **err)
{
    ganss_open_driver_light_effect effect;
    ganss_open_driver_light_default(&effect);
    effect.mode = GANSS_OPEN_DRIVER_LIGHT_MODE_OFF;
    return ganss_open_driver_set_light(mode, &effect, profile, used, err);
}

/* ---------------------------------------------------------------- 逐键 */

void ganss_open_driver_build_per_key_payload(const uint8_t *rgb144, uint8_t out[576])
{
    memset(out, 0, GANSS_OPEN_DRIVER_PER_KEY_PAYLOAD_LEN);
    for (int i = 0; i < GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT; i++) {
        out[i * 4] = (uint8_t)(i & 0xFF);
        if (rgb144) {
            out[i * 4 + 1] = rgb144[i * 3];
            out[i * 4 + 2] = rgb144[i * 3 + 1];
            out[i * 4 + 3] = rgb144[i * 3 + 2];
        }
    }
    out[574] = 0xAA;
    out[575] = 0x55;
}

static int require_usb_target(ganss_open_driver_lighting_target *target,
                              const char *mode,
                              const ganss_open_driver_profile *profile, char **err)
{
    if (ganss_open_driver_find_lighting_target(mode, profile, target, err) != 0)
        return -1;
    if (strcmp(target->mode, "usb") != 0) {
        ganss_open_driver_set_error(err,
            "逐键灯光只能通过 USB 有线写入。请插上 USB 线并把键盘切到有线模式。");
        ganss_open_driver_lighting_target_free(target);
        return -1;
    }
    return 0;
}

int ganss_open_driver_apply_per_key_colors(const uint8_t *rgb144,
                                           const char *mode,
                                           const ganss_open_driver_profile *profile,
                                           ganss_open_driver_lighting_target *used,
                                           char **err)
{
    ganss_open_driver_lighting_target target;
    if (require_usb_target(&target, mode, profile, err) != 0)
        return -1;
    int fd = ganss_open_driver_feature_open(target.dev.path);
    if (fd < 0) {
        ganss_open_driver_set_error(err, "无法打开灯光接口 %s（检查 udev 权限）",
                                    target.dev.path);
        ganss_open_driver_lighting_target_free(&target);
        return -1;
    }
    uint8_t payload[GANSS_OPEN_DRIVER_PER_KEY_PAYLOAD_LEN];
    ganss_open_driver_build_per_key_payload(rgb144, payload);
    uint8_t realtime[64];
    memset(realtime, 0, sizeof(realtime));
    realtime[0] = 0x80;
    realtime[5] = 0x05;
    realtime[9] = 0xAA;
    realtime[10] = 0x55;
    static const uint8_t PREPARE[7] = { 0, 0, 0, 0, 0, 0, 1 };
    static const uint8_t PER_KEY_PREPARE[7] = { 0, 0, 0, 0, 0, 0, 9 };

    int rc = 0;
    if (light_send_control(fd, 0x18, NULL, 0, 1, err) != 0 ||
        light_send_control(fd, 0x13, PREPARE, sizeof(PREPARE), 1, err) != 0 ||
        light_send_payload(fd, realtime, 0, err) != 0 ||
        light_send_control(fd, 0x02, NULL, 0, 1, err) != 0 ||
        light_send_control(fd, 0xF0, NULL, 0, 1, err) != 0 ||
        light_send_control(fd, 0x18, NULL, 0, 1, err) != 0 ||
        light_send_control(fd, 0x23, PER_KEY_PREPARE, sizeof(PER_KEY_PREPARE), 1, err) != 0)
        rc = -1;
    for (int i = 0; rc == 0 && i < GANSS_OPEN_DRIVER_PER_KEY_CHUNK_COUNT; i++) {
        if (light_send_payload(fd, payload + i * GANSS_OPEN_DRIVER_PER_KEY_CHUNK_LEN, 0, err) != 0)
            rc = -1;
    }
    if (rc == 0 && light_send_control(fd, 0x02, NULL, 0, 1, err) != 0)
        rc = -1;
    ganss_open_driver_feature_close(fd);

    if (rc == 0 && used) {
        *used = target;
    } else {
        ganss_open_driver_lighting_target_free(&target);
    }
    return rc;
}

int ganss_open_driver_clear_per_key_colors(const char *mode,
                                           const ganss_open_driver_profile *profile,
                                           ganss_open_driver_lighting_target *used,
                                           char **err)
{
    ganss_open_driver_lighting_target target;
    if (require_usb_target(&target, mode, profile, err) != 0)
        return -1;
    int fd = ganss_open_driver_feature_open(target.dev.path);
    if (fd < 0) {
        ganss_open_driver_set_error(err, "无法打开灯光接口 %s（检查 udev 权限）",
                                    target.dev.path);
        ganss_open_driver_lighting_target_free(&target);
        return -1;
    }
    static const uint8_t CLEAR_PREPARE[7] = { 0, 0, 0, 0, 0, 0, 8 };
    uint8_t zero[64];
    memset(zero, 0, sizeof(zero));
    int rc = 0;
    if (light_send_control(fd, 0x19, NULL, 0, 1, err) != 0 ||
        light_send_control(fd, 0x15, CLEAR_PREPARE, sizeof(CLEAR_PREPARE), 1, err) != 0)
        rc = -1;
    for (int i = 0; rc == 0 && i < 8; i++) {
        if (light_send_payload(fd, zero, 0, err) != 0)
            rc = -1;
    }
    if (rc == 0 && light_send_control(fd, 0x02, NULL, 0, 1, err) != 0)
        rc = -1;
    ganss_open_driver_feature_close(fd);

    if (rc == 0 && used) {
        *used = target;
    } else {
        ganss_open_driver_lighting_target_free(&target);
    }
    return rc;
}

/* ---------------------------------------------------------------- 按键表 */

typedef struct {
    const char *name;
    int index;
} KeyEntry;

static const KeyEntry KEYS[] = {
    { "Esc", 1 }, { "F1", 2 }, { "F2", 3 }, { "F3", 4 }, { "F4", 5 },
    { "F5", 6 }, { "F6", 7 }, { "F7", 8 }, { "F8", 9 }, { "F9", 10 },
    { "F10", 11 }, { "F11", 12 }, { "F12", 13 }, { "VOLINC", 14 },
    { "VOLDEC", 15 }, { "MUTE", 16 }, { "~`", 19 }, { "!1", 20 },
    { "@2", 21 }, { "#3", 22 }, { "$4", 23 }, { "%5", 24 }, { "^6", 25 },
    { "&7", 26 }, { "*8", 27 }, { "(9", 28 }, { ")0", 29 }, { "_-", 30 },
    { "+=", 31 }, { "Num", 32 }, { "//", 33 }, { "*", 34 }, { "VOLDEC", 36 },
    { "Tab", 37 }, { "Q", 38 }, { "W", 39 }, { "E", 40 }, { "R", 41 },
    { "T", 42 }, { "Y", 43 }, { "U", 44 }, { "I", 45 }, { "O", 46 },
    { "P", 47 }, { "{[", 48 }, { "}}", 49 }, { "7", 50 }, { "8", 51 },
    { "9", 52 }, { "CapsLock", 55 }, { "A", 56 }, { "S", 57 }, { "D", 58 },
    { "F", 59 }, { "G", 60 }, { "H", 61 }, { "J", 62 }, { "K", 63 },
    { "L", 64 }, { ":;", 65 }, { "\"'", 66 }, { "|\\", 67 }, { "4", 68 },
    { "5", 69 }, { "6", 70 }, { "G1", 71 }, { "Shift_L", 73 }, { "Z", 74 },
    { "X", 75 }, { "C", 76 }, { "V", 77 }, { "B", 78 }, { "N", 79 },
    { "M", 80 }, { ",<", 81 }, { ".>", 82 }, { "/?", 83 }, { "Shift_R", 84 },
    { "Enter", 85 }, { "1", 86 }, { "2", 87 }, { "3", 88 }, { "MUTE", 89 },
    { "Ctrl_L", 91 }, { "Win_L", 92 }, { "Alt_L", 93 }, { "Space", 94 },
    { "Alt_R", 95 }, { "Fn", 96 }, { "APP", 97 }, { "Ctrl_R", 98 },
    { "←", 99 }, { "↓", 100 }, { "↑", 101 }, { "→", 102 },
    { "Backspace", 103 }, { "0", 104 }, { ".", 105 }, { "Enter", 106 },
    { "CALC", 109 }, { "PRINT", 112 }, { "SCROOL", 113 }, { "pause", 115 },
    { "Insert", 116 }, { "Home", 117 }, { "PgUp", 118 }, { "Del", 119 },
    { "End", 120 }, { "PgDn", 121 }, { "-", 122 }, { "+", 123 },
    { "VOLINC", 124 },
};

static const size_t KEY_COUNT = sizeof(KEYS) / sizeof(KEYS[0]);

size_t ganss_open_driver_key_count(void)
{
    return KEY_COUNT;
}

const char *ganss_open_driver_key_name_at(size_t i, int *index)
{
    if (i >= KEY_COUNT)
        return NULL;
    if (index)
        *index = KEYS[i].index;
    return KEYS[i].name;
}

const char *ganss_open_driver_key_name(int index)
{
    for (size_t i = 0; i < KEY_COUNT; i++) {
        if (KEYS[i].index == index)
            return KEYS[i].name;
    }
    static char buf[32];
    snprintf(buf, sizeof(buf), "LED %d", index);
    return buf;
}

int ganss_open_driver_resolve_key(const char *text, int *index, char **err)
{
    if (!text || !text[0]) {
        ganss_open_driver_set_error(err, "按键名不能为空");
        return -1;
    }
    char buf[64];
    snprintf(buf, sizeof(buf), "%s", text);
    size_t len = strlen(buf);
    while (len > 0 && isspace((unsigned char)buf[len - 1]))
        buf[--len] = '\0';
    char *start = buf;
    while (isspace((unsigned char)*start))
        start++;

    if (start[0] == '#' || (tolower((unsigned char)start[0]) == 'l' &&
                            tolower((unsigned char)start[1]) == 'e' &&
                            tolower((unsigned char)start[2]) == 'd')) {
        const char *num = start[0] == '#' ? start + 1 : start + 3;
        char *end = NULL;
        long value = strtol(num, &end, 0);
        if (!end || end == num || *end != '\0' ||
            value < 0 || value >= GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT) {
            ganss_open_driver_set_error(err, "逐键记录编号必须在 0..143 之间：%s", start);
            return -1;
        }
        *index = (int)value;
        return 0;
    }

    static const struct {
        const char *alias;
        int index;
    } ALIASES[] = {
        { "esc", 1 }, { "escape", 1 }, { "space", 94 }, { "spacebar", 94 },
        { "backspace", 103 }, { "bksp", 103 }, { "enter", 85 }, { "return", 85 },
        { "numpadenter", 106 }, { "numpad_enter", 106 },
        { "left", 99 }, { "down", 100 }, { "up", 101 }, { "right", 102 },
        { "ctrl", 91 }, { "control", 91 }, { "lctrl", 91 }, { "ctrl_l", 91 },
        { "rctrl", 98 }, { "ctrl_r", 98 }, { "shift", 73 }, { "lshift", 73 },
        { "shift_l", 73 }, { "rshift", 84 }, { "shift_r", 84 },
        { "alt", 93 }, { "lalt", 93 }, { "alt_l", 93 }, { "ralt", 95 },
        { "alt_r", 95 }, { "win", 92 }, { "win_l", 92 }, { "super", 92 },
        { "meta", 92 }, { "cmd", 92 }, { "gui", 92 }, { "fn", 96 },
        { "app", 97 }, { "menu", 97 }, { "caps", 55 }, { "capslock", 55 },
        { "tab", 37 }, { "volinc", 14 }, { "volume_up", 14 }, { "vol_up", 14 },
        { "vol+", 14 }, { "voldec", 15 }, { "volume_down", 15 },
        { "vol_down", 15 }, { "vol-", 15 }, { "mute", 16 },
        { "ins", 116 }, { "insert", 116 }, { "del", 119 }, { "delete", 119 },
        { "pgup", 118 }, { "pageup", 118 }, { "pgdn", 121 }, { "pagedown", 121 },
        { "home", 117 }, { "end", 120 }, { "print", 112 }, { "printscreen", 112 },
        { "prtsc", 112 }, { "scroll", 113 }, { "scrool", 113 },
        { "scroll_lock", 113 }, { "pause", 115 }, { "calc", 109 },
        { "calculator", 109 }, { "num", 32 }, { "numlock", 32 },
        { "~", 19 }, { "`", 19 }, { "~`", 19 }, { "plus", 123 }, { "+", 123 },
        { "minus", 122 }, { "-", 122 }, { "g1", 71 },
    };
    for (size_t i = 0; i < sizeof(ALIASES) / sizeof(ALIASES[0]); i++) {
        if (str_equal_ci(start, ALIASES[i].alias)) {
            *index = ALIASES[i].index;
            return 0;
        }
    }
    for (size_t i = 0; i < KEY_COUNT; i++) {
        if (str_equal_ci(start, KEYS[i].name)) {
            *index = KEYS[i].index;
            return 0;
        }
    }
    char *end = NULL;
    long value = strtol(start, &end, 10);
    if (end && end != start && *end == '\0' &&
        value >= 0 && value < GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT) {
        *index = (int)value;
        return 0;
    }
    ganss_open_driver_set_error(err, "未知按键：%s（可用按键名或 #0..#143）", start);
    return -1;
}

/* ---------------------------------------------------------------- 本机颜色表 */

int ganss_open_driver_default_key_colors_path(char *buf, size_t buflen)
{
    const char *xdg = getenv("XDG_CONFIG_HOME");
    char base[1024];
    if (xdg && xdg[0])
        snprintf(base, sizeof(base), "%s", xdg);
    else {
        const char *home = getenv("HOME");
        if (!home || !home[0])
            return -1;
        snprintf(base, sizeof(base), "%s/.config", home);
    }
    int n = snprintf(buf, buflen, "%s/ganss-open-driver/per-key-colors.txt", base);
    return (n > 0 && (size_t)n < buflen) ? 0 : -1;
}

static int mkdir_p(const char *path)
{
    char tmp[1024];
    snprintf(tmp, sizeof(tmp), "%s", path);
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            if (mkdir(tmp, 0700) != 0 && errno != EEXIST)
                return -1;
            *p = '/';
        }
    }
    if (mkdir(tmp, 0700) != 0 && errno != EEXIST)
        return -1;
    return 0;
}

int ganss_open_driver_load_key_colors(const char *path, uint8_t rgb144[144 * 3], char **err)
{
    memset(rgb144, 0, GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT * 3);
    if (!path || !path[0])
        return 0;
    FILE *fp = fopen(path, "r");
    if (!fp) {
        if (errno == ENOENT)
            return 0;
        ganss_open_driver_set_error(err, "无法读取逐键颜色文件 %s：%s", path, strerror(errno));
        return -1;
    }
    char line[256];
    int line_no = 0;
    while (fgets(line, sizeof(line), fp)) {
        line_no++;
        char *p = line;
        while (isspace((unsigned char)*p))
            p++;
        if (*p == '\0' || *p == '#')
            continue;
        int index = -1;
        char color[64];
        if (sscanf(p, "%d %63s", &index, color) != 2 ||
            index < 0 || index >= GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT) {
            fclose(fp);
            ganss_open_driver_set_error(err, "逐键颜色文件第 %d 行格式错误：%s", line_no, path);
            return -1;
        }
        uint8_t rgb[3];
        if (ganss_open_driver_parse_color(color, rgb, err) != 0) {
            fclose(fp);
            return -1;
        }
        memcpy(rgb144 + index * 3, rgb, 3);
    }
    fclose(fp);
    return 0;
}

int ganss_open_driver_save_key_colors(const char *path, const uint8_t rgb144[144 * 3], char **err)
{
    if (!path || !path[0]) {
        ganss_open_driver_set_error(err, "逐键颜色文件路径为空");
        return -1;
    }
    char dir[1024];
    snprintf(dir, sizeof(dir), "%s", path);
    char *slash = strrchr(dir, '/');
    if (slash) {
        *slash = '\0';
        if (dir[0] && mkdir_p(dir) != 0) {
            ganss_open_driver_set_error(err, "无法创建目录 %s：%s", dir, strerror(errno));
            return -1;
        }
    }
    char tmp[1100];
    snprintf(tmp, sizeof(tmp), "%s.tmp", path);
    FILE *fp = fopen(tmp, "w");
    if (!fp) {
        ganss_open_driver_set_error(err, "无法写入 %s：%s", tmp, strerror(errno));
        return -1;
    }
    fprintf(fp, "# ganss-open-driver per-key colors\n");
    for (int i = 0; i < GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT; i++) {
        const uint8_t *c = rgb144 + i * 3;
        if (c[0] == 0 && c[1] == 0 && c[2] == 0)
            continue;
        fprintf(fp, "%d %02X%02X%02X\n", i, c[0], c[1], c[2]);
    }
    if (fclose(fp) != 0) {
        remove(tmp);
        ganss_open_driver_set_error(err, "写入逐键颜色文件失败");
        return -1;
    }
    if (rename(tmp, path) != 0) {
        remove(tmp);
        ganss_open_driver_set_error(err, "保存逐键颜色文件失败：%s", strerror(errno));
        return -1;
    }
    return 0;
}
