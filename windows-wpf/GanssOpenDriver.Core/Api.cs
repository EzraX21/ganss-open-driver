// Api.cs —— 面向使用者的高层接口。
//
// 其它代码只需要引用 GanssOpenDriver.Core，然后调用：
//
//     Api.ListDevices()
//     Api.FindTarget("auto", out var ctrl, out var bulk)
//     Api.UploadImage("picture.gif", mode: "auto", slot: 1, ...)
//     Api.SendCommand(channel, 0x18)
//
// 这一层不包含任何界面代码。界面（WPF）与命令行都建立在它之上。

namespace GanssOpenDriver.Core;

public sealed class DeviceNotFoundException : Exception
{
    public DeviceNotFoundException(string message) : base(message) { }
}

public sealed class UploadException : Exception
{
    public UploadException(string message) : base(message) { }
}

public sealed class LightingException : Exception
{
    public LightingException(string message) : base(message) { }
}

public sealed class LightingTarget
{
    public string Mode = "";       // "usb" / "2.4g"
    public DeviceInfo Dev = new();
    public DeviceProfile Profile = Profiles.Default;
}

public sealed class UploadResult
{
    public string Mode = "";        // "usb" / "2.4g"
    public string Profile = "";     // 实际使用的型号 key
    public int Frames;
    public List<int> Delays = new();
    public int DataLen;
    public int Slot;
    public double Seconds;
    public int Units;               // 块数或包数
    public string UnitName = "";
    public string CtrlPath = "";
    public string BulkPath = "";
}

public static class Api
{
    /// <summary>枚举设备；onlyKnown 为真时只返回已知 VID/PID。</summary>
    public static List<DeviceInfo> ListDevices(bool onlyKnown = true)
    {
        var all = Hid.EnumerateDevices();
        return onlyKnown
            ? all.Where(d => Profiles.IsKnownVidPid(d.Vid, d.Pid)).ToList()
            : all;
    }

    // ------------------------------------------------------------ 通道选择

    /// <summary>
    /// 找到上传通道。mode = "auto" / "usb" / "2.4g"。
    /// profile 指定时只在它的 VID/PID 里找；为 null 时优先在所有已知型号里找，
    /// 都没有再退回到按 HID 接口特征匹配任意厂商接口（便于适配尚未登记的新型号）。
    /// 成功时 ctrl 必有值；2.4G 时 bulk.Path 为空字符串。
    /// </summary>
    public static void FindTarget(string mode, out DeviceInfo ctrl, out DeviceInfo bulk,
        DeviceProfile? profile = null)
    {
        if (mode is not ("auto" or "usb" or "2.4g"))
            throw new ArgumentException("mode 必须是 auto / usb / 2.4g", nameof(mode));

        var all = ListDevices(false);

        // 没有指定型号时，先看场上有没有任何已知型号；有就只认已知，避免误配到
        // 无关的厂商接口；没有才放宽到“任意厂商接口特征匹配”。
        bool restrictKnown = profile == null &&
                             all.Any(d => Profiles.IsKnownVidPid(d.Vid, d.Pid));

        DeviceInfo? usbCtrl = null, usbBulk = null, stream = null;
        foreach (var d in all)
        {
            if (profile != null)
            {
                if (!profile.HasVidPid(d.Vid, d.Pid))
                    continue;
            }
            else if (restrictKnown)
            {
                if (!Profiles.IsKnownVidPid(d.Vid, d.Pid))
                    continue;
            }
            if (d.UsagePage < 0xFF00)
                continue;
            if (d.ReportFeat >= Protocol.CtrlFeatureLen && usbCtrl == null)
                usbCtrl = d;
            if (d.ReportOut >= Protocol.BulkOutputLen && usbBulk == null)
                usbBulk = d;
            if (d.ReportIn == Protocol.StreamLen &&
                d.ReportOut == Protocol.StreamLen && stream == null)
                stream = d;
        }

        bool useUsb = mode is "auto" or "usb" && usbCtrl != null && usbBulk != null;
        bool useStream = mode is "auto" or "2.4g" && stream != null;

        if (useUsb)
        {
            ctrl = usbCtrl!;
            bulk = usbBulk!;
            return;
        }
        if (useStream)
        {
            ctrl = stream!;
            bulk = new DeviceInfo { Path = "" };
            return;
        }

        string msg = mode switch
        {
            "usb" => "没有找到有线模式的上传通道。请把键盘切到有线/USB 模式直连，"
                   + "确认出现 Feature=64 字节控制接口 + Output=4096 字节批量接口。",
            "2.4g" => "没有找到 2.4G 上传通道。请确认 2.4G 接收器已连接，"
                    + "且键盘处于 2.4G 模式。",
            _ => "没有找到可用的屏幕上传通道。有线需要 Feature=64 + Output=4096，"
               + "2.4G 需要 32/32 字节厂商接口。可用 `list --all` 查看当前接口。",
        };
        throw new DeviceNotFoundException(msg);
    }

