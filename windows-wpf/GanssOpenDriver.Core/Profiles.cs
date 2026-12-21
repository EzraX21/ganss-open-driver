// Profiles.cs —— GANSS 键盘型号配置（profile）的单一事实来源。
//
// 一个型号 = 一组平台无关的参数：VID/PID（有线与 2.4G）、屏幕尺寸、缓冲区
// 头部长度、最大帧数。新增型号时只需往 Builtin 表里加一条。
//
// 这些数值可以从官方驱动的 config.xml（VID/PID）与
// layouts/rgb-keyboard.xml 的 <screen …/> 一行（宽高、头部长度、帧数）抄出来。

namespace GanssOpenDriver.Core;

/// <summary>一个键盘型号的静态参数。</summary>
public sealed class DeviceProfile
{
    public string Key { get; init; } = "";      // 稳定标识，如 "GS3108T-PRO"
    public string Name { get; init; } = "";     // 展示名，如 "GANSS GS3108T-PRO"
    public ushort UsbVid { get; init; }
    public ushort UsbPid { get; init; }
    public ushort WlVid { get; init; }          // 2.4G 模式的 VID/PID
    public ushort WlPid { get; init; }
    public int ScreenW { get; init; }
    public int ScreenH { get; init; }
    public int MaxFrames { get; init; }
    public int Head { get; init; } = 0x100;     // gif_headlength，缓冲区头部长度
    public int MinBrightness { get; init; } = 0; // 灯光亮度范围
    public int MaxBrightness { get; init; } = 5;
    public int MinSpeed { get; init; } = 0;      // 灯光速度范围
    public int MaxSpeed { get; init; } = 5;

    public int FrameBytes => ScreenW * ScreenH * 2;

    public bool HasVidPid(ushort vid, ushort pid) =>
        (UsbVid == vid && UsbPid == pid) || (WlVid == vid && WlPid == pid);
}

public static class Profiles
{
    public static readonly DeviceProfile Gs3108TPro = new()
    {
        Key = "GS3108T-PRO",
        Name = "GANSS GS3108T-PRO",
        UsbVid = 0x05AC, UsbPid = 0x024F,   // 固件借用 Apple 的 VID/PID
        WlVid = 0x05AC, WlPid = 0x024F,     // 2.4G 走同一对 VID/PID，接口不同
        ScreenW = 240, ScreenH = 135, MaxFrames = 108, Head = 0x100,
    };

    private static readonly DeviceProfile[] Builtin = { Gs3108TPro };

    // 与屏幕无关、但可能在 list 里出现的已知设备（仅用于命名）。
    private static readonly (ushort Vid, ushort Pid, string Name)[] Extras =
    {
        (0x32C2, 0x0066, "2.4G 接收器"),
        (0x0C45, 0x8009, "Sonix ISP (8009)"),
        (0x0C45, 0x8801, "Sonix ISP (8801)"),
    };

    public static IReadOnlyList<DeviceProfile> All => Builtin;

    public static DeviceProfile Default => Builtin[0];

    /// <summary>按 key（不区分大小写）查型号，找不到返回 null。</summary>
    public static DeviceProfile? Find(string? key)
    {
        if (string.IsNullOrEmpty(key))
            return null;
        return Builtin.FirstOrDefault(p =>
            string.Equals(p.Key, key, StringComparison.OrdinalIgnoreCase));
    }

    /// <summary>把 --profile 的字符串解析成型号；为 null/空用默认型号；无效则抛异常。</summary>
    public static DeviceProfile Resolve(string? key)
    {
        if (string.IsNullOrEmpty(key))
            return Default;
        return Find(key) ?? throw new ArgumentException(
            $"未知型号 '{key}'，可选：{string.Join("、", Builtin.Select(p => p.Key))}");
    }

    public static DeviceProfile? ForVidPid(ushort vid, ushort pid) =>
        Builtin.FirstOrDefault(p => p.HasVidPid(vid, pid));

    /// <summary>是否属于已知设备（内置型号 + 附加设备）。</summary>
    public static bool IsKnownVidPid(ushort vid, ushort pid)
    {
        if (ForVidPid(vid, pid) != null)
            return true;
        return Extras.Any(e => e.Vid == vid && e.Pid == pid);
    }

    /// <summary>VID/PID 对应的展示名，找不到返回 null。</summary>
    public static string? NameForVidPid(ushort vid, ushort pid)
    {
        var p = ForVidPid(vid, pid);
        if (p != null)
            return p.Name;
        foreach (var e in Extras)
            if (e.Vid == vid && e.Pid == pid)
                return e.Name;
        return null;
    }
}
