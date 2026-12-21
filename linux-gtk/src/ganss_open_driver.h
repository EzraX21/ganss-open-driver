/* ganss_open_driver.h —— GS3108T-PRO 屏幕工具的公共接口。
 *
 * 这个头文件就是“提供接口”的那一层：它不依赖 GTK，也不依赖具体界面。
 * 任何 C 程序只要链接 libganss_open_driver（hid.c / image.c / upload.c /
 * protocol.c）就能使用：
 *
 *     ganss_open_driver_list_devices()
 *     ganss_open_driver_find_target()
 *     ganss_open_driver_load_image()
 *     ganss_open_driver_upload_frames()
 *     ganss_open_driver_send_command()
 *
 * 所有函数失败时返回非 0，并在 *err（若提供）里放入一条可读的错误信息，
 * 该信息用 ganss_open_driver_free_error() 释放。
 */
#ifndef GANSS_OPEN_DRIVER_H
#define GANSS_OPEN_DRIVER_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---------------------------------------------------------------- 常量 */

/* 默认型号（GS3108T-PRO）的屏幕参数。真正的打包/解码按传入的型号 profile 走，
 * 这里保留这些宏只是为了让不关心多型号的调用方有个默认值可用。 */
#define GANSS_OPEN_DRIVER_SCREEN_W 240
#define GANSS_OPEN_DRIVER_SCREEN_H 135
#define GANSS_OPEN_DRIVER_MAX_FRAMES 108
#define GANSS_OPEN_DRIVER_FRAME_BYTES (GANSS_OPEN_DRIVER_SCREEN_W * GANSS_OPEN_DRIVER_SCREEN_H * 2) /* 64800 */
#define GANSS_OPEN_DRIVER_HEAD 0x100

#define GANSS_OPEN_DRIVER_USB_CHUNK 4096
#define GANSS_OPEN_DRIVER_STREAM_PACKET 28

#define GANSS_OPEN_DRIVER_CTRL_FEATURE_LEN 64
#define GANSS_OPEN_DRIVER_BULK_OUTPUT_LEN 4096
#define GANSS_OPEN_DRIVER_STREAM_LEN 32

/* ---------------------------------------------------------------- 型号 */

/* 一个键盘型号的静态参数。屏幕尺寸等因型号而异，VID/PID 用于识别设备。
 * 新增型号只需在 profiles.c 的 BUILTIN 表里加一条。 */
typedef struct {
    const char *key;         /* 稳定标识，如 "GS3108T-PRO" */
    const char *name;        /* 展示名，如 "GANSS GS3108T-PRO" */
    uint16_t    usb_vid;     /* 有线模式的 VID/PID */
    uint16_t    usb_pid;
    uint16_t    wl_vid;      /* 2.4G 模式的 VID/PID */
    uint16_t    wl_pid;
    int         screen_w;
    int         screen_h;
    int         max_frames;
    unsigned    head;        /* gif_headlength，缓冲区头部长度 */
    int         min_brightness; /* 灯光亮度范围，GS3108T-PRO 为 0..5 */
    int         max_brightness;
    int         min_speed;      /* 灯光速度范围，GS3108T-PRO 为 0..5 */
    int         max_speed;
} ganss_open_driver_profile;

/* 默认型号（GS3108T-PRO）。 */
const ganss_open_driver_profile *ganss_open_driver_default_profile(void);
/* 内置型号表。 */
size_t ganss_open_driver_profile_count(void);
const ganss_open_driver_profile *ganss_open_driver_profile_at(size_t index);
/* 按 key（不区分大小写）查型号，找不到返回 NULL。 */
const ganss_open_driver_profile *ganss_open_driver_profile_find(const char *key);
/* 按 VID/PID 查型号，找不到返回 NULL。 */
const ganss_open_driver_profile *ganss_open_driver_profile_for_vidpid(uint16_t vid,
                                                                      uint16_t pid);
int ganss_open_driver_profile_has_vidpid(const ganss_open_driver_profile *p,
                                         uint16_t vid, uint16_t pid);
