/* image.c —— 用 gdk-pixbuf 解码图片并统一成 240x135 RGB888 帧。
 *
 * gdk-pixbuf 覆盖 GIF（含动画）、PNG、JPEG、WebP、BMP 等格式。
 * 缩放 / 黑边 / 透明合成逻辑对应 docs/protocol.md 第 7 节。
 */
#include "ganss_open_driver.h"

/* gdk-pixbuf 2.44 起动画 API 被标记为过时，但仍然可用且是 GTK 生态里最省事
 * 的 GIF 解码方式，这里显式忽略过时警告。 */
#pragma GCC diagnostic ignored "-Wdeprecated-declarations"

#include <gdk-pixbuf/gdk-pixbuf.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define DEFAULT_DELAY_MS 100

static void canvas_to_rgb(GdkPixbuf *pb, uint8_t *out)
{
    int w = gdk_pixbuf_get_width(pb);
    int h = gdk_pixbuf_get_height(pb);
    int stride = gdk_pixbuf_get_rowstride(pb);
    int nch = gdk_pixbuf_get_n_channels(pb);
    const guint8 *px = gdk_pixbuf_get_pixels(pb);

    for (int y = 0; y < h; y++) {
        const guint8 *row = px + (size_t)y * stride;
        for (int x = 0; x < w; x++) {
            const guint8 *s = row + (size_t)x * nch;
            uint8_t *d = out + ((size_t)y * w + x) * 3;
            d[0] = s[0];
            d[1] = s[1];
            d[2] = s[2];
        }
    }
}

/* 把一帧缩放/居中到 240x135 黑底画布，再转成 RGB888。 */
static uint8_t *fit_frame(GdkPixbuf *src, int stretch)
{
    int sw = gdk_pixbuf_get_width(src);
    int sh = gdk_pixbuf_get_height(src);
    if (sw <= 0 || sh <= 0)
        return NULL;

    GdkPixbuf *canvas = gdk_pixbuf_new(GDK_COLORSPACE_RGB, FALSE, 8,
                                       GANSS_OPEN_DRIVER_SCREEN_W, GANSS_OPEN_DRIVER_SCREEN_H);
    if (!canvas)
        return NULL;
    gdk_pixbuf_fill(canvas, 0x000000);

    if (stretch) {
        gdk_pixbuf_composite(src, canvas, 0, 0,
                             GANSS_OPEN_DRIVER_SCREEN_W, GANSS_OPEN_DRIVER_SCREEN_H, 0, 0,
                             (double)GANSS_OPEN_DRIVER_SCREEN_W / sw,
                             (double)GANSS_OPEN_DRIVER_SCREEN_H / sh,
                             GDK_INTERP_BILINEAR, 255);
    } else {
        double scale = (double)GANSS_OPEN_DRIVER_SCREEN_W / sw;
        double sy = (double)GANSS_OPEN_DRIVER_SCREEN_H / sh;
        if (sy < scale)
            scale = sy;
        int nw = (int)lround(sw * scale);
        int nh = (int)lround(sh * scale);
        if (nw < 1)
            nw = 1;
        if (nh < 1)
            nh = 1;
        if (nw > GANSS_OPEN_DRIVER_SCREEN_W)
            nw = GANSS_OPEN_DRIVER_SCREEN_W;
        if (nh > GANSS_OPEN_DRIVER_SCREEN_H)
            nh = GANSS_OPEN_DRIVER_SCREEN_H;
        int ox = (GANSS_OPEN_DRIVER_SCREEN_W - nw) / 2;
        int oy = (GANSS_OPEN_DRIVER_SCREEN_H - nh) / 2;
        gdk_pixbuf_composite(src, canvas, ox, oy, nw, nh, 0, 0,
                             (double)nw / sw, (double)nh / sh,
                             GDK_INTERP_BILINEAR, 255);
    }

    uint8_t *rgb = malloc((size_t)GANSS_OPEN_DRIVER_SCREEN_W * GANSS_OPEN_DRIVER_SCREEN_H * 3);
    if (rgb)
        canvas_to_rgb(canvas, rgb);
    g_object_unref(canvas);
    return rgb;
}

