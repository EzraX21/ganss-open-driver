/* cli.c —— 无界面的命令行前端，方便脚本化与真机验证。
 *
 * 用法：
 *   ganss-open-driver-cli list
 *   ganss-open-driver-cli probe [--mode auto|usb|2.4g]
 *   ganss-open-driver-cli upload <图片> [--mode M] [--slot N] [--delay MS]
 *                         [--max-frames N] [--stretch] [--no-verify] [--dry-run]
 *   ganss-open-driver-cli lighting {set|off|modes|keys} ...
 */
#include "ganss_open_driver.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static int cmd_list(int all)
{
    printf("%-6s %-6s %-4s %-10s %-14s %-24s %s\n",
           "VID", "PID", "IF", "USAGE", "REPORT", "PRODUCT", "PATH");
    printf("%s\n", "------------------------------------------------------"
                   "----------------------------------------");
    ganss_open_driver_device_list list;
    char *err = NULL;
    if (ganss_open_driver_list_devices(&list, all ? 0 : 1, &err) != 0) {
        fprintf(stderr, "%s\n", err ? err : "枚举失败");
        if (!all)
            fprintf(stderr, "可用 `list --all` 查看全部 HID 接口。\n");
        return 1;
    }
    for (size_t i = 0; i < list.count; i++) {
        ganss_open_driver_device *d = &list.items[i];
        char report[32];
        snprintf(report, sizeof(report), "I%d/O%d/F%d",
                 d->report_in, d->report_out, d->report_feat);
        printf("%04x   %04x   %-4d %04x:%-4x %-14s %-24s %s\n",
               d->vid, d->pid, d->interface, d->usage_page, d->usage,
               report, ganss_open_driver_device_name(d), d->path);
        struct stat st;
        if (stat(d->path, &st) == 0)
            printf("       %04o uid=%d gid=%d\n",
                   st.st_mode & 0777, st.st_uid, st.st_gid);
    }
    ganss_open_driver_device_list_free(&list);
    return 0;
}

/* 把 --profile 的字符串解析成型号；为 NULL/空用默认型号。 */
static const ganss_open_driver_profile *resolve_profile(const char *key)
{
    if (!key || !key[0])
        return ganss_open_driver_default_profile();
    const ganss_open_driver_profile *p = ganss_open_driver_profile_find(key);
    if (!p) {
        fprintf(stderr, "未知型号 '%s'，可选：", key);
        for (size_t i = 0; i < ganss_open_driver_profile_count(); i++)
            fprintf(stderr, " %s", ganss_open_driver_profile_at(i)->key);
        fprintf(stderr, "\n");
    }
    return p;
}

static int cmd_probe(const char *mode, const ganss_open_driver_profile *profile)
{
    ganss_open_driver_device ctrl, bulk;
    char *err = NULL;
    if (ganss_open_driver_find_target(mode, profile, &ctrl, &bulk, &err) != 0) {
        fprintf(stderr, "%s\n", err ? err : "找不到通道");
        return 1;
    }
    int fd = ganss_open_driver_feature_open(ctrl.path);
    if (fd < 0) {
        fprintf(stderr, "无法打开 %s（检查 udev 权限）\n", ctrl.path);
        ganss_open_driver_device_free(&ctrl);
        ganss_open_driver_device_free(&bulk);
        return 1;
    }
    uint8_t resp[64];
    int ok = ganss_open_driver_send_command(fd, 0x18, NULL, 0, resp, 3, 1000);
    ganss_open_driver_feature_close(fd);

    printf("接口 %04x:%04x %s\n", ctrl.vid, ctrl.pid, ctrl.path);
    printf("-> ");
    for (int i = 0; i < 16; i++)
        printf("%02x ", resp[i]);
    printf("\n");
    if (ok == 0 && resp[3] == 0x01) {
        printf("magic=%02x opcode=%02x status=01(OK)\n", resp[0], resp[1]);
        printf("[OK] 该接口有应答\n");
    } else {
        printf("magic=%02x opcode=%02x status=%02x(?)  —— 无有效应答\n",
               resp[0], resp[1], resp[3]);
    }
    ganss_open_driver_device_free(&ctrl);
    ganss_open_driver_device_free(&bulk);
    return ok == 0 ? 0 : 1;
}

