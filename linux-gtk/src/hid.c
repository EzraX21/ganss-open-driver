/* hid.c —— Linux 原生 HID 后端。
 *
 * 不依赖 libhidapi：设备通过 sysfs 枚举，数据通过 /dev/hidraw* 读写，
 * Feature Report 用 HIDIOCSFEATURE / HIDIOCGFEATURE ioctl。
 *
 * hidraw 的语义：缓冲区第一个字节始终是 report ID；本设备所有报告都没有
 * 编号，因此这个字节固定为 0。
 */
#include "ganss_open_driver.h"
#include "ganss_open_driver_internal.h"

#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <linux/hidraw.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

/* ---------------------------------------------------------------- 工具 */

static int read_all_text(const char *path, char *buf, size_t buflen)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return -1;
    ssize_t n = read(fd, buf, buflen - 1);
    close(fd);
    if (n < 0)
        return -1;
    buf[n] = '\0';
    /* 去掉结尾空白 */
    while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r' ||
                     buf[n - 1] == ' ' || buf[n - 1] == '\t'))
        buf[--n] = '\0';
    return 0;
}

static int read_int_file(const char *path, int fallback)
{
    char buf[64];
    if (read_all_text(path, buf, sizeof(buf)) != 0)
        return fallback;
    char *end = NULL;
    long v = strtol(buf, &end, 10);
    if (end == buf)
        return fallback;
    return (int)v;
}

/* -------------------------------------------------- report descriptor */

/* 返回 (usage_page, usage, max_in, max_out, max_feat)，长度不含 report ID。 */
static void parse_report_descriptor(const uint8_t *d, size_t len,
                                    int *usage_page, int *usage,
                                    int *max_in, int *max_out, int *max_feat)
{
    size_t i = 0;
    int report_size = 0;
    int report_count = 1;
    int up = 0, us = 0;
    int seen_page = 0, seen_usage = 0;
    int in = 0, out = 0, feat = 0;

    while (i < len) {
        uint8_t item = d[i++];
        if (item == 0xFE) { /* long item */
            if (i + 1 >= len)
                break;
            size_t data_size = d[i];
            i += 2 + data_size;
            continue;
        }
        int bsize = (item & 0x03) == 3 ? 4 : (item & 0x03);
        int btag = (item >> 4) & 0x0F;
        int btype = (item >> 2) & 0x03;
        unsigned value = 0;
        if (bsize) {
            if (i + (size_t)bsize > len)
                break;
            for (int b = 0; b < bsize; b++)
                value |= (unsigned)d[i + b] << (8 * b);
            i += bsize;
        }

        if (btype == 1) { /* Global */
            if (btag == 0 && !seen_page) {
                up = (int)value;
                seen_page = 1;
            } else if (btag == 7) {
                report_size = (int)value;
            } else if (btag == 9) {
                report_count = (int)value;
            }
        } else if (btype == 2) { /* Local */
            if (btag == 0 && !seen_usage) {
                us = (int)value;
                seen_usage = 1;
            }
        } else if (btype == 0) { /* Main */
            int nbytes = (report_count * report_size + 7) / 8;
            if (btag == 8) {
                if (nbytes > in)
                    in = nbytes;
            } else if (btag == 9) {
                if (nbytes > out)
                    out = nbytes;
            } else if (btag == 11) {
                if (nbytes > feat)
                    feat = nbytes;
            }
        }
    }
    *usage_page = up;
    *usage = us;
    *max_in = in;
    *max_out = out;
    *max_feat = feat;
}

/* ------------------------------------------------------------ 枚举 */

static int natural_cmp(const void *a, const void *b)
{
    const char *sa = *(const char *const *)a;
    const char *sb = *(const char *const *)b;
    /* 比较 "hidraw" 后跟的数字 */
    while (*sa && *sb) {
        if (*sa >= '0' && *sa <= '9' && *sb >= '0' && *sb <= '9') {
            long na = strtol(sa, (char **)&sa, 10);
            long nb = strtol(sb, (char **)&sb, 10);
            if (na != nb)
                return na < nb ? -1 : 1;
        } else {
            if (*sa != *sb)
                return (unsigned char)*sa - (unsigned char)*sb;
            sa++;
            sb++;
        }
    }
    return (int)((unsigned char)*sa - (unsigned char)*sb);
}

