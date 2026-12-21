/* main.c —— GTK4 + libadwaita 图形界面。
 *
 * 界面与协议解耦：所有设备/图片/上传逻辑都在 libganss_open_driver（ganss_open_driver.h）里，
 * 这个文件只负责“交互界面”。
 */
#include "ganss_open_driver.h"

#include <adwaita.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define APP_ID "io.github.ganss_open_driver.GanssOpenDriver"

typedef struct {
    AdwApplicationWindow *win;

    GtkListBox    *devlist;
    GtkButton     *refreshbtn;

    char           imagepath[PATH_MAX];
    AdwActionRow  *imagerow;
    GtkButton     *imagebtn;

    AdwComboRow   *mode;
    AdwComboRow   *profile;
    AdwSpinRow    *slot;
    AdwSpinRow    *delay;
    AdwSpinRow    *maxframes;
    AdwSwitchRow  *stretch;

    GtkButton     *uploadbtn;
    GtkButton     *probebtn;
    GtkProgressBar *bar;
    GtkLabel      *status;
    GtkTextView   *log;

    /* 键盘灯光控件 */
    AdwComboRow   *light_effect;
    GtkEntry      *light_color;
    AdwSwitchRow  *light_colorful;
    AdwSpinRow    *light_brightness;
    AdwSpinRow    *light_speed;
    AdwSpinRow    *light_direction;
    GtkButton     *light_apply_btn;
    GtkButton     *light_off_btn;

    int            busy;

    /* 上传前从界面快照下来的参数（工作线程只读） */
    int            v_slot;
    int            v_delay;
    int            v_maxframes;
    int            v_stretch;
    char           v_mode[8];
    const ganss_open_driver_profile *v_profile;
} App;

static App g_app;

/* ---------------------------------------------------------------- 日志 */

static void log_append(App *a, const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    char msg[1024];
    vsnprintf(msg, sizeof(msg), fmt, ap);
    va_end(ap);

    GtkTextBuffer *buf = gtk_text_view_get_buffer(a->log);
    GtkTextIter end;
    gtk_text_buffer_get_end_iter(buf, &end);
    gtk_text_buffer_insert(buf, &end, msg, -1);
    gtk_text_buffer_insert(buf, &end, "\n", -1);

    /* 滚动到底部 */
    GtkTextMark *mark = gtk_text_buffer_create_mark(buf, NULL, &end, FALSE);
    gtk_text_view_scroll_mark_onscreen(a->log, mark);
    gtk_text_buffer_delete_mark(buf, mark);
}

static void set_status(App *a, const char *text)
{
    gtk_label_set_text(a->status, text);
}

/* ---------------------------------------------------------- 设备列表 */

static const char *mode_string(App *a)
{
    switch (adw_combo_row_get_selected(a->mode)) {
    case 1:  return "usb";
    case 2:  return "2.4g";
    default: return "auto";
    }
}

static const ganss_open_driver_profile *selected_profile(App *a)
{
    guint idx = adw_combo_row_get_selected(a->profile);
    const ganss_open_driver_profile *p = ganss_open_driver_profile_at(idx);
    if (!p)
        p = ganss_open_driver_default_profile();
    return p;
}

