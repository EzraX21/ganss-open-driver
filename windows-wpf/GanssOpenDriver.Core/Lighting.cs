// Lighting.cs —— 键盘 RGB 灯光协议（纯协议层，不依赖 Windows API）。
//
// 官方 DeviceDriver.exe 旧版灯光协议：
//   USB 有线：usage_page=0xFF13 的 64 字节 Feature 通道
//   2.4G：usage_page=0xFF60 的 32 字节 Output 通道
//   逐键 RGB：仅 USB 有线，144 条 4 字节记录
// 这套协议只有写入命令，不能读取键盘当前灯效。

using System.IO;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace GanssOpenDriver.Core;

public readonly record struct Rgb(byte R, byte G, byte B);

public sealed class LightModeInfo
{
    public int Value { get; init; }
    public string Key { get; init; } = "";
    public string Name { get; init; } = "";
}

public sealed class LightEffect
{
    public int Mode { get; set; } = 1;
    public byte Red { get; set; } = 255;
    public byte Green { get; set; }
    public byte Blue { get; set; }
    public int Colorful { get; set; }
    public int Brightness { get; set; } = 5;
    public int Speed { get; set; } = 3;
    public int Direction { get; set; }

    public Rgb Color
    {
        get => new(Red, Green, Blue);
        set
        {
            Red = value.R;
            Green = value.G;
            Blue = value.B;
        }
    }

    public LightEffect Clone() => new()
    {
        Mode = Mode,
        Red = Red,
        Green = Green,
        Blue = Blue,
        Colorful = Colorful,
        Brightness = Brightness,
        Speed = Speed,
        Direction = Direction,
    };

    public void Validate(DeviceProfile? profile = null)
    {
        if (Mode < Lighting.ModeMin || Mode > Lighting.ModeMax)
            throw new ArgumentException($"灯效模式必须在 {Lighting.ModeMin}..{Lighting.ModeMax} 之间：{Mode}");
        if (Colorful is not (0 or 1))
            throw new ArgumentException($"多彩开关只能是 0 或 1：{Colorful}");
        if (Direction < 0 || Direction > 3)
            throw new ArgumentException($"方向必须在 0..3 之间：{Direction}");
        int minB = profile?.MinBrightness ?? 0;
        int maxB = profile?.MaxBrightness ?? 255;
        if (Brightness < minB || Brightness > maxB)
            throw new ArgumentException($"亮度必须在 {minB}..{maxB} 之间：{Brightness}");
        int minS = profile?.MinSpeed ?? 0;
        int maxS = profile?.MaxSpeed ?? 255;
        if (Speed < minS || Speed > maxS)
            throw new ArgumentException($"速度必须在 {minS}..{maxS} 之间：{Speed}");
    }

    /// <summary>生成 USB 有线模式的 64 字节 Feature 数据包。</summary>
    public byte[] ToUsbPayload()
    {
        Validate();
        var p = new byte[64];
        p[0] = (byte)(Mode & 0xFF);
        p[1] = Red;
        p[2] = Green;
        p[3] = Blue;
        p[8] = (byte)(Colorful & 0xFF);
        p[9] = (byte)(Brightness & 0xFF);
        p[10] = (byte)(Speed & 0xFF);
        p[11] = (byte)(Direction & 0xFF);
        p[14] = 0xAA;
        p[15] = 0x55;
        return p;
    }

    /// <summary>生成 2.4G 模式的 32 字节 Output 载荷（不含 report ID）。</summary>
    public byte[] ToWirelessPayload()
    {
        Validate();
        var p = new byte[32];
        p[0] = 0x05;
        p[1] = 0x10;
        p[2] = 0x00;
        p[3] = (byte)(Mode & 0xFF);
        p[4] = Red;
        p[5] = Green;
        p[6] = Blue;
        p[11] = (byte)(Colorful & 0xFF);
        p[12] = (byte)(Brightness & 0xFF);
        p[13] = (byte)(Speed & 0xFF);
        p[14] = (byte)(Direction & 0xFF);
        p[17] = 0xAA;
        p[18] = 0x55;
        int sum = 0;
        for (int i = 0; i < 31; i++)
            sum += p[i];
        p[31] = (byte)(sum & 0xFF);
        return p;
    }
}

public static class Lighting
{
    public const int UsbFeatureLen = 64;
    public const int WirelessFrameLen = 32;
    public const int ModeMin = 1;
    public const int ModeMax = 20;
    public const int ModeOff = 20;
    public const int PerKeyRecordCount = 144;
    public const int PerKeyPayloadLen = 576;
    public const int PerKeyChunkLen = 64;
    public const int PerKeyChunkCount = 9;

