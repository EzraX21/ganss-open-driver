using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using GanssOpenDriver.Core;
using Microsoft.Win32;

namespace GanssOpenDriver.Wpf;

public partial class MainWindow : Window
{
    private string _imagePath = "";
    private bool _busy;

    public MainWindow()
    {
        InitializeComponent();
        foreach (var p in Profiles.All)
            ProfileBox.Items.Add($"{p.Key}（{p.ScreenW}x{p.ScreenH}）");
        ProfileBox.SelectedIndex = 0;
        foreach (var m in Lighting.Modes)
            EffectBox.Items.Add($"{m.Value}  {m.Name}");
        EffectBox.SelectedIndex = 0;
        OnRefresh(this, new RoutedEventArgs());
        AppendLog("就绪。选择图片后点击“开始上传”。");
        AppendLog("提示：本工具只写屏幕内容，不刷固件。若 USB 模式无法打开设备，"
                + "请以管理员身份运行，或确认官方驱动已安装。");
    }

    // ---------------------------------------------------------------- 工具

    private void AppendLog(string text)
    {
        Log.AppendText(text + Environment.NewLine);
        Log.ScrollToEnd();
    }

    private void SetStatus(string text) => Status.Text = text;

    private string ModeString => ModeBox.SelectedIndex switch
    {
        1 => "usb",
        2 => "2.4g",
        _ => "auto",
    };

    private DeviceProfile SelectedProfile
    {
        get
        {
            var all = Profiles.All;
            int i = ProfileBox.SelectedIndex;
            return i >= 0 && i < all.Count ? all[i] : Profiles.Default;
        }
    }

    private static bool TryInt(TextBox box, int fallback, out int value) =>
        int.TryParse(box.Text.Trim(), NumberStyles.Integer, CultureInfo.InvariantCulture,
            out value) || (value = fallback) == fallback;

    // ---------------------------------------------------------------- 设备

    private void OnRefresh(object sender, RoutedEventArgs e)
    {
        DeviceList.Items.Clear();
        try
        {
            var list = Api.ListDevices(true);
            foreach (var d in list)
                DeviceList.Items.Add($"{d.Label,-64} {d.Name,-14} {d.Path}");
            AppendLog($"已刷新设备（{list.Count} 个接口）。");
        }
        catch (Exception ex)
        {
            AppendLog($"设备枚举失败：{ex.Message}");
        }
    }

    // ---------------------------------------------------------------- 图片

    private void OnBrowse(object sender, RoutedEventArgs e)
    {
        var dlg = new OpenFileDialog
        {
            Title = "选择要上传的图片",
            Filter = "图片 (*.gif;*.png;*.jpg;*.jpeg;*.bmp;*.webp;*.tif;*.tiff)|"
                   + "*.gif;*.png;*.jpg;*.jpeg;*.bmp;*.webp;*.tif;*.tiff|"
                   + "所有文件 (*.*)|*.*",
        };
        if (dlg.ShowDialog(this) == true)
        {
            _imagePath = dlg.FileName;
            ImagePath.Text = _imagePath;
            AppendLog($"已选择图片：{_imagePath}");
        }
    }

    // ---------------------------------------------------------------- 探测

    private void OnProbe(object sender, RoutedEventArgs e)
    {
        try
        {
            var profile = SelectedProfile;
            Api.FindTarget(ModeString, out var ctrl, out var bulk, profile);
            using var ch = Hid.OpenFeature(ctrl.Path);
            Api.SendCommand(ch, 0x18, ReadOnlySpan<byte>.Empty, out var resp, 3, 1000);

            string hex = string.Join(" ", resp.Take(16).Select(b => b.ToString("x2")));
            AppendLog($"型号 {profile.Key}，接口 {ctrl.Path}");
            AppendLog($"  -> {hex}");
            if (Protocol.ResponseOk(resp))
                AppendLog($"  magic={resp[0]:x2} opcode={resp[1]:x2} status=01(OK)  ✓ 有应答");
            else
                AppendLog($"  magic={resp[0]:x2} opcode={resp[1]:x2} status={resp[3]:x2}(?)  无有效应答");
        }
        catch (Exception ex)
        {
            AppendLog($"探测失败：{ex.Message}");
        }
    }