static void on_refresh(GtkButton *btn, gpointer user)
{
    (void)btn;
    App *a = user;

    GtkListBoxRow *row;
    while ((row = gtk_list_box_get_row_at_index(a->devlist, 0))) {
        gtk_list_box_remove(a->devlist, GTK_WIDGET(row));
    }

    ganss_open_driver_device_list list;
    char *err = NULL;
    if (ganss_open_driver_list_devices(&list, 1, &err) != 0) {
        log_append(a, "设备枚举失败：%s", err ? err : "无设备");
        return;
    }
    for (size_t i = 0; i < list.count; i++) {
        ganss_open_driver_device *d = &list.items[i];
        GtkWidget *lbl = gtk_label_new(NULL);
        gtk_label_set_xalign(GTK_LABEL(lbl), 0.0);
        gtk_label_set_selectable(GTK_LABEL(lbl), TRUE);
        char *text = g_strdup_printf(
            "<b>%s</b>  <tt>%04x:%04x if=%d  usage=%04x:%04x  "
            "I%d/O%d/F%d</tt>\n<small><tt>%s</tt></small>",
            ganss_open_driver_device_name(d), d->vid, d->pid, d->interface,
            d->usage_page, d->usage, d->report_in, d->report_out,
            d->report_feat, d->path);
        gtk_label_set_markup(GTK_LABEL(lbl), text);
        g_free(text);
        gtk_widget_set_margin_top(lbl, 4);
        gtk_widget_set_margin_bottom(lbl, 4);
        gtk_widget_set_margin_start(lbl, 10);
        gtk_widget_set_margin_end(lbl, 10);
        gtk_list_box_append(a->devlist, lbl);
    }
    ganss_open_driver_device_list_free(&list);
    log_append(a, "已刷新设备（%zu 个接口）。", list.count);
}

/* ---------------------------------------------------------- 选图片 */

static void on_file_chosen(GObject *src, GAsyncResult *res, gpointer user)
{
    App *a = user;
    GError *e = NULL;
    GFile *file = gtk_file_dialog_open_finish(GTK_FILE_DIALOG(src), res, &e);
    if (!file) {
        if (e && !g_error_matches(e, GTK_DIALOG_ERROR, GTK_DIALOG_ERROR_DISMISSED))
            log_append(a, "选择文件失败：%s", e->message);
        if (e)
            g_error_free(e);
        return;
    }
    char *path = g_file_get_path(file);
    if (path) {
        snprintf(a->imagepath, sizeof(a->imagepath), "%s", path);
        adw_action_row_set_subtitle(a->imagerow, path);
        log_append(a, "已选择图片：%s", path);
    }
    g_free(path);
    g_object_unref(file);
}

static void on_pick_image(GtkButton *btn, gpointer user)
{
    (void)btn;
    App *a = user;

    GtkFileDialog *dlg = gtk_file_dialog_new();
    gtk_file_dialog_set_title(dlg, "选择要上传的图片");

    GtkFileFilter *filter = gtk_file_filter_new();
    gtk_file_filter_set_name(filter, "图片（GIF / PNG / JPEG / WebP / BMP）");
    gtk_file_filter_add_mime_type(filter, "image/*");
    const char *pats[] = { "*.gif", "*.png", "*.jpg", "*.jpeg",
                           "*.webp", "*.bmp", NULL };
    for (int i = 0; pats[i]; i++)
        gtk_file_filter_add_pattern(filter, pats[i]);
    GListStore *filters = g_list_store_new(GTK_TYPE_FILE_FILTER);
    g_list_store_append(filters, filter);
    gtk_file_dialog_set_filters(dlg, G_LIST_MODEL(filters));
    g_object_unref(filter);
    g_object_unref(filters);

    gtk_file_dialog_open(dlg, GTK_WINDOW(a->win), NULL,
                         on_file_chosen, a);
    g_object_unref(dlg);
}

/* ------------------------------------------------------------ 探测 */

static void on_probe(GtkButton *btn, gpointer user)
{
    (void)btn;
    App *a = user;

    const char *mode = mode_string(a);
    ganss_open_driver_device ctrl, bulk;
    char *err = NULL;
    if (ganss_open_driver_find_target(mode, selected_profile(a), &ctrl, &bulk, &err) != 0) {
        log_append(a, "探测失败：%s", err ? err : "找不到通道");
        return;
    }
    int fd = ganss_open_driver_feature_open(ctrl.path);
    if (fd < 0) {
        log_append(a, "无法打开 %s（检查 udev 权限）", ctrl.path);
        ganss_open_driver_device_free(&ctrl);
        ganss_open_driver_device_free(&bulk);
        return;
    }
    uint8_t resp[64];
    int ok = ganss_open_driver_send_command(fd, 0x18, NULL, 0, resp, 3, 1000);
    ganss_open_driver_feature_close(fd);

    char hex[3 * 16 + 1];
    for (int i = 0; i < 16; i++)
        snprintf(hex + i * 3, 4, "%02x ", resp[i]);
    hex[48] = '\0';

    log_append(a, "接口 %s", ctrl.path);
    log_append(a, "  -> %s", hex);
    if (ok == 0 && resp[3] == 0x01)
        log_append(a, "  magic=%02x opcode=%02x status=01(OK)  ✓ 有应答",
                   resp[0], resp[1]);
    else
        log_append(a, "  magic=%02x opcode=%02x status=%02x(?)  无有效应答",
                   resp[0], resp[1], resp[3]);

    ganss_open_driver_device_free(&ctrl);
    ganss_open_driver_device_free(&bulk);
}