    // ---------------------------------------------------------------- 命令

    /// <summary>发送一条 0x04 命令并读回 64 字节响应。返回 true 表示 status==0x01。</summary>
    public static bool SendCommand(IFeatureChannel ch, byte opcode,
        ReadOnlySpan<byte> parms, out byte[] response, int retries = 3,
        int timeoutMs = 1000)
    {
        var payload = Protocol.MakePayload(opcode, parms);
        response = new byte[64];

        retries = Math.Max(1, retries);
        for (int attempt = 0; attempt < retries; attempt++)
        {
            try
            {
                ch.SendPayload(payload);
                Thread.Sleep(20);
                var r = ch.GetPayload(timeoutMs);
                response = r;
                if (Protocol.ResponseOk(r))
                    return true;
            }
            catch (HidException)
            {
                // 重试
            }
            Thread.Sleep(50);
        }
        return false;
    }

    // ---------------------------------------------------------------- 上传

    private static void UploadUsb(DeviceInfo ctrl, DeviceInfo bulk, byte[] data,
        int slot, Action<string, int, int>? progress)
    {
        int blocks = Protocol.UsbBlockCount(data.Length);
        progress?.Invoke("准备", 0, blocks);

        using (var ch = Hid.OpenFeature(ctrl.Path))
        {
            if (!SendCommand(ch, 0x18, ReadOnlySpan<byte>.Empty, out _, 3, 1000))
                throw new UploadException($"设备拒绝准备命令 04 18（{ctrl.Path}）");
            var parms = Protocol.UsbUploadParams(slot, blocks);
            if (!SendCommand(ch, 0x72, parms, out _, 3, 1000))
                throw new UploadException($"设备拒绝上传参数 04 72（{ctrl.Path}）");
        }
        Thread.Sleep(20);

        int paddedLen = blocks * Protocol.UsbChunk;
        var padded = new byte[paddedLen];
        Array.Fill(padded, (byte)0xFF);
        Array.Copy(data, padded, data.Length);

        using (var raw = Hid.OpenRaw(bulk.Path))
        {
            var sink = new byte[Protocol.UsbChunk];
            for (int i = 0; i < blocks; i++)
            {
                var chunk = new byte[Protocol.UsbChunk];
                Array.Copy(padded, i * Protocol.UsbChunk, chunk, 0, Protocol.UsbChunk);
                raw.Write(chunk);
                raw.Read(sink, 300);
                progress?.Invoke("上传", i + 1, blocks);
            }
        }

        using (var ch = Hid.OpenFeature(ctrl.Path))
        {
            if (!SendCommand(ch, 0x02, ReadOnlySpan<byte>.Empty, out _, 3, 1000))
                throw new UploadException($"设备拒绝结束命令 04 02（{ctrl.Path}）");
        }
    }

    private static void StreamSend(IRawChannel raw, byte[] pkt, string label, bool verify)
    {
        try
        {
            raw.Write(pkt);
        }
        catch (HidException)
        {
            Thread.Sleep(10);
            raw.Write(pkt);
        }
        if (!verify)
            return;

        var resp = new byte[64];
        for (int i = 0; i < 20; i++)
        {
            int n = raw.Read(resp, 5);
            if (n >= 3 && resp[0] == pkt[0] && resp[1] == pkt[1] && resp[2] == pkt[2])
                return;
            Thread.Sleep(10);
        }
        throw new UploadException($"包 {label} 未收到设备回显，上传中止");
    }

