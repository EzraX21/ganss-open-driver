// Program.cs —— 命令行前端。
//
// 用法：
//   ganss-open-driver list
//   ganss-open-driver probe [--mode auto|usb|2.4g]
//   ganss-open-driver upload <图片> [--mode M] [--slot N] [--delay MS]
//                      [--max-frames N] [--stretch] [--no-verify] [--dry-run]

using System.Globalization;
using GanssOpenDriver.Core;

namespace GanssOpenDriver.Cli;

internal static class Program
{
    private static int Main(string[] args)
    {
        if (args.Length < 1)
        {
            Console.Error.WriteLine("用法：ganss-open-driver {list|probe|upload} ...");
            return 2;
        }
        return args[0] switch
        {
            "list" => CmdList(),
            "probe" => CmdProbe(GetOption(args, "--mode", "auto")),
            "upload" => CmdUpload(args.Skip(1).ToArray()),
            _ => Unknown(args[0]),
        };
    }

    private static int Unknown(string cmd)
    {
        Console.Error.WriteLine($"未知命令：{cmd}");
        return 2;
    }

    private static string GetOption(string[] args, string name, string fallback)
    {
        for (int i = 0; i < args.Length - 1; i++)
            if (args[i] == name)
                return args[i + 1];
        return fallback;
    }

    private static bool HasFlag(string[] args, string name) => args.Contains(name);

    private static int CmdList()
    {
        try
        {
            var list = Api.ListDevices(true);
            Console.WriteLine($"{"VID",-6} {"PID",-6} {"IF",-4} {"USAGE",-10} " +
                              $"{"REPORT",-14} {"PRODUCT",-16} PATH");
            Console.WriteLine(new string('-', 100));
            foreach (var d in list)
                Console.WriteLine($"{d.Vid:x4}   {d.Pid:x4}   {d.Interface,-4} " +
                                  $"{d.UsagePage:x4}:{d.Usage:x4} " +
                                  $"{$"I{d.ReportIn}/O{d.ReportOut}/F{d.ReportFeat}",-14} " +
                                  $"{d.Name,-16} {d.Path}");
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.Message);
            return 1;
        }
    }

    private static int CmdProbe(string mode)
    {
        try
        {
            Api.FindTarget(mode, out var ctrl, out _);
            using var ch = Hid.OpenFeature(ctrl.Path);
            bool ok = Api.SendCommand(ch, 0x18, ReadOnlySpan<byte>.Empty, out var resp, 3, 1000);

            Console.WriteLine($"接口 {ctrl.Vid:x4}:{ctrl.Pid:x4} {ctrl.Path}");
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
        int slot = 1, delay = 0, maxFrames = Protocol.MaxFrames;
        bool stretch = false, verify = true, dryRun = false;

        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--mode" when i + 1 < args.Length: mode = args[++i]; break;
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

        try
        {
            var frames = ImageLoader.Load(image, stretch, maxFrames);
            int dmin = frames.Min(f => f.DelayMs);
            int dmax = frames.Max(f => f.DelayMs);
            int bufLen = Protocol.Head + frames.Count * Protocol.FrameBytes;

            Console.WriteLine($"图片：{image}");
            Console.WriteLine($"帧数：{frames.Count}，延迟：{dmin}..{dmax} ms，" +
                              $"缓冲区：{bufLen} 字节");

            if (dryRun)
            {
                Console.WriteLine("--dry-run：不上传。");
                return 0;
            }

            var result = Api.UploadFrames(frames, delay, mode, slot, verify,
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
}