    public static readonly IReadOnlyList<LightModeInfo> Modes = new LightModeInfo[]
    {
        new() { Value = 1,  Key = "static",     Name = "静态恒亮" },
        new() { Value = 2,  Key = "single_on",  Name = "单点亮" },
        new() { Value = 3,  Key = "single_off", Name = "单熄灭" },
        new() { Value = 4,  Key = "stars",      Name = "繁星点点" },
        new() { Value = 5,  Key = "flying",     Name = "漫天飞舞" },
        new() { Value = 6,  Key = "bloom",      Name = "百花争艳" },
        new() { Value = 7,  Key = "breathing",  Name = "动态呼吸" },
        new() { Value = 8,  Key = "spectrum",   Name = "光谱循环" },
        new() { Value = 9,  Key = "spring",     Name = "彩泉涌动" },
        new() { Value = 10, Key = "cross",      Name = "多彩纵横" },
        new() { Value = 11, Key = "wave",       Name = "随波逐流" },
        new() { Value = 12, Key = "winding",    Name = "峰回路转" },
        new() { Value = 13, Key = "trigger",    Name = "一触即发" },
        new() { Value = 14, Key = "two_birds",  Name = "一石二鸟" },
        new() { Value = 15, Key = "ripple",     Name = "涟漪扩散" },
        new() { Value = 16, Key = "streaming",  Name = "川流不息" },
        new() { Value = 17, Key = "mountains",  Name = "重峦叠嶂" },
        new() { Value = 18, Key = "drizzle",    Name = "斜风细雨" },
        new() { Value = 19, Key = "shuttle",    Name = "来回穿梭" },
        new() { Value = 20, Key = "off",        Name = "关闭背光" },
    };

    private static readonly Dictionary<int, LightModeInfo> ModeByValue =
        Modes.ToDictionary(m => m.Value);

    public static string ModeName(int mode) =>
        ModeByValue.TryGetValue(mode, out var m) ? m.Name : $"模式 {mode}";

    public static int ResolveMode(string? text)
    {
        if (string.IsNullOrWhiteSpace(text))
            throw new ArgumentException("灯效模式不能为空");
        string s = text.Trim();
        int number;
        bool parsed = s.StartsWith("0x", StringComparison.OrdinalIgnoreCase)
            ? int.TryParse(s[2..], System.Globalization.NumberStyles.HexNumber, null,
                out number)
            : int.TryParse(s, out number);
        if (parsed)
        {
            if (number is >= ModeMin and <= ModeMax)
                return number;
            throw new ArgumentException($"未知灯效模式：{s}（可用值 {ModeMin}..{ModeMax}）");
        }
        var mode = Modes.FirstOrDefault(m =>
            string.Equals(m.Key, s, StringComparison.OrdinalIgnoreCase) ||
            string.Equals(m.Name, s, StringComparison.Ordinal));
        if (mode != null)
            return mode.Value;
        return s switch
        {
            "恒亮" or "常亮" => 1,
            "呼吸" => 7,
            "光谱" => 8,
            "随波" => 11,
            "关闭" or "关灯" => 20,
            _ => throw new ArgumentException($"未知灯效模式：{s}（可用 lighting modes 查看）"),
        };
    }

    public static string FormatColor(byte r, byte g, byte b) => $"#{r:X2}{g:X2}{b:X2}";

    private static readonly Dictionary<string, Rgb> NamedColors =
        new(StringComparer.OrdinalIgnoreCase)
        {
            ["red"] = new(255, 0, 0),
            ["green"] = new(0, 255, 0),
            ["blue"] = new(0, 0, 255),
            ["white"] = new(255, 255, 255),
            ["black"] = new(0, 0, 0),
            ["yellow"] = new(255, 255, 0),
            ["cyan"] = new(0, 255, 255),
            ["magenta"] = new(255, 0, 255),
            ["purple"] = new(255, 0, 255),
            ["orange"] = new(255, 128, 0),
            ["pink"] = new(255, 192, 203),
            ["warm"] = new(255, 180, 107),
            ["红"] = new(255, 0, 0),
            ["绿"] = new(0, 255, 0),
            ["蓝"] = new(0, 0, 255),
            ["白"] = new(255, 255, 255),
            ["黑"] = new(0, 0, 0),
            ["黄"] = new(255, 255, 0),
            ["青"] = new(0, 255, 255),
            ["紫"] = new(255, 0, 255),
            ["橙"] = new(255, 128, 0),
        };