/* ------------------------------------------------------------ 键盘灯光 */

static void on_light_apply(GtkButton *btn, gpointer user)
{
    (void)btn;
    App *a = user;

    ganss_open_driver_light_effect effect;
    ganss_open_driver_light_default(&effect);

    guint sel = adw_combo_row_get_selected(a->light_effect);
    const ganss_open_driver_light_mode *mode =
        ganss_open_driver_light_mode_at(sel);
    if (mode)
        effect.mode = mode->value;

    uint8_t rgb[3];
    char *err = NULL;
    const char *color_text = gtk_editable_get_text(GTK_EDITABLE(a->light_color));
    if (ganss_open_driver_parse_color(color_text, rgb, &err) != 0) {
        log_append(a, "灯光颜色无效：%s", err ? err : color_text);
        return;
    }
    effect.red = rgb[0];
    effect.green = rgb[1];
    effect.blue = rgb[2];
    effect.colorful = adw_switch_row_get_active(a->light_colorful) ? 1 : 0;
    effect.brightness = (int)adw_spin_row_get_value(a->light_brightness);
    effect.speed = (int)adw_spin_row_get_value(a->light_speed);
    effect.direction = (int)adw_spin_row_get_value(a->light_direction);

    ganss_open_driver_lighting_target used;
    if (ganss_open_driver_set_light(mode_string(a), &effect, selected_profile(a),
                                    &used, &err) != 0) {
        log_append(a, "灯光设置失败：%s", err ? err : "未知错误");
        return;
    }
    log_append(a,
               "灯光已写入（%s，%s）：%s（%d） 颜色 #%02X%02X%02X，多彩 %s，"
               "亮度 %d，速度 %d，方向 %d",
               used.mode, used.dev.path,
               ganss_open_driver_light_mode_name(effect.mode), effect.mode,
               effect.red, effect.green, effect.blue,
               effect.colorful ? "开" : "关",
               effect.brightness, effect.speed, effect.direction);
    set_status(a, "灯光已应用");
    ganss_open_driver_lighting_target_free(&used);
}

static void on_light_off(GtkButton *btn, gpointer user)
{
    (void)btn;
    App *a = user;

    char *err = NULL;
    ganss_open_driver_lighting_target used;
    if (ganss_open_driver_set_light_off(mode_string(a), selected_profile(a),
                                        &used, &err) != 0) {
        log_append(a, "关闭背光失败：%s", err ? err : "未知错误");
        return;
    }
    log_append(a, "已关闭背光（%s，%s）。", used.mode, used.dev.path);
    set_status(a, "背光已关闭");
    ganss_open_driver_lighting_target_free(&used);
}

/* ------------------------------------------------------------ 上传 */

typedef struct {
    App  *app;
    char *stage;
    int   done;
    int   total;
} ProgressMsg;

typedef struct {
    App                   *app;
    int                    rc;
    char                   err[512];
    ganss_open_driver_upload_result    result;
} DoneMsg;

static gboolean progress_idle(gpointer data)
{
    ProgressMsg *m = data;
    App *a = m->app;
    double frac = m->total > 0 ? (double)m->done / m->total : 0.0;
    gtk_progress_bar_set_fraction(a->bar, frac);
    char text[128];
    snprintf(text, sizeof(text), "%s %d/%d", m->stage, m->done, m->total);
    gtk_progress_bar_set_text(a->bar, text);
    set_status(a, text);
    g_free(m->stage);
    g_free(m);
    return G_SOURCE_REMOVE;
}