/* 是否属于已知设备（内置型号 + 附加设备）。 */
int ganss_open_driver_known_vidpid(uint16_t vid, uint16_t pid);
/* VID/PID 对应的展示名，找不到返回 NULL。 */
const char *ganss_open_driver_name_for_vidpid(uint16_t vid, uint16_t pid);

/* ---------------------------------------------------------------- 错误 */

/* 生成一条错误信息（printf 风格）。反复调用会覆盖上一条。 */
void ganss_open_driver_set_error(char **err, const char *fmt, ...);
void ganss_open_driver_free_error(char **err);

/* ---------------------------------------------------------------- 设备 */

typedef struct {
    char     *path;        /* /dev/hidrawN */
    uint16_t  vid;
    uint16_t  pid;
    int       interface;   /* bInterfaceNumber，未知为 -1 */
    uint16_t  usage_page;
    uint16_t  usage;
    char     *product;     /* HID_NAME */
    int       report_in;   /* 长度不含 report ID */
    int       report_out;
    int       report_feat;
} ganss_open_driver_device;

typedef struct {
    ganss_open_driver_device *items;
    size_t        count;
} ganss_open_driver_device_list;

/* 枚举 HID 设备。only_known!=0 时只返回已知的 VID/PID。 */
int  ganss_open_driver_list_devices(ganss_open_driver_device_list *out, int only_known, char **err);
void ganss_open_driver_device_list_free(ganss_open_driver_device_list *list);
void ganss_open_driver_device_free(ganss_open_driver_device *dev);

/* 设备友好名字（“GS3108T-PRO”“2.4G 接收器”……）。 */
const char *ganss_open_driver_device_name(const ganss_open_driver_device *dev);

/* 打印用的简短描述，写入 buf。 */
void ganss_open_driver_device_label(const ganss_open_driver_device *dev, char *buf, size_t buflen);

/* ---------------------------------------------------------------- 通道 */

/* Feature 通道：open 返回 fd（>=0）或 -1。 */
int  ganss_open_driver_feature_open(const char *path);
int  ganss_open_driver_feature_send(int fd, const uint8_t payload[64]);
int  ganss_open_driver_feature_get(int fd, uint8_t out[64], int timeout_ms);
void ganss_open_driver_feature_close(int fd);

/* 原始读写通道（2.4G / 有线批量）。payload 不含 report ID。 */
int  ganss_open_driver_raw_open(const char *path);
int  ganss_open_driver_raw_write(int fd, const uint8_t *data, size_t len);
int  ganss_open_driver_raw_read(int fd, uint8_t *out, size_t len, int timeout_ms);
void ganss_open_driver_raw_close(int fd);

/* 发一条 0x04 命令并读回 64 字节响应。ok=1 表示 status==0x01。 */
int  ganss_open_driver_send_command(int fd, uint8_t opcode,
                        const uint8_t *params, size_t params_len,
                        uint8_t resp[64], int retries, int timeout_ms);

/* ---------------------------------------------------------------- 协议 */

void ganss_open_driver_rgb_to_565(const uint8_t *rgb, size_t npixels, uint8_t *out);

/* 打包完整屏幕缓冲区。frames 每项 profile->screen_w * profile->screen_h * 3 字节，
 * delays 单位毫秒。profile 为 NULL 时用默认型号。
 * 成功返回 0，*out 用 malloc 分配（调用方 free），*out_len 为长度。 */
int  ganss_open_driver_build_buffer(const uint8_t *const *frames, const int *delays,
                        int nframes, const ganss_open_driver_profile *profile,
                        uint8_t **out, size_t *out_len, char **err);

/* ---------------------------------------------------------------- 图片 */

typedef struct {
    uint8_t *rgb;       /* profile->screen_w * screen_h * 3 */
    int      delay_ms;
} ganss_open_driver_frame;