    private static void UploadStream(DeviceInfo dev, byte[] data, int slot, bool verify,
        Action<string, int, int>? progress)
    {
        int count = Protocol.StreamPacketCount(data.Length);
        using var raw = Hid.OpenRaw(dev.Path, Protocol.StreamLen + 1);

        StreamSend(raw, Protocol.StreamHeader(slot, count), "头部", verify);

        for (int i = 0; i < count; i++)
        {
            int off = i * Protocol.StreamPacket;
            int chunk = Math.Min(Protocol.StreamPacket, data.Length - off);
            var pkt = Protocol.StreamDataPacket(i,
                data.AsSpan(off, chunk));
            StreamSend(raw, pkt, $"数据 {i + 1}/{count}", verify);
            Thread.Sleep(2);
            progress?.Invoke("上传", i + 1, count);
        }
    }

    /// <summary>
    /// 把已解码的帧打包并上传。delayOverrideMs &gt; 0 时覆盖每帧延迟。
    /// profile 为 null 时按设备 VID/PID 自动识别型号。
    /// </summary>
    public static UploadResult UploadFrames(IReadOnlyList<GanssFrame> frames,
        int delayOverrideMs, string mode, int slot, bool verify,
        DeviceProfile? profile = null,
        Action<string, int, int>? progress = null)
    {
        if (slot < 1 || slot > 255)
            throw new ArgumentException("槽位必须在 1..255 之间", nameof(slot));
        if (frames.Count < 1)
            throw new ArgumentException("没有可上传的帧", nameof(frames));

        FindTarget(mode, out var ctrl, out var bulk, profile);

        // 型号：显式指定优先；否则按设备 VID/PID 识别，识别不出用默认型号。
        var prof = profile
            ?? Profiles.ForVidPid(ctrl.Vid, ctrl.Pid)
            ?? Profiles.Default;

        var rgbs = new List<byte[]>(frames.Count);
        var delays = new List<int>(frames.Count);
        foreach (var f in frames)
        {
            rgbs.Add(f.Rgb);
            delays.Add(delayOverrideMs > 0 ? delayOverrideMs : Math.Max(1, f.DelayMs));
        }

        var data = Protocol.BuildBuffer(rgbs, delays, prof);

        var result = new UploadResult
        {
            Frames = frames.Count,
            Delays = delays,
            DataLen = data.Length,
            Slot = slot,
            CtrlPath = ctrl.Path,
            BulkPath = bulk.Path,
            Profile = prof.Key,
        };

        var sw = System.Diagnostics.Stopwatch.StartNew();
        if (!string.IsNullOrEmpty(bulk.Path))
        {
            result.Mode = "usb";
            result.Units = Protocol.UsbBlockCount(data.Length);
            result.UnitName = "块";
            UploadUsb(ctrl, bulk, data, slot, progress);
        }
        else
        {
            result.Mode = "2.4g";
            result.Units = Protocol.StreamPacketCount(data.Length);
            result.UnitName = "包";
            UploadStream(ctrl, data, slot, verify, progress);
        }
        sw.Stop();
        result.Seconds = sw.Elapsed.TotalSeconds;
        return result;
    }

    /// <summary>便捷函数：解码 + 上传。</summary>
    public static UploadResult UploadImage(string path, string mode = "auto", int slot = 1,
        int delayOverrideMs = 0, int maxFrames = 0, bool stretch = false,
        bool verify = true, DeviceProfile? profile = null,
        Action<string, int, int>? progress = null)
    {
        var frames = ImageLoader.Load(path, stretch, maxFrames, profile);
        return UploadFrames(frames, delayOverrideMs, mode, slot, verify, profile, progress);
    }

    // ------------------------------------------------------------ 键盘灯光

    /// <summary>判断接口是否为 USB 有线的 64 字节 Feature 灯光接口。</summary>
    public static bool IsUsbLightingInterface(DeviceInfo d) =>
        d.ReportFeat >= Lighting.UsbFeatureLen &&
        (d.UsagePage == 0xFF13 ||
         d.Product.Contains("sonix", StringComparison.OrdinalIgnoreCase));