static void progress(const char *stage, int done, int total, void *user)
{
    (void)user;
    fprintf(stderr, "\r  %s %d/%d", stage, done, total);
    if (done == total)
        fprintf(stderr, "\n");
}

static int cmd_upload(int argc, char **argv)
{
    const char *image = NULL, *mode = "auto", *profile_key = NULL;
    int slot = 1, delay = 0, max_frames = 0;
    int stretch = 0, verify = 1, dry_run = 0;

    for (int i = 0; i < argc; i++) {
        if (!strcmp(argv[i], "--mode") && i + 1 < argc)
            mode = argv[++i];
        else if (!strcmp(argv[i], "--profile") && i + 1 < argc)
            profile_key = argv[++i];
        else if (!strcmp(argv[i], "--slot") && i + 1 < argc)
            slot = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--delay") && i + 1 < argc)
            delay = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--max-frames") && i + 1 < argc)
            max_frames = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--stretch"))
            stretch = 1;
        else if (!strcmp(argv[i], "--no-verify"))
            verify = 0;
        else if (!strcmp(argv[i], "--dry-run"))
            dry_run = 1;
        else if (argv[i][0] != '-')
            image = argv[i];
    }
    if (!image) {
        fprintf(stderr, "缺少图片路径\n");
        return 2;
    }

    const ganss_open_driver_profile *profile = resolve_profile(profile_key);
    if (!profile)
        return 2;

    char *err = NULL;
    ganss_open_driver_frame *frames = NULL;
    int count = 0;
    if (ganss_open_driver_load_image(image, stretch, max_frames, profile,
                                     &frames, &count, &err) != 0) {
        fprintf(stderr, "%s\n", err ? err : "解码失败");
        return 1;
    }
    int dmin = frames[0].delay_ms, dmax = frames[0].delay_ms;
    for (int i = 1; i < count; i++) {
        if (frames[i].delay_ms < dmin)
            dmin = frames[i].delay_ms;
        if (frames[i].delay_ms > dmax)
            dmax = frames[i].delay_ms;
    }
    size_t buflen = profile->head +
                    (size_t)count * (size_t)profile->screen_w * profile->screen_h * 2;

    printf("型号：%s（%dx%d，最多 %d 帧）\n",
           profile->key, profile->screen_w, profile->screen_h,
           profile->max_frames);
    printf("图片：%s\n", image);
    printf("帧数：%d，延迟：%d..%d ms，缓冲区：%zu 字节\n",
           count, dmin, dmax, buflen);

    if (dry_run) {
        printf("--dry-run：不上传。\n");
        ganss_open_driver_frames_free(frames, count);
        return 0;
    }

    ganss_open_driver_upload_result res;
    int rc = ganss_open_driver_upload_frames(frames, count, delay, mode, slot, verify,
                                 profile, progress, NULL, &res, &err);
    ganss_open_driver_frames_free(frames, count);
    if (rc != 0) {
        fprintf(stderr, "上传失败：%s\n", err ? err : "未知错误");
        return 1;
    }
    printf("完成：%s 模式，%d %s，用时 %.1f 秒，槽位 %d。\n",
           res.mode, res.units, res.mode[0] == 'u' ? "块" : "包",
           res.seconds, slot);
    return 0;
}

/* ---------------------------------------------------------------- 灯光 */

static int parse_int_arg(const char *text, int *out, const char *label)
{
    char *end = NULL;
    long value = strtol(text, &end, 0);
    if (!end || end == text || *end != '\0') {
        fprintf(stderr, "%s 不是整数：%s\n", label, text);
        return -1;
    }
    *out = (int)value;
    return 0;
}

static void print_light_result(const ganss_open_driver_light_effect *effect,
                               const ganss_open_driver_lighting_target *used)
{
    printf("已写入（%s，%s）：\n", used->mode, used->dev.path);
    printf("  灯效：%s（%d）\n", ganss_open_driver_light_mode_name(effect->mode), effect->mode);
    printf("  颜色：#%02X%02X%02X（%d,%d,%d）  多彩：%s\n",
           effect->red, effect->green, effect->blue,
           effect->red, effect->green, effect->blue,
           effect->colorful ? "开" : "关");
    printf("  亮度：%d  速度：%d  方向：%d\n",
           effect->brightness, effect->speed, effect->direction);
    printf("  提示：旧协议无法读取键盘当前灯效，未指定的字段使用默认值。\n");
}