static int known_vid(uint16_t vid, uint16_t pid)
{
    return (vid == 0x05AC && pid == 0x024F) ||
           (vid == 0x32C2 && pid == 0x0066) ||
           (vid == 0x0C45 && pid == 0x8009) ||
           (vid == 0x0C45 && pid == 0x8801);
}

int ganss_open_driver_list_devices(ganss_open_driver_device_list *out, int only_known, char **err)
{
    out->items = NULL;
    out->count = 0;

    glob_t g;
    if (glob("/sys/class/hidraw/hidraw*", 0, NULL, &g) != 0) {
        ganss_open_driver_set_error(err, "没有找到任何 hidraw 设备");
        return -1;
    }

    /* 先取出所有节点名并做自然排序 */
    size_t n = g.gl_pathc;
    char **names = malloc(n * sizeof(char *));
    if (!names) {
        globfree(&g);
        ganss_open_driver_set_error(err, "内存不足");
        return -1;
    }
    for (size_t i = 0; i < n; i++)
        names[i] = strdup(strrchr(g.gl_pathv[i], '/') + 1);
    qsort(names, n, sizeof(char *), natural_cmp);

    ganss_open_driver_device *arr = calloc(n, sizeof(ganss_open_driver_device));
    if (!arr) {
        for (size_t i = 0; i < n; i++)
            free(names[i]);
        free(names);
        globfree(&g);
        ganss_open_driver_set_error(err, "内存不足");
        return -1;
    }

    size_t count = 0;
    for (size_t i = 0; i < n; i++) {
        char base[512];
        snprintf(base, sizeof(base), "/sys/class/hidraw/%s", names[i]);

        char path[520];
        snprintf(path, sizeof(path), "/dev/%s", names[i]);

        ganss_open_driver_device d;
        memset(&d, 0, sizeof(d));
        d.path = strdup(path);
        d.interface = -1;

        char tmp[1024];
        snprintf(tmp, sizeof(tmp), "%s/device/uevent", base);
        if (read_all_text(tmp, tmp, sizeof(tmp)) == 0) {
            char *line = strtok(tmp, "\n");
            while (line) {
                if (strncmp(line, "HID_ID=", 7) == 0) {
                    unsigned bus = 0, vid = 0, pid = 0;
                    if (sscanf(line + 7, "%x:%x:%x", &bus, &vid, &pid) == 3) {
                        d.vid = (uint16_t)vid;
                        d.pid = (uint16_t)pid;
                    }
                } else if (strncmp(line, "HID_NAME=", 9) == 0) {
                    d.product = strdup(line + 9);
                }
                line = strtok(NULL, "\n");
            }
        }
        if (!d.product)
            d.product = strdup("");

        snprintf(tmp, sizeof(tmp), "%s/device/../bInterfaceNumber", base);
        d.interface = read_int_file(tmp, -1);

        snprintf(tmp, sizeof(tmp), "%s/device/report_descriptor", base);
        int fd = open(tmp, O_RDONLY | O_CLOEXEC);
        if (fd >= 0) {
            uint8_t desc[4096];
            ssize_t dn = read(fd, desc, sizeof(desc));
            close(fd);
            if (dn > 0) {
                int up = 0, us = 0;
                parse_report_descriptor(desc, (size_t)dn, &up, &us,
                                        &d.report_in, &d.report_out,
                                        &d.report_feat);
                d.usage_page = (uint16_t)up;
                d.usage = (uint16_t)us;
            }
        }

        if (only_known && !known_vid(d.vid, d.pid)) {
            free(d.path);
            free(d.product);
            continue;
        }
        arr[count++] = d;
    }

    for (size_t i = 0; i < n; i++)
        free(names[i]);
    free(names);
    globfree(&g);

    if (count == 0) {
        free(arr);
        ganss_open_driver_set_error(err, "没有找到 GS3108T-PRO / 2.4G 接收器");
        return -1;
    }
    out->items = arr;
    out->count = count;
    return 0;
}

void ganss_open_driver_device_list_free(ganss_open_driver_device_list *list)
{
    if (!list || !list->items)
        return;
    for (size_t i = 0; i < list->count; i++)
        ganss_open_driver_device_free(&list->items[i]);
    free(list->items);
    list->items = NULL;
    list->count = 0;
}