/* 解码图片为统一尺寸的帧列表（不超过 max_frames 帧）。
 * profile 决定目标尺寸；为 NULL 时用默认型号。max_frames<=0 时用 profile 上限。 */
int  ganss_open_driver_load_image(const char *path, int stretch, int max_frames,
                      const ganss_open_driver_profile *profile,
                      ganss_open_driver_frame **frames, int *count, char **err);
void ganss_open_driver_frames_free(ganss_open_driver_frame *frames, int count);

/* ---------------------------------------------------------------- 上传 */

typedef void (*ganss_open_driver_progress_fn)(const char *stage, int done, int total,
                                  void *user);

typedef struct {
    char   mode[8];        /* "usb" / "2.4g" */
    char   profile[64];    /* 实际使用的型号 key */
    int    frames;
    int    units;          /* 块数或包数 */
    int    data_len;
    double seconds;
    char   ctrl_path[512];
    char   bulk_path[512];
} ganss_open_driver_upload_result;

/* 找到上传通道。
 * mode = "auto" / "usb" / "2.4g"。
 * profile 指定时只在它的 VID/PID 里找；为 NULL 时优先在所有已知型号里找，
 * 都没有再退回到按 HID 接口特征匹配任意厂商接口。
 * 成功时 *ctrl 必有值，2.4G 模式 *bulk 的 path 为空字符串。 */
int  ganss_open_driver_find_target(const char *mode,
                       const ganss_open_driver_profile *profile,
                       ganss_open_driver_device *ctrl, ganss_open_driver_device *bulk, char **err);

/* 把已解码的帧打包并上传。
 * delay_override_ms > 0 时覆盖每帧延迟。profile 为 NULL 时按设备自动识别。
 * 返回 0 成功；否则 *err 有说明，*result 里前半部分字段仍有效。 */
int  ganss_open_driver_upload_frames(const ganss_open_driver_frame *frames, int count,
                         int delay_override_ms,
                         const char *mode, int slot, int verify,
                         const ganss_open_driver_profile *profile,
                         ganss_open_driver_progress_fn cb, void *user,
                         ganss_open_driver_upload_result *result, char **err);

/* 便捷函数：解码 + 上传。 */
int  ganss_open_driver_upload_image(const char *path, const char *mode, int slot,
                        int delay_override_ms, int max_frames, int stretch,
                        int verify, const ganss_open_driver_profile *profile,
                        ganss_open_driver_progress_fn cb, void *user,
                        ganss_open_driver_upload_result *result, char **err);

/* ---------------------------------------------------------------- 键盘灯光 */

/* 灯效模式编号 1..20，20 = 关闭背光；RGB 顺序为 R、G、B。
 * 旧版官方驱动协议只有写入命令，没有读取当前灯效的命令。 */
#define GANSS_OPEN_DRIVER_LIGHT_MODE_MIN 1
#define GANSS_OPEN_DRIVER_LIGHT_MODE_MAX 20
#define GANSS_OPEN_DRIVER_LIGHT_MODE_OFF 20
#define GANSS_OPEN_DRIVER_LIGHT_PAYLOAD_LEN 64
#define GANSS_OPEN_DRIVER_WIRELESS_FRAME_LEN 32
#define GANSS_OPEN_DRIVER_PER_KEY_RECORD_COUNT 144
#define GANSS_OPEN_DRIVER_PER_KEY_PAYLOAD_LEN 576
#define GANSS_OPEN_DRIVER_PER_KEY_CHUNK_LEN 64
#define GANSS_OPEN_DRIVER_PER_KEY_CHUNK_COUNT 9
#define GANSS_OPEN_DRIVER_KEY_COUNT 112

/* 一条完整的灯效设置。官方驱动每次下发都是整包。 */
typedef struct {
    int     mode;        /* 1..20 */
    uint8_t red;
    uint8_t green;
    uint8_t blue;
    int     colorful;    /* 0 = 单色，1 = 多彩 */
    int     brightness;  /* GS3108T-PRO: 0..5，5 = 高亮 */
    int     speed;       /* GS3108T-PRO: 0..5 */
    int     direction;   /* 0..3 */
} ganss_open_driver_light_effect;