    public static Rgb ParseColor(string? text)
    {
        if (string.IsNullOrWhiteSpace(text))
            throw new ArgumentException("颜色不能为空");
        string s = text.Trim();
        if (NamedColors.TryGetValue(s, out var named))
            return named;
        if (s.Contains(','))
        {
            var parts = s.Split(',');
            if (parts.Length != 3 ||
                !int.TryParse(parts[0].Trim(), out int r) ||
                !int.TryParse(parts[1].Trim(), out int g) ||
                !int.TryParse(parts[2].Trim(), out int b) ||
                r < 0 || r > 255 || g < 0 || g > 255 || b < 0 || b > 255)
                throw new ArgumentException($"颜色应为 r,g,b 三个 0..255 分量：{s}");
            return new Rgb((byte)r, (byte)g, (byte)b);
        }
        string hex = s.StartsWith('#') ? s[1..] : s;
        if (hex.Length == 3)
            hex = string.Concat(hex[0], hex[0], hex[1], hex[1], hex[2], hex[2]);
        if (hex.Length != 6 || !int.TryParse(hex,
                System.Globalization.NumberStyles.HexNumber, null, out int value))
            throw new ArgumentException($"无法识别颜色：{s}（示例：#ff0000、f00、255,0,0、red）");
        return new Rgb((byte)((value >> 16) & 0xFF),
                       (byte)((value >> 8) & 0xFF),
                       (byte)(value & 0xFF));
    }

    public static int ParseColorful(string? text)
    {
        if (string.IsNullOrWhiteSpace(text))
            throw new ArgumentException("多彩开关不能为空");
        string s = text.Trim();
        if (s is "1" || s.Equals("on", StringComparison.OrdinalIgnoreCase) ||
            s.Equals("true", StringComparison.OrdinalIgnoreCase) ||
            s.Equals("yes", StringComparison.OrdinalIgnoreCase) ||
            s.Equals("colorful", StringComparison.OrdinalIgnoreCase) ||
            s.Equals("multi", StringComparison.OrdinalIgnoreCase) ||
            s == "多彩" || s == "彩色")
            return 1;
        if (s is "0" || s.Equals("off", StringComparison.OrdinalIgnoreCase) ||
            s.Equals("false", StringComparison.OrdinalIgnoreCase) ||
            s.Equals("no", StringComparison.OrdinalIgnoreCase) ||
            s.Equals("single", StringComparison.OrdinalIgnoreCase) ||
            s == "单色")
            return 0;
        throw new ArgumentException($"多彩开关应为 0/1、on/off 或 单色/多彩：{s}");
    }

    public static byte[] BuildPerKeyPayload(IReadOnlyDictionary<int, Rgb>? colors)
    {
        var table = NormalizeKeyColors(colors);
        return BuildPerKeyPayload(table);
    }

    public static byte[] BuildPerKeyPayload(IReadOnlyList<Rgb>? colors)
    {
        var table = NormalizeKeyColors(colors);
        var payload = new byte[PerKeyPayloadLen];
        for (int i = 0; i < PerKeyRecordCount; i++)
        {
            int off = i * 4;
            payload[off] = (byte)(i & 0xFF);
            payload[off + 1] = table[i].R;
            payload[off + 2] = table[i].G;
            payload[off + 3] = table[i].B;
        }
        payload[574] = 0xAA;
        payload[575] = 0x55;
        return payload;
    }

    public static List<Rgb> NormalizeKeyColors(IReadOnlyDictionary<int, Rgb>? colors)
    {
        var table = Enumerable.Repeat(new Rgb(0, 0, 0), PerKeyRecordCount).ToList();
        if (colors != null)
        {
            foreach (var (index, color) in colors)
            {
                if (index < 0 || index >= PerKeyRecordCount)
                    throw new ArgumentException(
                        $"逐键记录编号必须在 0..{PerKeyRecordCount - 1} 之间：{index}");
                table[index] = color;
            }
        }
        return table;
    }

    public static List<Rgb> NormalizeKeyColors(IReadOnlyList<Rgb>? colors)
    {
        var table = Enumerable.Repeat(new Rgb(0, 0, 0), PerKeyRecordCount).ToList();
        if (colors == null)
            return table;
        if (colors.Count > PerKeyRecordCount)
            throw new ArgumentException(
                $"逐键颜色表最多 {PerKeyRecordCount} 项，收到 {colors.Count} 项");
        for (int i = 0; i < colors.Count; i++)
            table[i] = colors[i];
        return table;
    }

    public static List<Rgb> ApplyKeyUpdates(IReadOnlyList<Rgb>? colors,
        IReadOnlyDictionary<int, Rgb> updates)
    {
        var table = NormalizeKeyColors(colors);
        foreach (var (index, color) in updates)
        {
            if (index < 0 || index >= PerKeyRecordCount)
                throw new ArgumentException(
                    $"逐键记录编号必须在 0..{PerKeyRecordCount - 1} 之间：{index}");
            table[index] = color;
        }
        return table;
    }

