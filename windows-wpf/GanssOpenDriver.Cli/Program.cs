// Program.cs —— 命令行前端。
//
// 用法：
//   ganss-open-driver list [--all]
//   ganss-open-driver probe [--mode auto|usb|2.4g] [--profile 型号]
//   ganss-open-driver upload <图片> [--mode M] [--profile 型号] [--slot N]
//                      [--delay MS] [--max-frames N] [--stretch] [--no-verify]
//                      [--dry-run]
//   ganss-open-driver lighting {set|off|modes|keys} ...

using System.Globalization;
using GanssOpenDriver.Core;

namespace GanssOpenDriver.Cli;

internal static class Program
{
    private static int Main(string[] args)
    {
        if (args.Length < 1)
        {
            Console.Error.WriteLine("用法：ganss-open-driver {list|probe|upload|lighting} ...");
            return 2;
        }
        return args[0] switch
        {
            "list" => CmdList(HasFlag(args, "--all")),
            "probe" => CmdProbe(GetOption(args, "--mode", "auto") ?? "auto",
                                GetOption(args, "--profile", null)),
            "upload" => CmdUpload(args.Skip(1).ToArray()),
            "lighting" => CmdLighting(args.Skip(1).ToArray()),
            _ => Unknown(args[0]),
        };
    }

    private static int Unknown(string cmd)
    {
        Console.Error.WriteLine($"未知命令：{cmd}");
        return 2;
    }

    private static string? GetOption(string[] args, string name, string? fallback)
    {
        for (int i = 0; i < args.Length - 1; i++)
            if (args[i] == name)
                return args[i + 1];
        return fallback;
    }

    private static bool HasFlag(string[] args, string name) => args.Contains(name);

    /// <summary>把 --profile 的字符串解析成型号；无效时打印可选型号并返回 null。</summary>
    private static DeviceProfile? ResolveProfile(string? key, out int rc)
    {
        rc = 0;
        try
        {
            return Profiles.Resolve(key);
        }
        catch (ArgumentException ex)
        {
            Console.Error.WriteLine(ex.Message);
            rc = 2;
            return null;
        }
    }

