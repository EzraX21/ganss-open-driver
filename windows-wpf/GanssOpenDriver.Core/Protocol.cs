// Protocol.cs —— 与操作系统无关的打包逻辑。
//
// 对应文档 docs/protocol.md 第 3、4、5、6 节。这个文件不引用任何 Windows API，
// 可以在任何平台上单元测试。

namespace GanssOpenDriver.Core;

public static class Protocol
{
    public const int ScreenW = 240;
    public const int ScreenH = 135;
    public const int MaxFrames = 108;
    public const int FrameBytes = ScreenW * ScreenH * 2;   // 64800
    public const int Head = 0x100;

    public const int UsbChunk = 4096;
    public const int StreamPacket = 28;

    public const int CtrlFeatureLen = 64;
    public const int BulkOutputLen = 4096;
    public const int StreamLen = 32;

    public const byte Magic = 0x04;

    /// <summary>RGB888（每像素 3 字节）转 RGB565 小端。</summary>
    public static void RgbTo565(ReadOnlySpan<byte> rgb, Span<byte> out565)
    {
        int n = rgb.Length / 3;
        for (int i = 0, j = 0; i < n; i++, j += 2)
        {
            byte r = rgb[i * 3 + 0];
            byte g = rgb[i * 3 + 1];
            byte b = rgb[i * 3 + 2];
            ushort v = (ushort)(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3));
            out565[j] = (byte)(v & 0xFF);
            out565[j + 1] = (byte)(v >> 8);
        }
    }

    private static byte DelayToByte(int delayMs)
    {
        int v = delayMs / 2;
        if (v < 1) v = 1;
        if (v > 255) v = 255;
        return (byte)v;
    }

    /// <summary>
    /// 打包完整屏幕缓冲区。frames 每项必须是 profile 屏幕尺寸对应的 RGB888；
    /// delays 单位毫秒。profile 为 null 时用默认型号。
    /// </summary>
    public static byte[] BuildBuffer(IReadOnlyList<byte[]> frames,
                                     IReadOnlyList<int> delays,
                                     DeviceProfile? profile = null)
    {
        profile ??= Profiles.Default;
        if (frames.Count < 1)
            throw new ArgumentException("没有可上传的帧", nameof(frames));

        int frameBytes = profile.FrameBytes;
        int n = Math.Min(frames.Count, profile.MaxFrames);
        int total = profile.Head + n * frameBytes;
        var buf = new byte[total];
        Array.Fill(buf, (byte)0xFF);
        buf[0] = (byte)n;
        for (int i = 0; i < n; i++)
            buf[1 + i] = DelayToByte(delays.Count > i ? delays[i] : 100);

        int dst = profile.Head;
        for (int i = 0; i < n; i++)
        {
            var rgb = frames[i];
            if (rgb.Length != profile.ScreenW * profile.ScreenH * 3)
                throw new ArgumentException($"第 {i + 1} 帧长度不对：{rgb.Length}");
            RgbTo565(rgb, buf.AsSpan(dst, frameBytes));
            dst += frameBytes;
        }
        return buf;
    }

    // -------------------------------------------------------------- 命令

    public static byte[] MakePayload(byte opcode, ReadOnlySpan<byte> parms)
    {
        var payload = new byte[64];
        payload[0] = Magic;
        payload[1] = opcode;
        if (!parms.IsEmpty)
            parms.Slice(0, Math.Min(parms.Length, 62)).CopyTo(payload.AsSpan(2));
        return payload;
    }

    public static bool ResponseOk(ReadOnlySpan<byte> resp) =>
        resp.Length > 3 && resp[0] == Magic && resp[3] == 0x01;

    // ------------------------------------------------------------ 有线

    public static int UsbBlockCount(int dataLen) =>
        (dataLen + UsbChunk - 1) / UsbChunk;

    /// <summary>0x72 命令的 8 字节参数：slot，保留 5 字节，块数 16 位小端。</summary>
    public static byte[] UsbUploadParams(int slot, int blocks)
    {
        var p = new byte[8];
        p[0] = (byte)(slot & 0xFF);
        p[6] = (byte)(blocks & 0xFF);
        p[7] = (byte)((blocks >> 8) & 0xFF);
        return p;
    }

    // ------------------------------------------------------------ 2.4G

    public static int StreamPacketCount(int dataLen) =>
        (dataLen + StreamPacket - 1) / StreamPacket;

    private static void StreamChecksum(byte[] pkt)
    {
        int sum = 0;
        for (int i = 0; i < 31; i++)
            sum += pkt[i];
        pkt[31] = (byte)(sum & 0xFF);
    }

    public static byte[] StreamHeader(int slot, int count)
    {
        var pkt = new byte[32];
        pkt[0] = 0x7F;
        pkt[1] = 0x03;
        pkt[2] = 0x00;
        pkt[3] = (byte)(slot & 0xFF);
        pkt[4] = (byte)(count & 0xFF);
        pkt[5] = (byte)((count >> 8) & 0xFF);
        pkt[6] = (byte)((count >> 16) & 0xFF);
        StreamChecksum(pkt);
        return pkt;
    }

    public static byte[] StreamDataPacket(int index, ReadOnlySpan<byte> chunk)
    {
        if (chunk.Length > StreamPacket)
            chunk = chunk.Slice(0, StreamPacket);
        var pkt = new byte[32];
        pkt[0] = (byte)(0x80 | ((index >> 16) & 0x7F));
        pkt[1] = (byte)(index & 0xFF);
        pkt[2] = (byte)((index >> 8) & 0xFF);
        chunk.CopyTo(pkt.AsSpan(3));
        for (int i = 3 + chunk.Length; i < 31; i++)
            pkt[i] = 0xFF;
        StreamChecksum(pkt);
        return pkt;
    }
}