    // ------------------------------------------------------------ 按键表

    private static readonly (string Name, int Index)[] KeyTable =
    {
        ("Esc", 1), ("F1", 2), ("F2", 3), ("F3", 4), ("F4", 5),
        ("F5", 6), ("F6", 7), ("F7", 8), ("F8", 9), ("F9", 10),
        ("F10", 11), ("F11", 12), ("F12", 13), ("VOLINC", 14),
        ("VOLDEC", 15), ("MUTE", 16), ("~`", 19), ("!1", 20),
        ("@2", 21), ("#3", 22), ("$4", 23), ("%5", 24), ("^6", 25),
        ("&7", 26), ("*8", 27), ("(9", 28), (")0", 29), ("_-", 30),
        ("+=", 31), ("Num", 32), ("//", 33), ("*", 34), ("VOLDEC", 36),
        ("Tab", 37), ("Q", 38), ("W", 39), ("E", 40), ("R", 41),
        ("T", 42), ("Y", 43), ("U", 44), ("I", 45), ("O", 46),
        ("P", 47), ("{[", 48), ("}}", 49), ("7", 50), ("8", 51),
        ("9", 52), ("CapsLock", 55), ("A", 56), ("S", 57), ("D", 58),
        ("F", 59), ("G", 60), ("H", 61), ("J", 62), ("K", 63),
        ("L", 64), (":;", 65), ("\"'", 66), ("|\\", 67), ("4", 68),
        ("5", 69), ("6", 70), ("G1", 71), ("Shift_L", 73), ("Z", 74),
        ("X", 75), ("C", 76), ("V", 77), ("B", 78), ("N", 79),
        ("M", 80), (",<", 81), (".>", 82), ("/?", 83), ("Shift_R", 84),
        ("Enter", 85), ("1", 86), ("2", 87), ("3", 88), ("MUTE", 89),
        ("Ctrl_L", 91), ("Win_L", 92), ("Alt_L", 93), ("Space", 94),
        ("Alt_R", 95), ("Fn", 96), ("APP", 97), ("Ctrl_R", 98),
        ("←", 99), ("↓", 100), ("↑", 101), ("→", 102),
        ("Backspace", 103), ("0", 104), (".", 105), ("Enter", 106),
        ("CALC", 109), ("PRINT", 112), ("SCROOL", 113), ("pause", 115),
        ("Insert", 116), ("Home", 117), ("PgUp", 118), ("Del", 119),
        ("End", 120), ("PgDn", 121), ("-", 122), ("+", 123),
        ("VOLINC", 124),
    };

    public static IReadOnlyList<(string Name, int Index)> Keys => KeyTable;

    private static readonly Dictionary<string, int> KeyAliases =
        new(StringComparer.OrdinalIgnoreCase)
        {
            ["esc"] = 1, ["escape"] = 1, ["space"] = 94, ["spacebar"] = 94,
            ["backspace"] = 103, ["bksp"] = 103, ["enter"] = 85,
            ["return"] = 85, ["numpadenter"] = 106, ["numpad_enter"] = 106,
            ["left"] = 99, ["down"] = 100, ["up"] = 101, ["right"] = 102,
            ["ctrl"] = 91, ["control"] = 91, ["lctrl"] = 91, ["ctrl_l"] = 91,
            ["rctrl"] = 98, ["ctrl_r"] = 98, ["shift"] = 73, ["lshift"] = 73,
            ["shift_l"] = 73, ["rshift"] = 84, ["shift_r"] = 84,
            ["alt"] = 93, ["lalt"] = 93, ["alt_l"] = 93, ["ralt"] = 95,
            ["alt_r"] = 95, ["win"] = 92, ["win_l"] = 92, ["super"] = 92,
            ["meta"] = 92, ["cmd"] = 92, ["gui"] = 92, ["fn"] = 96,
            ["app"] = 97, ["menu"] = 97, ["caps"] = 55, ["capslock"] = 55,
            ["tab"] = 37, ["volinc"] = 14, ["volume_up"] = 14, ["vol_up"] = 14,
            ["vol+"] = 14, ["voldec"] = 15, ["volume_down"] = 15,
            ["vol_down"] = 15, ["vol-"] = 15, ["mute"] = 16,
            ["ins"] = 116, ["insert"] = 116, ["del"] = 119, ["delete"] = 119,
            ["pgup"] = 118, ["pageup"] = 118, ["pgdn"] = 121,
            ["pagedown"] = 121, ["home"] = 117, ["end"] = 120,
            ["print"] = 112, ["printscreen"] = 112, ["prtsc"] = 112,
            ["scroll"] = 113, ["scrool"] = 113, ["scroll_lock"] = 113,
            ["pause"] = 115, ["calc"] = 109, ["calculator"] = 109,
            ["num"] = 32, ["numlock"] = 32, ["~"] = 19, ["`"] = 19,
            ["~`"] = 19, ["plus"] = 123, ["+"] = 123, ["minus"] = 122,
            ["-"] = 122, ["g1"] = 71,
        };