    // ---------------------------------------------------------------- 键盘灯光

    private void OnApplyLight(object sender, RoutedEventArgs e)
    {
        try
        {
            var effect = new LightEffect();
            int modeIndex = EffectBox.SelectedIndex;
            if (modeIndex >= 0 && modeIndex < Lighting.Modes.Count)
                effect.Mode = Lighting.Modes[modeIndex].Value;
            effect.Color = Lighting.ParseColor(ColorBox.Text);
            effect.Colorful = ColorfulBox.IsChecked == true ? 1 : 0;
            TryInt(BrightnessBox, 5, out int brightness);
            TryInt(SpeedBox, 3, out int speed);
            TryInt(DirectionBox, 0, out int direction);
            effect.Brightness = brightness;
            effect.Speed = speed;
            effect.Direction = direction;

            Api.SetLight(effect, ModeString, SelectedProfile);
            AppendLog($"灯光已写入：{Lighting.ModeName(effect.Mode)}（{effect.Mode}），"
                    + $"颜色 {Lighting.FormatColor(effect.Red, effect.Green, effect.Blue)}，"
                    + $"多彩 {(effect.Colorful != 0 ? "开" : "关")}，亮度 {effect.Brightness}，"
                    + $"速度 {effect.Speed}，方向 {effect.Direction}。");
            SetStatus("灯光已应用");
        }
        catch (Exception ex)
        {
            AppendLog($"灯光设置失败：{ex.Message}");
        }
    }

    private void OnLightOff(object sender, RoutedEventArgs e)
    {
        try
        {
            Api.SetLightOff(ModeString, SelectedProfile);
            AppendLog($"已关闭背光（灯效模式 {Lighting.ModeOff}）。");
            SetStatus("背光已关闭");
        }
        catch (Exception ex)
        {
            AppendLog($"关闭背光失败：{ex.Message}");
        }
    }

    // ---------------------------------------------------------------- 上传

    private async void OnUpload(object sender, RoutedEventArgs e)
    {
        if (_busy)
            return;
        if (string.IsNullOrEmpty(_imagePath))
        {
            AppendLog("请先选择图片。");
            return;
        }

        var profile = SelectedProfile;
        TryInt(SlotBox, 1, out int slot);
        TryInt(DelayBox, 0, out int delay);
        TryInt(MaxFramesBox, profile.MaxFrames, out int maxFrames);
        bool stretch = StretchBox.IsChecked == true;
        string mode = ModeString;

        if (slot < 1 || slot > 255)
        {
            AppendLog("槽位必须在 1..255 之间。");
            return;
        }

        _busy = true;
        UploadButton.IsEnabled = false;
        ProbeButton.IsEnabled = false;
        RefreshButton.IsEnabled = false;
        Progress.Value = 0;
        SetStatus("准备…");
        AppendLog($"开始上传：{_imagePath}（型号 {profile.Key}，模式 {mode}，槽位 {slot}）");

        var progress = new Progress<(string stage, int done, int total)>(p =>
        {
            Progress.Value = p.total > 0 ? (double)p.done / p.total : 0;
            SetStatus($"{p.stage} {p.done}/{p.total}");
        });

        try
        {
            var result = await Task.Run(() =>
                Api.UploadImage(_imagePath, mode, slot, delay, maxFrames, stretch,
                    verify: true, profile: profile,
                    progress: (s, d, t) => ((IProgress<(string, int, int)>)progress).Report((s, d, t))));

            Progress.Value = 1;
            SetStatus("完成");
            AppendLog($"上传完成：{result.Mode} 模式，{result.Units} {result.UnitName}，"
                    + $"用时 {result.Seconds:F1} 秒，槽位 {slot}。");
        }
        catch (Exception ex)
        {
            Progress.Value = 0;
            SetStatus("失败");
            AppendLog($"上传失败：{ex.Message}");
        }
        finally
        {
            _busy = false;
            UploadButton.IsEnabled = true;
            ProbeButton.IsEnabled = true;
            RefreshButton.IsEnabled = true;
        }
    }
}