void ganss_open_driver_device_free(ganss_open_driver_device *dev)
{
    if (!dev)
        return;
    free(dev->path);
    free(dev->product);
    dev->path = NULL;
    dev->product = NULL;
}

const char *ganss_open_driver_device_name(const ganss_open_driver_device *dev)
{
    if (dev->vid == 0x05AC && dev->pid == 0x024F)
        return "GS3108T-PRO";
    if (dev->vid == 0x32C2 && dev->pid == 0x0066)
        return "2.4G 接收器";
    if (dev->vid == 0x0C45 && dev->pid == 0x8009)
        return "Sonix ISP (8009)";
    if (dev->vid == 0x0C45 && dev->pid == 0x8801)
        return "Sonix ISP (8801)";
    return dev->product ? dev->product : "";
}

void ganss_open_driver_device_label(const ganss_open_driver_device *dev, char *buf, size_t buflen)
{
    snprintf(buf, buflen, "%04x:%04x if=%d usage=%04x:%04x I%d/O%d/F%d",
             dev->vid, dev->pid, dev->interface, dev->usage_page, dev->usage,
             dev->report_in, dev->report_out, dev->report_feat);
}

/* ------------------------------------------------------------ 通道 */

int ganss_open_driver_feature_open(const char *path)
{
    return open(path, O_RDWR | O_CLOEXEC);
}

int ganss_open_driver_feature_send(int fd, const uint8_t payload[64])
{
    uint8_t buf[65];
    buf[0] = 0;
    memcpy(buf + 1, payload, 64);
    if (ioctl(fd, HIDIOCSFEATURE(sizeof(buf)), buf) < 0)
        return -1;
    return 0;
}

int ganss_open_driver_feature_get(int fd, uint8_t out[64], int timeout_ms)
{
    (void)timeout_ms;
    uint8_t buf[65];
    memset(buf, 0, sizeof(buf));
    if (ioctl(fd, HIDIOCGFEATURE(sizeof(buf)), buf) < 0)
        return -1;
    memcpy(out, buf + 1, 64);
    return 0;
}

void ganss_open_driver_feature_close(int fd)
{
    if (fd >= 0)
        close(fd);
}

int ganss_open_driver_raw_open(const char *path)
{
    return open(path, O_RDWR | O_CLOEXEC);
}

int ganss_open_driver_raw_write(int fd, const uint8_t *data, size_t len)
{
    uint8_t *buf = malloc(len + 1);
    if (!buf)
        return -1;
    buf[0] = 0;
    memcpy(buf + 1, data, len);
    size_t off = 0;
    while (off < len + 1) {
        ssize_t n = write(fd, buf + off, len + 1 - off);
        if (n < 0) {
            if (errno == EINTR)
                continue;
            free(buf);
            return -1;
        }
        off += (size_t)n;
    }
    free(buf);
    return 0;
}

int ganss_open_driver_raw_read(int fd, uint8_t *out, size_t len, int timeout_ms)
{
    struct pollfd pfd;
    pfd.fd = fd;
    pfd.events = POLLIN;
    int rc = poll(&pfd, 1, timeout_ms < 0 ? -1 : timeout_ms);
    if (rc <= 0)
        return 0;
    ssize_t n = read(fd, out, len);
    if (n <= 0)
        return 0;
    return (int)n;
}

void ganss_open_driver_raw_close(int fd)
{
    if (fd >= 0)
        close(fd);
}

static void msleep(int ms)
{
    struct timespec ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = (long)(ms % 1000) * 1000000L;
    nanosleep(&ts, NULL);
}

int ganss_open_driver_send_command(int fd, uint8_t opcode,
                       const uint8_t *params, size_t params_len,
                       uint8_t resp[64], int retries, int timeout_ms)
{
    uint8_t payload[64];
    ganss_open_driver_make_payload(payload, opcode, params, params_len);

    if (retries < 1)
        retries = 1;
    for (int attempt = 0; attempt < retries; attempt++) {
        if (ganss_open_driver_feature_send(fd, payload) == 0) {
            msleep(20);
            uint8_t r[64];
            if (ganss_open_driver_feature_get(fd, r, timeout_ms) == 0) {
                if (resp)
                    memcpy(resp, r, 64);
                if (ganss_open_driver_minimal_response_ok(r))
                    return 0;
            }
        }
        msleep(50);
    }
    return -1;
}