static int cmd_lighting_modes(void)
{
    printf("%-5s %-12s %s\n", "VALUE", "KEY", "NAME");
    printf("------------------------------------------------------------\n");
    for (size_t i = 0; i < ganss_open_driver_light_mode_count(); i++) {
        const ganss_open_driver_light_mode *m = ganss_open_driver_light_mode_at(i);
        printf("%-5d %-12s %s\n", m->value, m->key, m->name);
    }
    return 0;
}

static int cmd_lighting_set(int argc, char **argv)
{
    const char *mode = "auto", *profile_key = NULL;
    const char *effect_text = NULL, *color_text = NULL, *colorful_text = NULL;
    int brightness = -1, speed = -1, direction = -1;
    int any = 0;

    for (int i = 0; i < argc; i++) {
        if (!strcmp(argv[i], "--mode") && i + 1 < argc)
            mode = argv[++i];
        else if (!strcmp(argv[i], "--profile") && i + 1 < argc)
            profile_key = argv[++i];
        else if (!strcmp(argv[i], "--effect") && i + 1 < argc) {
            effect_text = argv[++i];
            any = 1;
        } else if (!strcmp(argv[i], "--color") && i + 1 < argc) {
            color_text = argv[++i];
            any = 1;
        } else if (!strcmp(argv[i], "--colorful") && i + 1 < argc) {
            colorful_text = argv[++i];
            any = 1;
        } else if (!strcmp(argv[i], "--brightness") && i + 1 < argc) {
            if (parse_int_arg(argv[++i], &brightness, "亮度") != 0)
                return 2;
            any = 1;
        } else if (!strcmp(argv[i], "--speed") && i + 1 < argc) {
            if (parse_int_arg(argv[++i], &speed, "速度") != 0)
                return 2;
            any = 1;
        } else if (!strcmp(argv[i], "--direction") && i + 1 < argc) {
            if (parse_int_arg(argv[++i], &direction, "方向") != 0)
                return 2;
            any = 1;
        }
    }
    if (!any) {
        fprintf(stderr, "至少指定一个设置项（--effect / --color / --colorful / --brightness / --speed / --direction）。\n");
        return 2;
    }
    const ganss_open_driver_profile *profile = resolve_profile(profile_key);
    if (!profile)
        return 2;

    ganss_open_driver_light_effect effect;
    ganss_open_driver_light_default(&effect);
    char *err = NULL;
    if (effect_text && ganss_open_driver_light_resolve_mode(effect_text, &effect.mode, &err) != 0) {
        fprintf(stderr, "%s\n", err ? err : "灯效模式无效");
        return 2;
    }
    if (color_text) {
        uint8_t rgb[3];
        if (ganss_open_driver_parse_color(color_text, rgb, &err) != 0) {
            fprintf(stderr, "%s\n", err ? err : "颜色无效");
            return 2;
        }
        effect.red = rgb[0];
        effect.green = rgb[1];
        effect.blue = rgb[2];
        if (!colorful_text)
            effect.colorful = 0;
    }
    if (colorful_text && ganss_open_driver_parse_colorful(colorful_text, &effect.colorful, &err) != 0) {
        fprintf(stderr, "%s\n", err ? err : "多彩开关无效");
        return 2;
    }
    if (brightness >= 0)
        effect.brightness = brightness;
    if (speed >= 0)
        effect.speed = speed;
    if (direction >= 0)
        effect.direction = direction;

    ganss_open_driver_lighting_target used;
    if (ganss_open_driver_set_light(mode, &effect, profile, &used, &err) != 0) {
        fprintf(stderr, "设置失败：%s\n", err ? err : "未知错误");
        return 1;
    }
    print_light_result(&effect, &used);
    ganss_open_driver_lighting_target_free(&used);
    return 0;
}