    private static int CmdList(bool all)
    {
        try
        {
            var list = Api.ListDevices(!all);
            Console.WriteLine($"{"VID",-6} {"PID",-6} {"IF",-4} {"USAGE",-10} " +
                              $"{"REPORT",-14} {"PRODUCT",-16} PATH");
            Console.WriteLine(new string('-', 100));
            foreach (var d in list)
                Console.WriteLine($"{d.Vid:x4}   {d.Pid:x4}   {d.Interface,-4} " +
                                  $"{d.UsagePage:x4}:{d.Usage:x4} " +
                                  $"{$"I{d.ReportIn}/O{d.ReportOut}/F{d.ReportFeat}",-14} " +
                                  $"{d.Name,-16} {d.Path}");
            if (!all && list.Count == 0)
                Console.Error.WriteLine("没有找到已知型号的设备。可用 `list --all` 查看全部 HID 接口。");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.Message);
            return 1;
        }
    }

    private static int CmdProbe(string mode, string? profileKey)
    {
        var profile = ResolveProfile(profileKey, out int rcp);
        if (profile == null)
            return rcp;
        try
        {
            Api.FindTarget(mode, out var ctrl, out _, profile);
            using var ch = Hid.OpenFeature(ctrl.Path);
            bool ok = Api.SendCommand(ch, 0x18, ReadOnlySpan<byte>.Empty, out var resp, 3, 1000);

            Console.WriteLine($"型号 {profile.Key}，接口 {ctrl.Vid:x4}:{ctrl.Pid:x4} {ctrl.Path}");
            Console.WriteLine("-> " + string.Join(" ", resp.Take(16).Select(b => b.ToString("x2"))));
            if (ok && Protocol.ResponseOk(resp))
            {
                Console.WriteLine($"magic={resp[0]:x2} opcode={resp[1]:x2} status=01(OK)");
                Console.WriteLine("[OK] 该接口有应答");
                return 0;
            }
            Console.WriteLine($"magic={resp[0]:x2} opcode={resp[1]:x2} status={resp[3]:x2}(?)  —— 无有效应答");
            return 1;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.Message);
            return 1;
        }
    }

    private static int CmdUpload(string[] args)
    {
        string? image = null;
        string mode = "auto";
        string? profileKey = null;
        int slot = 1, delay = 0, maxFrames = 0;
        bool stretch = false, verify = true, dryRun = false;

        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--mode" when i + 1 < args.Length: mode = args[++i]; break;
                case "--profile" when i + 1 < args.Length: profileKey = args[++i]; break;
                case "--slot" when i + 1 < args.Length:
                    int.TryParse(args[++i], out slot); break;
                case "--delay" when i + 1 < args.Length:
                    int.TryParse(args[++i], out delay); break;
                case "--max-frames" when i + 1 < args.Length:
                    int.TryParse(args[++i], out maxFrames); break;
                case "--stretch": stretch = true; break;
                case "--no-verify": verify = false; break;
                case "--dry-run": dryRun = true; break;
                default:
                    if (!args[i].StartsWith('-'))
                        image = args[i];
                    break;
            }
        }

        if (image is null)
        {
            Console.Error.WriteLine("缺少图片路径");
            return 2;
        }

        var profile = ResolveProfile(profileKey, out int rcp);
        if (profile == null)
            return rcp;

        try
        {
            var frames = ImageLoader.Load(image, stretch, maxFrames, profile);
            int dmin = frames.Min(f => f.DelayMs);
            int dmax = frames.Max(f => f.DelayMs);
            int bufLen = profile.Head + frames.Count * profile.FrameBytes;

            Console.WriteLine($"型号：{profile.Key}（{profile.ScreenW}x{profile.ScreenH}，" +
                              $"最多 {profile.MaxFrames} 帧）");
            Console.WriteLine($"图片：{image}");
            Console.WriteLine($"帧数：{frames.Count}，延迟：{dmin}..{dmax} ms，" +
                              $"缓冲区：{bufLen} 字节");

            if (dryRun)
            {
                Console.WriteLine("--dry-run：不上传。");
                return 0;
            }

            var result = Api.UploadFrames(frames, delay, mode, slot, verify, profile,
                progress: (stage, done, total) =>
                {
                    Console.Error.Write($"\r  {stage} {done}/{total}   ");
                    if (done == total)
                        Console.Error.WriteLine();
                });
            Console.WriteLine($"完成：{result.Mode} 模式，{result.Units} {result.UnitName}，" +
                              $"用时 {result.Seconds:F1} 秒，槽位 {slot}。");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"失败：{ex.Message}");
            return 1;
        }
    }

    // ---------------------------------------------------------------- 灯光

    private static int CmdLighting(string[] args)
    {
        if (args.Length < 1)
        {
            Console.Error.WriteLine("用法：ganss-open-driver lighting {set|off|modes|keys} ...");
            return 2;
        }
        return args[0] switch
        {
            "modes" => CmdLightingModes(),
            "set" => CmdLightingSet(args.Skip(1).ToArray()),
            "off" => CmdLightingOff(args.Skip(1).ToArray()),
            "keys" => CmdLightingKeys(args.Skip(1).ToArray()),
            _ => Unknown("lighting " + args[0]),
        };
    }

    private static int CmdLightingModes()
    {
        Console.WriteLine($"{"VALUE",-5} {"KEY",-12} NAME");
        Console.WriteLine(new string('-', 60));
        foreach (var m in Lighting.Modes)
            Console.WriteLine($"{m.Value,-5} {m.Key,-12} {m.Name}");
        return 0;
    }

    private static int CmdLightingSet(string[] args)
    {
        string mode = "auto";
        string? profileKey = null, effectText = null, colorText = null, colorfulText = null;
        int brightness = -1, speed = -1, direction = -1;
        bool any = false;

        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--mode" when i + 1 < args.Length: mode = args[++i]; break;
                case "--profile" when i + 1 < args.Length: profileKey = args[++i]; break;
                case "--effect" when i + 1 < args.Length:
                    effectText = args[++i]; any = true; break;
                case "--color" when i + 1 < args.Length:
                    colorText = args[++i]; any = true; break;
                case "--colorful" when i + 1 < args.Length:
                    colorfulText = args[++i]; any = true; break;
                case "--brightness" when i + 1 < args.Length:
                    if (!int.TryParse(args[++i], out brightness))
                    {
                        Console.Error.WriteLine("亮度不是整数");
                        return 2;
                    }
                    any = true;
                    break;
                case "--speed" when i + 1 < args.Length:
                    if (!int.TryParse(args[++i], out speed))
                    {
                        Console.Error.WriteLine("速度不是整数");
                        return 2;
                    }
                    any = true;
                    break;
                case "--direction" when i + 1 < args.Length:
                    if (!int.TryParse(args[++i], out direction))
                    {
                        Console.Error.WriteLine("方向不是整数");
                        return 2;
                    }
                    any = true;
                    break;
            }
        }
        if (!any)
        {
            Console.Error.WriteLine("至少指定一个设置项（--effect / --color / --colorful / --brightness / --speed / --direction）。");
            return 2;
        }
        var profile = ResolveProfile(profileKey, out int rcp);
        if (profile == null)
            return rcp;
        try
        {
            var effect = new LightEffect();
            if (effectText != null)
                effect.Mode = Lighting.ResolveMode(effectText);
            if (colorText != null)
            {
                effect.Color = Lighting.ParseColor(colorText);
                if (colorfulText == null)
                    effect.Colorful = 0;
            }
            if (colorfulText != null)
                effect.Colorful = Lighting.ParseColorful(colorfulText);
            if (brightness >= 0)
                effect.Brightness = brightness;
            if (speed >= 0)
                effect.Speed = speed;
            if (direction >= 0)
                effect.Direction = direction;

            Api.SetLight(effect, mode, profile);
            Console.WriteLine($"已写入（{mode}）：");
            Console.WriteLine($"  灯效：{Lighting.ModeName(effect.Mode)}（{effect.Mode}）");
            Console.WriteLine($"  颜色：{Lighting.FormatColor(effect.Red, effect.Green, effect.Blue)}" +
                              $"（{effect.Red},{effect.Green},{effect.Blue}）  多彩：{(effect.Colorful != 0 ? "开" : "关")}");
            Console.WriteLine($"  亮度：{effect.Brightness}  速度：{effect.Speed}  方向：{effect.Direction}");
            Console.WriteLine("  提示：旧协议无法读取键盘当前灯效，未指定的字段使用默认值。");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"设置失败：{ex.Message}");
            return 1;
        }
    }

    private static int CmdLightingOff(string[] args)
    {
        string mode = "auto";
        string? profileKey = null;
        for (int i = 0; i < args.Length; i++)
        {
            if (args[i] == "--mode" && i + 1 < args.Length)
                mode = args[++i];
            else if (args[i] == "--profile" && i + 1 < args.Length)
                profileKey = args[++i];
        }
        var profile = ResolveProfile(profileKey, out int rcp);
        if (profile == null)
            return rcp;
        try
        {
            Api.SetLightOff(mode, profile);
            Console.WriteLine($"已关闭背光（灯效模式 {Lighting.ModeOff}）。");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"关闭背光失败：{ex.Message}");
            return 1;
        }
    }

    private static void PrintKeyColors(IReadOnlyList<Rgb> colors)
    {
        bool printed = false;
        for (int i = 0; i < colors.Count; i++)
        {
            var c = colors[i];
            if (c is { R: 0, G: 0, B: 0 })
                continue;
            Console.WriteLine($"  {Lighting.KeyName(i),-12} #{i,-3} {Lighting.FormatColor(c.R, c.G, c.B)}");
            printed = true;
        }
        if (!printed)
            Console.WriteLine("  全部为黑色");
    }

    private static int CmdLightingKeys(string[] args)
    {
        string mode = "auto";
        string? profileKey = null, allColor = null;
        bool clear = false, show = false;
        var keySpecs = new List<string>();
        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--mode" when i + 1 < args.Length: mode = args[++i]; break;
                case "--profile" when i + 1 < args.Length: profileKey = args[++i]; break;
                case "--all" when i + 1 < args.Length: allColor = args[++i]; break;
                case "--clear": clear = true; break;
                case "--show": show = true; break;
                case "--key" when i + 1 < args.Length: keySpecs.Add(args[++i]); break;
            }
        }
        try
        {
            string path = Lighting.DefaultKeyColorsPath();
            var colors = Lighting.LoadKeyColors(path);
            if (show)
            {
                Console.WriteLine($"本机保存的逐键颜色（{path}）：");
                PrintKeyColors(colors);
                return 0;
            }
            var profile = ResolveProfile(profileKey, out int rcp);
            if (profile == null)
                return rcp;
            if (clear)
            {
                Api.ClearPerKeyColors(mode, profile);
                var black = Lighting.NormalizeKeyColors((IReadOnlyList<Rgb>?)null);
                Lighting.SaveKeyColors(black, path);
                Console.WriteLine($"已清空键盘逐键灯光数据，并重置本机颜色表：{path}");
                return 0;
            }
            var updated = new bool[Lighting.PerKeyRecordCount];
            int updatedCount = 0;
            if (allColor != null)
            {
                var rgb = Lighting.ParseColor(allColor);
                for (int i = 0; i < Lighting.PerKeyRecordCount; i++)
                {
                    colors[i] = rgb;
                    updated[i] = true;
                }
                updatedCount = Lighting.PerKeyRecordCount;
            }
            foreach (var spec in keySpecs)
            {
                int eq = spec.IndexOf('=');
                if (eq < 0)
                {
                    Console.Error.WriteLine($"按键颜色格式应为 KEY=COLOR：{spec}");
                    return 2;
                }
                int index = Lighting.ResolveKey(spec[..eq]);
                colors[index] = Lighting.ParseColor(spec[(eq + 1)..]);
                if (!updated[index])
                {
                    updated[index] = true;
                    updatedCount++;
                }
            }
            if (updatedCount == 0)
            {
                Console.Error.WriteLine("没有指定要修改的按键（使用 --key KEY=COLOR、--all COLOR、--clear 或 --show）。");
                return 2;
            }
            Api.ApplyPerKeyColors(colors, mode, profile);
            Lighting.SaveKeyColors(colors, path);
            Console.WriteLine($"已写入 {updatedCount} 颗灯，本机颜色表：{path}");
            for (int i = 0; i < colors.Count; i++)
            {
                if (!updated[i])
                    continue;
                var c = colors[i];
                Console.WriteLine($"  {Lighting.KeyName(i),-12} #{i,-3} {Lighting.FormatColor(c.R, c.G, c.B)}");
            }
            Console.WriteLine("  逐键颜色仅支持 USB 有线；按 FN+(-) / FN+(+) 可退出实时灯光模式。");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"设置失败：{ex.Message}");
            return 1;
        }
    }
}