static void on_progress(const char *stage, int done, int total, void *user)
{
    App *a = user;
    ProgressMsg *m = g_new0(ProgressMsg, 1);
    m->app = a;
    m->stage = g_strdup(stage);
    m->done = done;
    m->total = total;
    g_idle_add(progress_idle, m);
}

static gboolean done_idle(gpointer data)
{
    DoneMsg *m = data;
    App *a = m->app;
    a->busy = 0;
    gtk_widget_set_sensitive(GTK_WIDGET(a->uploadbtn), TRUE);
    gtk_widget_set_sensitive(GTK_WIDGET(a->probebtn), TRUE);
    gtk_widget_set_sensitive(GTK_WIDGET(a->refreshbtn), TRUE);

    if (m->rc == 0) {
        gtk_progress_bar_set_fraction(a->bar, 1.0);
        gtk_progress_bar_set_text(a->bar, "完成");
        set_status(a, "完成");
        log_append(a, "上传完成：%s 模式，%d %s，用时 %.1f 秒，槽位 %d。",
                   m->result.mode, m->result.units,
                   m->result.mode[0] == 'u' ? "块" : "包",
                   m->result.seconds, a->v_slot);
    } else {
        gtk_progress_bar_set_fraction(a->bar, 0.0);
        gtk_progress_bar_set_text(a->bar, "失败");
        set_status(a, "失败");
        log_append(a, "上传失败：%s", m->err[0] ? m->err : "未知错误");
    }
    g_free(m);
    return G_SOURCE_REMOVE;
}

static gpointer upload_thread(gpointer data)
{
    App *a = data;
    DoneMsg *m = g_new0(DoneMsg, 1);
    m->app = a;

    char *err = NULL;
    ganss_open_driver_frame *frames = NULL;
    int count = 0;
    if (ganss_open_driver_load_image(a->imagepath, a->v_stretch, a->v_maxframes,
                         a->v_profile, &frames, &count, &err) != 0) {
        m->rc = -1;
        snprintf(m->err, sizeof(m->err), "%s", err ? err : "解码失败");
        g_idle_add(done_idle, m);
        return NULL;
    }

    m->rc = ganss_open_driver_upload_frames(frames, count, a->v_delay, a->v_mode,
                                a->v_slot, 1, a->v_profile, on_progress, a, &m->result,
                                &err);
    if (m->rc != 0)
        snprintf(m->err, sizeof(m->err), "%s", err ? err : "未知错误");
    ganss_open_driver_frames_free(frames, count);

    g_idle_add(done_idle, m);
    return NULL;
}

static void on_upload(GtkButton *btn, gpointer user)
{
    (void)btn;
    App *a = user;
    if (a->busy)
        return;
    if (!a->imagepath[0]) {
        log_append(a, "请先选择图片。");
        return;
    }

    /* 在主线程里快照界面参数，避免工作线程访问 GTK */
    a->v_slot = (int)adw_spin_row_get_value(a->slot);
    a->v_delay = (int)adw_spin_row_get_value(a->delay);
    a->v_maxframes = (int)adw_spin_row_get_value(a->maxframes);
    a->v_stretch = adw_switch_row_get_active(a->stretch) ? 1 : 0;
    a->v_profile = selected_profile(a);
    snprintf(a->v_mode, sizeof(a->v_mode), "%s", mode_string(a));

    if (a->v_slot < 1 || a->v_slot > 255) {
        log_append(a, "槽位必须在 1..255 之间。");
        return;
    }

    a->busy = 1;
    gtk_widget_set_sensitive(GTK_WIDGET(a->uploadbtn), FALSE);
    gtk_widget_set_sensitive(GTK_WIDGET(a->probebtn), FALSE);
    gtk_widget_set_sensitive(GTK_WIDGET(a->refreshbtn), FALSE);
    gtk_progress_bar_set_fraction(a->bar, 0.0);
    gtk_progress_bar_set_text(a->bar, "准备…");
    set_status(a, "准备…");
    log_append(a, "开始上传：%s（型号 %s，模式 %s，槽位 %d）",
               a->imagepath, a->v_profile->key, a->v_mode, a->v_slot);

    GThread *thread = g_thread_new("upload", upload_thread, a);
    g_thread_unref(thread);
}