int ganss_open_driver_load_image(const char *path, int stretch, int max_frames,
                     ganss_open_driver_frame **frames_out, int *count_out, char **err)
{
    *frames_out = NULL;
    *count_out = 0;
    if (max_frames < 1)
        max_frames = GANSS_OPEN_DRIVER_MAX_FRAMES;

    GError *e = NULL;
    GdkPixbufAnimation *anim = gdk_pixbuf_animation_new_from_file(path, &e);
    if (!anim) {
        ganss_open_driver_set_error(err, "无法解码图片 %s：%s", path,
                        e ? e->message : "未知错误");
        if (e)
            g_error_free(e);
        return -1;
    }

    GPtrArray *pixbufs = g_ptr_array_new_with_free_func(g_object_unref);
    GArray *delays = g_array_new(FALSE, FALSE, sizeof(int));

    if (gdk_pixbuf_animation_is_static_image(anim)) {
        GdkPixbuf *pb = gdk_pixbuf_animation_get_static_image(anim);
        int d = DEFAULT_DELAY_MS;
        g_ptr_array_add(pixbufs, g_object_ref(pb));
        g_array_append_val(delays, d);
    } else {
        /* gdk-pixbuf 的 GIF 动画是循环的，advance() 永远返回 TRUE，因此
         * 用“再次遇到同一 GdkPixbuf 指针”来判断一轮结束；同时显式提供
         * 递增的时间，保证迭代器稳定地一帧一帧前进。 */
        GTimeVal t = {0, 0};
        GdkPixbufAnimationIter *it =
            gdk_pixbuf_animation_get_iter(anim, &t);
        GHashTable *seen = g_hash_table_new(g_direct_hash, g_direct_equal);
        while ((int)pixbufs->len < max_frames) {
            GdkPixbuf *pb = gdk_pixbuf_animation_iter_get_pixbuf(it);
            if (g_hash_table_contains(seen, pb))
                break;
            g_hash_table_add(seen, pb);

            int d = gdk_pixbuf_animation_iter_get_delay_time(it);
            if (d < 0)
                d = DEFAULT_DELAY_MS;
            g_ptr_array_add(pixbufs, g_object_ref(pb));
            g_array_append_val(delays, d);

            t.tv_usec += (glong)(d > 0 ? d : DEFAULT_DELAY_MS) * 1000;
            while (t.tv_usec >= 1000000) {
                t.tv_usec -= 1000000;
                t.tv_sec++;
            }
            if (!gdk_pixbuf_animation_iter_advance(it, &t))
                break;
        }
        g_hash_table_unref(seen);
        g_object_unref(it);
    }

    int n = (int)pixbufs->len;
    if (n > max_frames)
        n = max_frames;
    if (n < 1) {
        ganss_open_driver_set_error(err, "图片没有可用的帧");
        g_ptr_array_unref(pixbufs);
        g_array_unref(delays);
        g_object_unref(anim);
        return -1;
    }

    ganss_open_driver_frame *frames = calloc(n, sizeof(ganss_open_driver_frame));
    if (!frames) {
        ganss_open_driver_set_error(err, "内存不足");
        g_ptr_array_unref(pixbufs);
        g_array_unref(delays);
        g_object_unref(anim);
        return -1;
    }

    for (int i = 0; i < n; i++) {
        GdkPixbuf *pb = g_ptr_array_index(pixbufs, i);
        frames[i].rgb = fit_frame(pb, stretch);
        frames[i].delay_ms = g_array_index(delays, int, i);
        if (!frames[i].rgb) {
            for (int j = 0; j < i; j++)
                free(frames[j].rgb);
            free(frames);
            ganss_open_driver_set_error(err, "缩放第 %d 帧失败", i + 1);
            g_ptr_array_unref(pixbufs);
            g_array_unref(delays);
            g_object_unref(anim);
            return -1;
        }
    }

    g_ptr_array_unref(pixbufs);
    g_array_unref(delays);
    g_object_unref(anim);

    *frames_out = frames;
    *count_out = n;
    return 0;
}

void ganss_open_driver_frames_free(ganss_open_driver_frame *frames, int count)
{
    if (!frames)
        return;
    for (int i = 0; i < count; i++)
        free(frames[i].rgb);
    free(frames);
}