    /// <summary>判断接口是否为 2.4G 的 32 字节 Output 灯光接口。</summary>
    public static bool IsWirelessLightingInterface(DeviceInfo d) =>
        d.ReportOut == Lighting.WirelessFrameLen &&
        (d.UsagePage == 0xFF60 ||
         d.Product.Contains("2.4g", StringComparison.OrdinalIgnoreCase));

    /// <summary>找到键盘灯光接口；auto 时优先 USB，找不到再用 2.4G。</summary>
    public static LightingTarget FindLightingTarget(string mode = "auto",
        DeviceProfile? profile = null)
    {
        if (mode is not ("auto" or "usb" or "2.4g"))
            throw new ArgumentException("mode 必须是 auto / usb / 2.4g", nameof(mode));

        var all = ListDevices(false);

        LightingTarget? Pick(IEnumerable<DeviceInfo> devices)
        {
            DeviceInfo? usb = null, wireless = null;
            foreach (var d in devices)
            {
                if (d.UsagePage < 0xFF00)
                    continue;
                if (usb == null && IsUsbLightingInterface(d))
                    usb = d;
                if (wireless == null && IsWirelessLightingInterface(d))
                    wireless = d;
            }
            if (mode is "auto" or "usb" && usb != null)
                return new LightingTarget
                {
                    Mode = "usb",
                    Dev = usb,
                    Profile = profile ?? Profiles.ForVidPid(usb.Vid, usb.Pid) ?? Profiles.Default,
                };
            if (mode is "auto" or "2.4g" && wireless != null)
                return new LightingTarget
                {
                    Mode = "2.4g",
                    Dev = wireless,
                    Profile = profile ?? Profiles.ForVidPid(wireless.Vid, wireless.Pid) ?? Profiles.Default,
                };
            return null;
        }

        IEnumerable<DeviceInfo> candidates;
        if (profile != null)
            candidates = all.Where(d => profile.HasVidPid(d.Vid, d.Pid));
        else
            candidates = all.Where(d => Profiles.IsKnownVidPid(d.Vid, d.Pid));

        var matched = Pick(candidates);
        if (matched == null && profile == null)
            matched = Pick(all.Where(d => d.UsagePage >= 0xFF00));
        if (matched != null)
            return matched;

        string msg = mode switch
        {
            "usb" => "没有找到 USB 有线灯光接口。请插上 USB 线并把键盘切到有线模式，"
                   + "确认出现 Feature=64 字节、usage_page=0xFF13（或产品名含 SONiX）的接口。",
            "2.4g" => "没有找到 2.4G 灯光接口。请确认 2.4G 接收器已连接、键盘处于 2.4G 模式（FN+4），"
                    + "并出现 Output=32 字节、usage_page=0xFF60 的接口。",
            _ => "没有找到键盘灯光接口。有线需要 Feature=64、usage_page=0xFF13；"
               + "2.4G 需要 Output=32、usage_page=0xFF60。",
        };
        throw new DeviceNotFoundException(msg);
    }

    private static void LightSendControl(IFeatureChannel ch, byte opcode,
        ReadOnlySpan<byte> parms, bool readback)
    {
        ch.SendPayload(Protocol.MakePayload(opcode, parms));
        if (readback)
        {
            Thread.Sleep(20);
            ch.GetPayload(1000);
        }
    }

    private static void SendLightUsb(IFeatureChannel ch, LightEffect effect)
    {
        effect.Validate();
        LightSendControl(ch, 0x18, ReadOnlySpan<byte>.Empty, true);
        LightSendControl(ch, 0x13, new byte[] { 0, 0, 0, 0, 0, 0, 1 }, true);
        ch.SendPayload(effect.ToUsbPayload());
        Thread.Sleep(20);
        ch.GetPayload(1000);
        LightSendControl(ch, 0x02, ReadOnlySpan<byte>.Empty, true);
        LightSendControl(ch, 0xF0, ReadOnlySpan<byte>.Empty, false);
    }