/* ------------------------------------------------------------ 界面 */

static GtkWidget *build_device_group(App *a)
{
    AdwPreferencesGroup *group = ADW_PREFERENCES_GROUP(
        adw_preferences_group_new());
    adw_preferences_group_set_title(group, "设备");
    adw_preferences_group_set_description(group,
        "自动识别 GANSS 键盘与 2.4G 接收器的各个 HID 接口。");

    AdwActionRow *row = ADW_ACTION_ROW(adw_action_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(row), "当前接口");
    a->refreshbtn = GTK_BUTTON(gtk_button_new_with_label("刷新"));
    g_signal_connect(a->refreshbtn, "clicked", G_CALLBACK(on_refresh), a);
    adw_action_row_add_suffix(row, GTK_WIDGET(a->refreshbtn));
    adw_action_row_set_activatable_widget(row, GTK_WIDGET(a->refreshbtn));
    adw_preferences_group_add(group, GTK_WIDGET(row));

    a->devlist = GTK_LIST_BOX(gtk_list_box_new());
    gtk_list_box_set_selection_mode(a->devlist, GTK_SELECTION_NONE);
    gtk_widget_add_css_class(GTK_WIDGET(a->devlist), "boxed-list");
    adw_preferences_group_add(group, GTK_WIDGET(a->devlist));

    return GTK_WIDGET(group);
}

static GtkWidget *build_screen_group(App *a)
{
    AdwPreferencesGroup *group = ADW_PREFERENCES_GROUP(
        adw_preferences_group_new());
    adw_preferences_group_set_title(group, "屏幕图片");
    adw_preferences_group_set_description(group,
        "支持 GIF（动画）与 PNG / JPEG / WebP / BMP（单帧）；尺寸按型号自动适配。");

    a->imagerow = ADW_ACTION_ROW(adw_action_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->imagerow), "图片");
    adw_action_row_set_subtitle(a->imagerow, "未选择");
    a->imagebtn = GTK_BUTTON(gtk_button_new_with_label("选择…"));
    g_signal_connect(a->imagebtn, "clicked", G_CALLBACK(on_pick_image), a);
    adw_action_row_add_suffix(a->imagerow, GTK_WIDGET(a->imagebtn));
    adw_action_row_set_activatable_widget(a->imagerow, GTK_WIDGET(a->imagebtn));
    adw_preferences_group_add(group, GTK_WIDGET(a->imagerow));

    a->mode = ADW_COMBO_ROW(adw_combo_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->mode), "连接方式");
    const char *modes[] = { "自动（推荐）", "仅有线 / USB", "仅 2.4G",
                            NULL };
    GtkStringList *ml = gtk_string_list_new(modes);
    adw_combo_row_set_model(a->mode, G_LIST_MODEL(ml));
    g_object_unref(ml);
    adw_preferences_group_add(group, GTK_WIDGET(a->mode));

    a->profile = ADW_COMBO_ROW(adw_combo_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->profile), "型号");
    {
        GtkStringList *pl = gtk_string_list_new(NULL);
        size_t n = ganss_open_driver_profile_count();
        for (size_t i = 0; i < n; i++) {
            const ganss_open_driver_profile *p = ganss_open_driver_profile_at(i);
            char label[160];
            snprintf(label, sizeof(label), "%s（%dx%d）",
                     p->key, p->screen_w, p->screen_h);
            gtk_string_list_append(pl, label);
        }
        adw_combo_row_set_model(a->profile, G_LIST_MODEL(pl));
        g_object_unref(pl);
    }
    adw_preferences_group_add(group, GTK_WIDGET(a->profile));

    a->slot = ADW_SPIN_ROW(adw_spin_row_new_with_range(1, 255, 1));
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->slot), "屏幕槽位");
    adw_spin_row_set_value(a->slot, 1);
    adw_preferences_group_add(group, GTK_WIDGET(a->slot));

    a->delay = ADW_SPIN_ROW(adw_spin_row_new_with_range(0, 255, 5));
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->delay), "统一帧延迟");
    adw_action_row_set_subtitle(ADW_ACTION_ROW(a->delay),
                                "毫秒；0 = 使用图片自带延迟");
    adw_spin_row_set_value(a->delay, 0);
    adw_preferences_group_add(group, GTK_WIDGET(a->delay));

    a->maxframes = ADW_SPIN_ROW(adw_spin_row_new_with_range(1, 108, 1));
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->maxframes), "最大帧数");
    adw_spin_row_set_value(a->maxframes, 108);
    adw_preferences_group_add(group, GTK_WIDGET(a->maxframes));

    a->stretch = ADW_SWITCH_ROW(adw_switch_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->stretch), "拉伸铺满");
    adw_action_row_set_subtitle(ADW_ACTION_ROW(a->stretch),
                                "关闭时保持比例、四周加黑边");
    adw_preferences_group_add(group, GTK_WIDGET(a->stretch));

    return GTK_WIDGET(group);
}