static int cmd_lighting_off(int argc, char **argv)
{
    const char *mode = "auto", *profile_key = NULL;
    for (int i = 0; i < argc; i++) {
        if (!strcmp(argv[i], "--mode") && i + 1 < argc)
            mode = argv[++i];
        else if (!strcmp(argv[i], "--profile") && i + 1 < argc)
            profile_key = argv[++i];
    }
    const ganss_open_driver_profile *profile = resolve_profile(profile_key);
    if (!profile)
        return 2;
    char *err = NULL;
    ganss_open_driver_lighting_target used;
    if (ganss_open_driver_set_light_off(mode, profile, &used, &err) != 0) {
        fprintf(stderr, "关闭背光失败：%s\n", err ? err : "未知错误");
        return 1;
    }
    printf("已关闭背光（灯效模式 %d，%s，%s）。\n",
           GANSS_OPEN_DRIVER_LIGHT_MODE_OFF, used.mode, used.dev.path);
    ganss_open_driver_lighting_target_free(&used);
    return 0;
}

static void print_key_colors(const uint8_t *rgb144)
{
    int printed = 0;
    for (int i = 0; i < GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT; i++) {
        const uint8_t *c = rgb144 + i * 3;
        if (c[0] == 0 && c[1] == 0 && c[2] == 0)
            continue;
        printf("  %-12s #%-3d #%02X%02X%02X\n",
               ganss_open_driver_key_name(i), i, c[0], c[1], c[2]);
        printed++;
    }
    if (!printed)
        printf("  全部为黑色\n");
}

static int cmd_lighting_keys(int argc, char **argv)
{
    const char *mode = "auto", *profile_key = NULL;
    const char *all_color = NULL;
    int clear = 0, show = 0;
    char *key_specs[128];
    int key_count = 0;

    for (int i = 0; i < argc; i++) {
        if (!strcmp(argv[i], "--mode") && i + 1 < argc)
            mode = argv[++i];
        else if (!strcmp(argv[i], "--profile") && i + 1 < argc)
            profile_key = argv[++i];
        else if (!strcmp(argv[i], "--all") && i + 1 < argc)
            all_color = argv[++i];
        else if (!strcmp(argv[i], "--clear"))
            clear = 1;
        else if (!strcmp(argv[i], "--show"))
            show = 1;
        else if (!strcmp(argv[i], "--key") && i + 1 < argc) {
            if (key_count >= (int)(sizeof(key_specs) / sizeof(key_specs[0]))) {
                fprintf(stderr, "最多同时指定 %zu 个 --key\n", sizeof(key_specs) / sizeof(key_specs[0]));
                return 2;
            }
            key_specs[key_count++] = argv[++i];
        }
    }

    char path[1024];
    if (ganss_open_driver_default_key_colors_path(path, sizeof(path)) != 0) {
        fprintf(stderr, "无法确定本机颜色表路径（检查 HOME / XDG_CONFIG_HOME）\n");
        return 1;
    }
    uint8_t rgb144[GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT * 3];
    char *err = NULL;
    if (ganss_open_driver_load_key_colors(path, rgb144, &err) != 0) {
        fprintf(stderr, "%s\n", err ? err : "读取本机颜色表失败");
        return 1;
    }
    if (show) {
        printf("本机保存的逐键颜色（%s）：\n", path);
        print_key_colors(rgb144);
        return 0;
    }
    const ganss_open_driver_profile *profile = resolve_profile(profile_key);
    if (!profile)
        return 2;

    if (clear) {
        ganss_open_driver_lighting_target used;
        if (ganss_open_driver_clear_per_key_colors(mode, profile, &used, &err) != 0) {
            fprintf(stderr, "清空失败：%s\n", err ? err : "未知错误");
            return 1;
        }
        ganss_open_driver_lighting_target_free(&used);
        memset(rgb144, 0, sizeof(rgb144));
        if (ganss_open_driver_save_key_colors(path, rgb144, &err) != 0) {
            fprintf(stderr, "%s\n", err ? err : "保存本机颜色表失败");
            return 1;
        }
        printf("已清空键盘逐键灯光数据，并重置本机颜色表：%s\n", path);
        return 0;
    }

    int updated[GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT];
    int updated_count = 0;
    memset(updated, 0, sizeof(updated));

    if (all_color) {
        uint8_t rgb[3];
        if (ganss_open_driver_parse_color(all_color, rgb, &err) != 0) {
            fprintf(stderr, "%s\n", err ? err : "颜色无效");
            return 2;
        }
        for (int i = 0; i < GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT; i++) {
            memcpy(rgb144 + i * 3, rgb, 3);
            updated[i] = 1;
        }
        updated_count = GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT;
    }
    for (int i = 0; i < key_count; i++) {
        char *eq = strchr(key_specs[i], '=');
        if (!eq) {
            fprintf(stderr, "按键颜色格式应为 KEY=COLOR：%s\n", key_specs[i]);
            return 2;
        }
        *eq = '\0';
        int index = -1;
        uint8_t rgb[3];
        if (ganss_open_driver_resolve_key(key_specs[i], &index, &err) != 0) {
            fprintf(stderr, "%s\n", err ? err : "按键名无效");
            return 2;
        }
        if (ganss_open_driver_parse_color(eq + 1, rgb, &err) != 0) {
            fprintf(stderr, "%s\n", err ? err : "颜色无效");
            return 2;
        }
        memcpy(rgb144 + index * 3, rgb, 3);
        if (!updated[index]) {
            updated[index] = 1;
            updated_count++;
        }
    }
    if (updated_count == 0) {
        fprintf(stderr, "没有指定要修改的按键（使用 --key KEY=COLOR、--all COLOR、--clear 或 --show）。\n");
        return 2;
    }

    ganss_open_driver_lighting_target used;
    if (ganss_open_driver_apply_per_key_colors(rgb144, mode, profile, &used, &err) != 0) {
        fprintf(stderr, "设置失败：%s\n", err ? err : "未知错误");
        return 1;
    }
    if (ganss_open_driver_save_key_colors(path, rgb144, &err) != 0) {
        fprintf(stderr, "%s\n", err ? err : "保存本机颜色表失败");
        ganss_open_driver_lighting_target_free(&used);
        return 1;
    }
    printf("已写入 %d 颗灯（%s，%s），本机颜色表：%s\n",
           updated_count, used.mode, used.dev.path, path);
    for (int i = 0; i < GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT; i++) {
        if (!updated[i])
            continue;
        const uint8_t *c = rgb144 + i * 3;
        printf("  %-12s #%-3d #%02X%02X%02X\n",
               ganss_open_driver_key_name(i), i, c[0], c[1], c[2]);
    }
    printf("  逐键颜色仅支持 USB 有线；按 FN+(-) / FN+(+) 可退出实时灯光模式。\n");
    ganss_open_driver_lighting_target_free(&used);
    return 0;
}