/* 灯光接口与连接方式。 */
typedef struct {
    char mode[8];        /* "usb" / "2.4g" */
    char profile[64];    /* 实际使用的型号 key */
    ganss_open_driver_device dev;
} ganss_open_driver_lighting_target;

/* 灯效模式表项。 */
typedef struct {
    int         value;   /* 固件模式号 1..20 */
    const char *key;     /* 英文 key，如 "breathing" */
    const char *name;    /* 中文名，如 "动态呼吸" */
} ganss_open_driver_light_mode;

void ganss_open_driver_light_default(ganss_open_driver_light_effect *effect);
int  ganss_open_driver_light_validate(const ganss_open_driver_light_effect *effect,
                        const ganss_open_driver_profile *profile, char **err);
int  ganss_open_driver_light_payload_usb(const ganss_open_driver_light_effect *effect,
                        uint8_t out[64], char **err);
int  ganss_open_driver_light_payload_wireless(const ganss_open_driver_light_effect *effect,
                        uint8_t out[32], char **err);

size_t ganss_open_driver_light_mode_count(void);
const ganss_open_driver_light_mode *ganss_open_driver_light_mode_at(size_t index);
const char *ganss_open_driver_light_mode_name(int mode);
int  ganss_open_driver_light_resolve_mode(const char *text, int *mode, char **err);
int  ganss_open_driver_parse_color(const char *text, uint8_t rgb[3], char **err);
int  ganss_open_driver_parse_colorful(const char *text, int *colorful, char **err);

/* 找到灯光接口；mode = "auto" / "usb" / "2.4g"。auto 优先 USB。 */
int  ganss_open_driver_find_lighting_target(const char *mode,
                        const ganss_open_driver_profile *profile,
                        ganss_open_driver_lighting_target *target, char **err);
void ganss_open_driver_lighting_target_free(ganss_open_driver_lighting_target *target);

/* 写入完整灯效。used 可为 NULL；成功时填充实际使用的接口。 */
int  ganss_open_driver_set_light(const char *mode,
                        const ganss_open_driver_light_effect *effect,
                        const ganss_open_driver_profile *profile,
                        ganss_open_driver_lighting_target *used, char **err);
int  ganss_open_driver_set_light_off(const char *mode,
                        const ganss_open_driver_profile *profile,
                        ganss_open_driver_lighting_target *used, char **err);

/* 逐键 RGB（仅 USB 有线）。rgb144 为 144 条记录 × 3 字节 RGB，NULL 表示全黑。 */
void ganss_open_driver_build_per_key_payload(const uint8_t *rgb144, uint8_t out[576]);
int  ganss_open_driver_apply_per_key_colors(const uint8_t *rgb144,
                        const char *mode,
                        const ganss_open_driver_profile *profile,
                        ganss_open_driver_lighting_target *used, char **err);
int  ganss_open_driver_clear_per_key_colors(const char *mode,
                        const ganss_open_driver_profile *profile,
                        ganss_open_driver_lighting_target *used, char **err);

/* 按键名 / #编号 → 逐键记录编号 0..143。 */
int  ganss_open_driver_resolve_key(const char *text, int *index, char **err);
const char *ganss_open_driver_key_name(int index);
size_t ganss_open_driver_key_count(void);
const char *ganss_open_driver_key_name_at(size_t i, int *index);

/* 本机逐键颜色表（简单文本格式，每行 “记录编号 RRGGBB”）。 */
int  ganss_open_driver_default_key_colors_path(char *buf, size_t buflen);
int  ganss_open_driver_load_key_colors(const char *path, uint8_t rgb144[144 * 3], char **err);
int  ganss_open_driver_save_key_colors(const char *path, const uint8_t rgb144[144 * 3], char **err);

#ifdef __cplusplus
}
#endif
#endif /* GANSS_OPEN_DRIVER_H */