static GtkWidget *build_light_group(App *a)
{
    AdwPreferencesGroup *group = ADW_PREFERENCES_GROUP(
        adw_preferences_group_new());
    adw_preferences_group_set_title(group, "键盘灯光");
    adw_preferences_group_set_description(group,
        "USB 有线与 2.4G 均可写入灯效；旧协议不能读取键盘当前灯效，"
        "未指定的字段使用界面默认值。逐键 RGB 请用命令行。");

    a->light_effect = ADW_COMBO_ROW(adw_combo_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->light_effect), "灯效模式");
    {
        GtkStringList *ml = gtk_string_list_new(NULL);
        for (size_t i = 0; i < ganss_open_driver_light_mode_count(); i++) {
            const ganss_open_driver_light_mode *m =
                ganss_open_driver_light_mode_at(i);
            char label[128];
            snprintf(label, sizeof(label), "%d  %s", m->value, m->name);
            gtk_string_list_append(ml, label);
        }
        adw_combo_row_set_model(a->light_effect, G_LIST_MODEL(ml));
        g_object_unref(ml);
    }
    adw_combo_row_set_selected(a->light_effect, 0);
    adw_preferences_group_add(group, GTK_WIDGET(a->light_effect));

    AdwActionRow *crow = ADW_ACTION_ROW(adw_action_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(crow), "颜色（#RRGGBB）");
    a->light_color = GTK_ENTRY(gtk_entry_new());
    gtk_editable_set_text(GTK_EDITABLE(a->light_color), "#FF0000");
    gtk_editable_set_width_chars(GTK_EDITABLE(a->light_color), 10);
    adw_action_row_add_suffix(crow, GTK_WIDGET(a->light_color));
    adw_preferences_group_add(group, GTK_WIDGET(crow));

    a->light_colorful = ADW_SWITCH_ROW(adw_switch_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->light_colorful), "多彩");
    adw_action_row_set_subtitle(ADW_ACTION_ROW(a->light_colorful),
                                "关闭时使用上面的颜色");
    adw_preferences_group_add(group, GTK_WIDGET(a->light_colorful));

    a->light_brightness = ADW_SPIN_ROW(adw_spin_row_new_with_range(0, 5, 1));
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->light_brightness), "亮度");
    adw_spin_row_set_value(a->light_brightness, 5);
    adw_preferences_group_add(group, GTK_WIDGET(a->light_brightness));

    a->light_speed = ADW_SPIN_ROW(adw_spin_row_new_with_range(0, 5, 1));
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->light_speed), "速度");
    adw_spin_row_set_value(a->light_speed, 3);
    adw_preferences_group_add(group, GTK_WIDGET(a->light_speed));

    a->light_direction = ADW_SPIN_ROW(adw_spin_row_new_with_range(0, 3, 1));
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(a->light_direction), "方向");
    adw_spin_row_set_value(a->light_direction, 0);
    adw_preferences_group_add(group, GTK_WIDGET(a->light_direction));

    AdwActionRow *arow = ADW_ACTION_ROW(adw_action_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(arow), "应用灯光");
    adw_action_row_set_subtitle(arow, "整包下发灯效；不会读取键盘当前设置");
    a->light_apply_btn = GTK_BUTTON(gtk_button_new_with_label("应用到键盘"));
    gtk_widget_add_css_class(GTK_WIDGET(a->light_apply_btn), "suggested-action");
    g_signal_connect(a->light_apply_btn, "clicked", G_CALLBACK(on_light_apply), a);
    adw_action_row_add_suffix(arow, GTK_WIDGET(a->light_apply_btn));
    adw_action_row_set_activatable_widget(arow, GTK_WIDGET(a->light_apply_btn));
    adw_preferences_group_add(group, GTK_WIDGET(arow));

    AdwActionRow *orow = ADW_ACTION_ROW(adw_action_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(orow), "关闭背光");
    adw_action_row_set_subtitle(orow, "发送灯效模式 20");
    a->light_off_btn = GTK_BUTTON(gtk_button_new_with_label("关闭背光"));
    g_signal_connect(a->light_off_btn, "clicked", G_CALLBACK(on_light_off), a);
    adw_action_row_add_suffix(orow, GTK_WIDGET(a->light_off_btn));
    adw_action_row_set_activatable_widget(orow, GTK_WIDGET(a->light_off_btn));
    adw_preferences_group_add(group, GTK_WIDGET(orow));

    return GTK_WIDGET(group);
}