static int cmd_lighting(int argc, char **argv)
{
    if (argc < 1) {
        fprintf(stderr, "用法：%s lighting {set|off|modes|keys} ...\n", "ganss-open-driver-cli");
        return 2;
    }
    if (!strcmp(argv[0], "modes"))
        return cmd_lighting_modes();
    if (!strcmp(argv[0], "set"))
        return cmd_lighting_set(argc - 1, argv + 1);
    if (!strcmp(argv[0], "off"))
        return cmd_lighting_off(argc - 1, argv + 1);
    if (!strcmp(argv[0], "keys"))
        return cmd_lighting_keys(argc - 1, argv + 1);
    fprintf(stderr, "未知 lighting 子命令：%s\n", argv[0]);
    return 2;
}

int main(int argc, char **argv)
{
    if (argc < 2) {
        fprintf(stderr, "用法：%s {list|probe|upload|lighting} ...\n", argv[0]);
        return 2;
    }
    const char *cmd = argv[1];
    if (!strcmp(cmd, "list")) {
        int all = 0;
        for (int i = 2; i < argc; i++)
            if (!strcmp(argv[i], "--all"))
                all = 1;
        return cmd_list(all);
    }
    if (!strcmp(cmd, "probe")) {
        const char *mode = "auto", *profile_key = NULL;
        for (int i = 2; i < argc; i++) {
            if (!strcmp(argv[i], "--mode") && i + 1 < argc)
                mode = argv[++i];
            else if (!strcmp(argv[i], "--profile") && i + 1 < argc)
                profile_key = argv[++i];
        }
        const ganss_open_driver_profile *profile = resolve_profile(profile_key);
        if (!profile)
            return 2;
        return cmd_probe(mode, profile);
    }
    if (!strcmp(cmd, "upload"))
        return cmd_upload(argc - 2, argv + 2);
    if (!strcmp(cmd, "lighting"))
        return cmd_lighting(argc - 2, argv + 2);
    fprintf(stderr, "未知命令：%s\n", cmd);
    return 2;
}