    private static void SendLightWireless(IRawChannel raw, LightEffect effect)
    {
        effect.Validate();
        raw.Write(effect.ToWirelessPayload());
        Thread.Sleep(10);
    }

    /// <summary>写入完整灯效；返回写入的灯效。</summary>
    public static LightEffect SetLight(LightEffect effect, string mode = "auto",
        DeviceProfile? profile = null, LightingTarget? target = null)
    {
        target ??= FindLightingTarget(mode, profile);
        effect.Validate(target.Profile);
        if (target.Mode == "usb")
        {
            using var ch = Hid.OpenFeature(target.Dev.Path);
            SendLightUsb(ch, effect);
        }
        else
        {
            using var raw = Hid.OpenRaw(target.Dev.Path, target.Dev.ReportIn + 1);
            SendLightWireless(raw, effect);
        }
        return effect;
    }

    /// <summary>关闭背光（灯效模式 20）。</summary>
    public static LightEffect SetLightOff(string mode = "auto",
        DeviceProfile? profile = null, LightingTarget? target = null)
    {
        target ??= FindLightingTarget(mode, profile);
        var effect = new LightEffect { Mode = Lighting.ModeOff };
        return SetLight(effect, mode, profile, target);
    }

    private static LightingTarget RequireUsbLighting(string mode, DeviceProfile? profile,
        LightingTarget? target)
    {
        target ??= FindLightingTarget(mode, profile);
        if (target.Mode != "usb")
            throw new LightingException(
                "逐键灯光只能通过 USB 有线写入。请插上 USB 线并把键盘切到有线模式。");
        return target;
    }

    /// <summary>把 144 项逐键颜色写到键盘（仅 USB 有线），返回实际颜色表。</summary>
    public static List<Rgb> ApplyPerKeyColors(IReadOnlyList<Rgb>? colors,
        string mode = "auto", DeviceProfile? profile = null,
        LightingTarget? target = null)
    {
        var table = Lighting.NormalizeKeyColors(colors);
        target = RequireUsbLighting(mode, profile, target);
        var payload = Lighting.BuildPerKeyPayload(table);
        using var ch = Hid.OpenFeature(target.Dev.Path);
        LightSendControl(ch, 0x18, ReadOnlySpan<byte>.Empty, true);
        LightSendControl(ch, 0x13, new byte[] { 0, 0, 0, 0, 0, 0, 1 }, true);
        var realtime = new byte[64];
        realtime[0] = 0x80;
        realtime[5] = 0x05;
        realtime[9] = 0xAA;
        realtime[10] = 0x55;
        ch.SendPayload(realtime);
        LightSendControl(ch, 0x02, ReadOnlySpan<byte>.Empty, true);
        LightSendControl(ch, 0xF0, ReadOnlySpan<byte>.Empty, true);
        LightSendControl(ch, 0x18, ReadOnlySpan<byte>.Empty, true);
        LightSendControl(ch, 0x23, new byte[] { 0, 0, 0, 0, 0, 0, 9 }, true);
        for (int i = 0; i < Lighting.PerKeyChunkCount; i++)
        {
            var chunk = new byte[Lighting.PerKeyChunkLen];
            Array.Copy(payload, i * Lighting.PerKeyChunkLen, chunk, 0,
                Lighting.PerKeyChunkLen);
            ch.SendPayload(chunk);
        }
        LightSendControl(ch, 0x02, ReadOnlySpan<byte>.Empty, true);
        return table;
    }

    /// <summary>清空键盘里的逐键灯光数据（仅 USB 有线）。</summary>
    public static void ClearPerKeyColors(string mode = "auto",
        DeviceProfile? profile = null, LightingTarget? target = null)
    {
        target = RequireUsbLighting(mode, profile, target);
        using var ch = Hid.OpenFeature(target.Dev.Path);
        LightSendControl(ch, 0x19, ReadOnlySpan<byte>.Empty, true);
        LightSendControl(ch, 0x15, new byte[] { 0, 0, 0, 0, 0, 0, 8 }, true);
        var zero = new byte[64];
        for (int i = 0; i < 8; i++)
            ch.SendPayload(zero);
        LightSendControl(ch, 0x02, ReadOnlySpan<byte>.Empty, true);
    }
}