static GtkWidget *build_action_group(App *a)
{
    AdwPreferencesGroup *group = ADW_PREFERENCES_GROUP(
        adw_preferences_group_new());
    adw_preferences_group_set_title(group, "操作");

    AdwActionRow *urow = ADW_ACTION_ROW(adw_action_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(urow), "上传到屏幕");
    a->uploadbtn = GTK_BUTTON(gtk_button_new_with_label("开始上传"));
    gtk_widget_add_css_class(GTK_WIDGET(a->uploadbtn), "suggested-action");
    g_signal_connect(a->uploadbtn, "clicked", G_CALLBACK(on_upload), a);
    adw_action_row_add_suffix(urow, GTK_WIDGET(a->uploadbtn));
    adw_action_row_set_activatable_widget(urow, GTK_WIDGET(a->uploadbtn));
    adw_preferences_group_add(group, GTK_WIDGET(urow));

    AdwActionRow *prow = ADW_ACTION_ROW(adw_action_row_new());
    adw_preferences_row_set_title(ADW_PREFERENCES_ROW(prow), "探测控制通道");
    adw_action_row_set_subtitle(prow, "发送只读查询 04 18，查看是否有应答");
    a->probebtn = GTK_BUTTON(gtk_button_new_with_label("探测"));
    g_signal_connect(a->probebtn, "clicked", G_CALLBACK(on_probe), a);
    adw_action_row_add_suffix(prow, GTK_WIDGET(a->probebtn));
    adw_action_row_set_activatable_widget(prow, GTK_WIDGET(a->probebtn));
    adw_preferences_group_add(group, GTK_WIDGET(prow));

    a->bar = GTK_PROGRESS_BAR(gtk_progress_bar_new());
    gtk_progress_bar_set_show_text(a->bar, TRUE);
    gtk_progress_bar_set_text(a->bar, "空闲");
    gtk_widget_set_margin_top(GTK_WIDGET(a->bar), 6);
    adw_preferences_group_add(group, GTK_WIDGET(a->bar));

    a->status = GTK_LABEL(gtk_label_new("就绪"));
    gtk_label_set_xalign(a->status, 0.0);
    gtk_widget_add_css_class(GTK_WIDGET(a->status), "dim-label");
    adw_preferences_group_add(group, GTK_WIDGET(a->status));

    return GTK_WIDGET(group);
}

