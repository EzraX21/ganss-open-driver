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

/* 打包完整屏幕缓冲区。frames 每项 240*135*3 字节，delays 单位毫秒。
 * 成功返回 0，*out 用 malloc 分配（调用方 free），*out_len 为长度。 */
int  ganss_open_driver_build_buffer(const uint8_t *const *frames, const int *delays,
                        int nframes, uint8_t **out, size_t *out_len,
                        char **err);

/* ---------------------------------------------------------------- 图片 */

typedef struct {
    uint8_t *rgb;       /* 240*135*3 */
    int      delay_ms;
} ganss_open_driver_frame;

/* 解码图片为统一尺寸的帧列表（不超过 max_frames 帧）。 */
int  ganss_open_driver_load_image(const char *path, int stretch, int max_frames,
                      ganss_open_driver_frame **frames, int *count, char **err);
void ganss_open_driver_frames_free(ganss_open_driver_frame *frames, int count);

/* ---------------------------------------------------------------- 上传 */

typedef void (*ganss_open_driver_progress_fn)(const char *stage, int done, int total,
                                  void *user);

typedef struct {
    char   mode[8];        /* "usb" / "2.4g" */
    int    frames;
    int    units;          /* 块数或包数 */
    int    data_len;
    double seconds;
    char   ctrl_path[512];
    char   bulk_path[512];
} ganss_open_driver_upload_result;

/* 找到上传通道。
 * mode = "auto" / "usb" / "2.4g"。
 * 成功时 *ctrl 必有值，2.4G 模式 *bulk 的 path 为空字符串。 */
int  ganss_open_driver_find_target(const char *mode,
                       ganss_open_driver_device *ctrl, ganss_open_driver_device *bulk, char **err);

/* 把已解码的帧打包并上传。
 * delay_override_ms > 0 时覆盖每帧延迟。
 * 返回 0 成功；否则 *err 有说明，*result 里前半部分字段仍有效。 */
int  ganss_open_driver_upload_frames(const ganss_open_driver_frame *frames, int count,
                         int delay_override_ms,
                         const char *mode, int slot, int verify,
                         ganss_open_driver_progress_fn cb, void *user,
                         ganss_open_driver_upload_result *result, char **err);

/* 便捷函数：解码 + 上传。 */
int  ganss_open_driver_upload_image(const char *path, const char *mode, int slot,
                        int delay_override_ms, int max_frames, int stretch,
                        int verify, ganss_open_driver_progress_fn cb, void *user,
                        ganss_open_driver_upload_result *result, char **err);

#ifdef __cplusplus
}
#endif
#endif /* GANSS_OPEN_DRIVER_H */