    public static int ResolveKey(string? text)
    {
        if (string.IsNullOrWhiteSpace(text))
            throw new ArgumentException("按键名不能为空");
        string s = text.Trim();
        if (s.StartsWith('#') ||
            s.StartsWith("led", StringComparison.OrdinalIgnoreCase))
        {
            string num = s.StartsWith('#') ? s[1..] : s[3..];
            if (!int.TryParse(num, out int value) || value < 0 || value >= PerKeyRecordCount)
                throw new ArgumentException(
                    $"逐键记录编号必须在 0..{PerKeyRecordCount - 1} 之间：{s}");
            return value;
        }
        if (KeyAliases.TryGetValue(s, out int alias))
            return alias;
        foreach (var (name, index) in KeyTable)
        {
            if (string.Equals(name, s, StringComparison.OrdinalIgnoreCase))
                return index;
        }
        if (int.TryParse(s, out int plain) && plain >= 0 && plain < PerKeyRecordCount)
            return plain;
        throw new ArgumentException($"未知按键：{s}（可用按键名或 #0..#143）");
    }

    public static string KeyName(int index)
    {
        foreach (var (name, i) in KeyTable)
        {
            if (i == index)
                return name;
        }
        return $"LED {index}";
    }

    // ------------------------------------------------------------ 本机颜色表

    internal sealed class KeyColorStore
    {
        public KeyColorStore() { }

        [JsonPropertyName("format")]
        public int Format { get; set; } = 1;

        [JsonPropertyName("colors")]
        public Dictionary<string, string> Colors { get; set; } = new();
    }

    public static string DefaultKeyColorsPath()
    {
        string? xdg = Environment.GetEnvironmentVariable("XDG_CONFIG_HOME");
        if (!string.IsNullOrEmpty(xdg))
            return Path.Combine(xdg, "ganss-open-driver", "per-key-colors.json");
        string appData = Environment.GetFolderPath(
            Environment.SpecialFolder.ApplicationData);
        return Path.Combine(appData, "ganss-open-driver", "per-key-colors.json");
    }

    public static List<Rgb> LoadKeyColors(string? path = null)
    {
        path ??= DefaultKeyColorsPath();
        var colors = NormalizeKeyColors((IReadOnlyList<Rgb>?)null);
        if (!File.Exists(path))
            return colors;
        KeyColorStore? store;
        try
        {
            store = JsonSerializer.Deserialize<KeyColorStore>(File.ReadAllText(path));
        }
        catch (Exception ex) when (ex is IOException or JsonException)
        {
            throw new ArgumentException($"无法读取逐键颜色文件 {path}：{ex.Message}");
        }
        if (store?.Colors == null)
            throw new ArgumentException($"逐键颜色文件格式错误：{path}");
        foreach (var (key, value) in store.Colors)
        {
            if (!int.TryParse(key, out int index) ||
                index < 0 || index >= PerKeyRecordCount)
                throw new ArgumentException($"逐键颜色文件里的按键编号无效：{key}");
            colors[index] = ParseColor(value);
        }
        return colors;
    }

    public static string SaveKeyColors(IReadOnlyList<Rgb> colors, string? path = null)
    {
        var table = NormalizeKeyColors(colors);
        path ??= DefaultKeyColorsPath();
        string? dir = Path.GetDirectoryName(path);
        if (!string.IsNullOrEmpty(dir))
            Directory.CreateDirectory(dir);
        var store = new KeyColorStore();
        for (int i = 0; i < PerKeyRecordCount; i++)
        {
            var c = table[i];
            if (c is { R: 0, G: 0, B: 0 })
                continue;
            store.Colors[i.ToString()] = FormatColor(c.R, c.G, c.B);
        }
        var options = new JsonSerializerOptions
        {
            WriteIndented = true,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
        };
        string temp = path + ".tmp";
        File.WriteAllText(temp, JsonSerializer.Serialize(store, options) + "\n",
            new UTF8Encoding(false));
        File.Move(temp, path, overwrite: true);
        return path;
    }
}