static GtkWidget *build_log_view(App *a)
{
    a->log = GTK_TEXT_VIEW(gtk_text_view_new());
    gtk_text_view_set_editable(a->log, FALSE);
    gtk_text_view_set_cursor_visible(a->log, FALSE);
    gtk_text_view_set_monospace(a->log, TRUE);
    gtk_text_view_set_wrap_mode(a->log, GTK_WRAP_WORD_CHAR);
    gtk_widget_set_margin_start(GTK_WIDGET(a->log), 6);
    gtk_widget_set_margin_end(GTK_WIDGET(a->log), 6);
    gtk_widget_set_margin_top(GTK_WIDGET(a->log), 6);
    gtk_widget_set_margin_bottom(GTK_WIDGET(a->log), 6);

    GtkWidget *scroll = gtk_scrolled_window_new();
    gtk_scrolled_window_set_child(GTK_SCROLLED_WINDOW(scroll),
                                  GTK_WIDGET(a->log));
    gtk_widget_set_size_request(scroll, -1, 170);
    gtk_widget_add_css_class(scroll, "card");
    return scroll;
}

static void activate(GtkApplication *app, gpointer user)
{
    (void)user;
    App *a = &g_app;

    a->win = ADW_APPLICATION_WINDOW(adw_application_window_new(app));
    gtk_window_set_title(GTK_WINDOW(a->win), "GANSS 带屏键盘工具");
    gtk_window_set_default_size(GTK_WINDOW(a->win), 640, 980);

    AdwToolbarView *tv = ADW_TOOLBAR_VIEW(adw_toolbar_view_new());
    AdwHeaderBar *hb = ADW_HEADER_BAR(adw_header_bar_new());
    adw_header_bar_set_title_widget(hb,
        GTK_WIDGET(adw_window_title_new("GANSS 带屏键盘", "屏幕换图")));
    adw_toolbar_view_add_top_bar(tv, GTK_WIDGET(hb));

    GtkWidget *box = gtk_box_new(GTK_ORIENTATION_VERTICAL, 24);
    gtk_widget_set_margin_top(box, 18);
    gtk_widget_set_margin_bottom(box, 18);
    gtk_widget_set_margin_start(box, 18);
    gtk_widget_set_margin_end(box, 18);
    gtk_box_append(GTK_BOX(box), build_device_group(a));
    gtk_box_append(GTK_BOX(box), build_screen_group(a));
    gtk_box_append(GTK_BOX(box), build_light_group(a));
    gtk_box_append(GTK_BOX(box), build_action_group(a));
    gtk_box_append(GTK_BOX(box), build_log_view(a));

    GtkWidget *clamp = adw_clamp_new();
    adw_clamp_set_maximum_size(ADW_CLAMP(clamp), 640);
    adw_clamp_set_child(ADW_CLAMP(clamp), box);

    GtkWidget *scroll = gtk_scrolled_window_new();
    gtk_scrolled_window_set_child(GTK_SCROLLED_WINDOW(scroll), clamp);
    adw_toolbar_view_set_content(tv, scroll);
    adw_application_window_set_content(a->win, GTK_WIDGET(tv));

    gtk_window_present(GTK_WINDOW(a->win));

    on_refresh(a->refreshbtn, a);
    log_append(a, "就绪。选择图片后点击“开始上传”。");
    log_append(a, "提示：首次使用请安装 udev 规则，见项目 README。");
}

int main(int argc, char **argv)
{
    adw_init();
    AdwApplication *app = adw_application_new(APP_ID, G_APPLICATION_DEFAULT_FLAGS);
    g_signal_connect(app, "activate", G_CALLBACK(activate), NULL);
    int status = g_application_run(G_APPLICATION(app), argc, argv);
    g_object_unref(app);
    return status;
}
