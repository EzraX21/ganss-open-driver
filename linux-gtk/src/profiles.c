/* profiles.c —— GANSS 键盘型号配置（profile）的单一事实来源。
 *
 * 一个型号 = 一组平台无关的参数：VID/PID（有线与 2.4G）、屏幕尺寸、
 * 缓冲区头部长度、最大帧数。新增型号时只需往 BUILTIN 表里加一条。
 *
 * 这些数值可以从官方驱动的 config.xml（VID/PID）与
 * layouts/rgb-keyboard.xml 的 <screen …/> 一行（宽高、头部长度、帧数）抄出来。
 */
#include "ganss_open_driver.h"

#include <string.h>

/* ---------------------------------------------------------------- 内置表 */

static const ganss_open_driver_profile BUILTIN[] = {
    {
        .key = "GS3108T-PRO",
        .name = "GANSS GS3108T-PRO",
        .usb_vid = 0x05AC, .usb_pid = 0x024F,   /* 固件借用 Apple 的 VID/PID */
        .wl_vid = 0x05AC,  .wl_pid = 0x024F,    /* 2.4G 走同一对 VID/PID，接口不同 */
        .screen_w = 240,
        .screen_h = 135,
        .max_frames = 108,
        .head = 0x100,
        .min_brightness = 0,
        .max_brightness = 5,
        .min_speed = 0,
        .max_speed = 5,
    },
};

static const size_t BUILTIN_COUNT = sizeof(BUILTIN) / sizeof(BUILTIN[0]);

/* 与屏幕无关、但可能在 list 里出现的已知设备（仅用于命名）。 */
static const struct {
    uint16_t vid;
    uint16_t pid;
    const char *name;
} EXTRAS[] = {
    { 0x32C2, 0x0066, "2.4G 接收器" },
    { 0x0C45, 0x8009, "Sonix ISP (8009)" },
    { 0x0C45, 0x8801, "Sonix ISP (8801)" },
};

static const size_t EXTRAS_COUNT = sizeof(EXTRAS) / sizeof(EXTRAS[0]);

/* ---------------------------------------------------------------- 查询 */

const ganss_open_driver_profile *ganss_open_driver_default_profile(void)
{
    return &BUILTIN[0];
}

size_t ganss_open_driver_profile_count(void)
{
    return BUILTIN_COUNT;
}

const ganss_open_driver_profile *ganss_open_driver_profile_at(size_t index)
{
    if (index >= BUILTIN_COUNT)
        return NULL;
    return &BUILTIN[index];
}

const ganss_open_driver_profile *ganss_open_driver_profile_find(const char *key)
{
    if (!key || !key[0])
        return NULL;
    for (size_t i = 0; i < BUILTIN_COUNT; i++) {
        const char *a = BUILTIN[i].key;
        const char *b = key;
        while (*a && *b &&
               ( (*a == *b) ||
                 (*a >= 'a' && *a <= 'z' && *a - 32 == *b) ||
                 (*b >= 'a' && *b <= 'z' && *b - 32 == *a) )) {
            a++;
            b++;
        }
        if (*a == '\0' && *b == '\0')
            return &BUILTIN[i];
    }
    return NULL;
}

int ganss_open_driver_profile_has_vidpid(const ganss_open_driver_profile *p,
                                         uint16_t vid, uint16_t pid)
{
    if (!p)
        return 0;
    return (p->usb_vid == vid && p->usb_pid == pid) ||
           (p->wl_vid == vid && p->wl_pid == pid);
}

const ganss_open_driver_profile *ganss_open_driver_profile_for_vidpid(uint16_t vid,
                                                                      uint16_t pid)
{
    for (size_t i = 0; i < BUILTIN_COUNT; i++) {
        if (ganss_open_driver_profile_has_vidpid(&BUILTIN[i], vid, pid))
            return &BUILTIN[i];
    }
    return NULL;
}

int ganss_open_driver_known_vidpid(uint16_t vid, uint16_t pid)
{
    if (ganss_open_driver_profile_for_vidpid(vid, pid))
        return 1;
    for (size_t i = 0; i < EXTRAS_COUNT; i++) {
        if (EXTRAS[i].vid == vid && EXTRAS[i].pid == pid)
            return 1;
    }
    return 0;
}

const char *ganss_open_driver_name_for_vidpid(uint16_t vid, uint16_t pid)
{
    const ganss_open_driver_profile *p =
        ganss_open_driver_profile_for_vidpid(vid, pid);
    if (p)
        return p->name;
    for (size_t i = 0; i < EXTRAS_COUNT; i++) {
        if (EXTRAS[i].vid == vid && EXTRAS[i].pid == pid)
            return EXTRAS[i].name;
    }
    return NULL;
}
