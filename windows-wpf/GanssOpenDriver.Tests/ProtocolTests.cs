// ProtocolTests.cs —— 协议层回归测试。
//
// 这些期望值是用已经真机验证过的 Python 实现（ganss_open_driver/protocol.py）对同样输入
// 生成的，二者输出逐字节一致。改动协议时必须同步更新这里的向量。

using System.Security.Cryptography;
using GanssOpenDriver.Core;
using Xunit;

namespace GanssOpenDriver.Tests;

public class ProtocolTests
{
    private static (List<byte[]> Frames, List<int> Delays) MakeFrames()
    {
        int W = Protocol.ScreenW, H = Protocol.ScreenH;
        var frames = new List<byte[]>();
        for (int f = 0; f < 3; f++)
        {
            var rgb = new byte[W * H * 3];
            for (int i = 0; i < rgb.Length; i++)
                rgb[i] = (byte)((f * 31 + i * 7) & 0xFF);
            frames.Add(rgb);
        }
        return (frames, new List<int> { 80, 90, 100 });
    }

    private static string Sha(byte[] b) =>
        Convert.ToHexString(SHA256.HashData(b)).ToLowerInvariant();

    private static string Hex(byte[] b) =>
        Convert.ToHexString(b).ToLowerInvariant();

    [Fact]
    public void Buffer_Has_Expected_Layout_And_Content()
    {
        var (frames, delays) = MakeFrames();
        var buf = Protocol.BuildBuffer(frames, delays);

        Assert.Equal(194656, buf.Length);
        Assert.Equal(3, buf[0]);                       // 帧数
        Assert.Equal(40, buf[1]);                      // 80ms / 2
        Assert.Equal(45, buf[2]);                      // 90ms / 2
        Assert.Equal(50, buf[3]);                      // 100ms / 2
        Assert.Equal(
            "947b3714f93d7d4e5702d69c06b28306a0f7959692e44a7f8f9f14329846ad57",
            Sha(buf));
    }

    [Fact]
    public void Buffer_Pads_Delays_To_0xFF()
    {
        var (frames, _) = MakeFrames();
        var buf = Protocol.BuildBuffer(
            new List<byte[]> { frames[0] }, new List<int> { 80 });
        Assert.Equal(1, buf[0]);
        Assert.Equal(40, buf[1]);          // 唯一一帧的延迟
        for (int i = 2; i < 256; i++)      // 其余延迟槽位保持 0xFF
            Assert.Equal(0xFF, buf[i]);
    }

    [Fact]
    public void BuildBuffer_Uses_Profile_Geometry()
    {
        var small = new DeviceProfile
        {
            Key = "TEST", Name = "test",
            UsbVid = 0, UsbPid = 0, WlVid = 0, WlPid = 0,
            ScreenW = 4, ScreenH = 2, MaxFrames = 2, Head = 0x10,
        };
        var frames = new List<byte[]>
        {
            new byte[4 * 2 * 3],
            new byte[4 * 2 * 3],
            new byte[4 * 2 * 3],   // 超出 MaxFrames，应被截断
        };
        var buf = Protocol.BuildBuffer(frames, new List<int> { 80, 90, 100 }, small);
        Assert.Equal(0x10 + 2 * (4 * 2 * 2), buf.Length);
        Assert.Equal(2, buf[0]);           // 帧数被 MaxFrames 截断
        Assert.Equal(40, buf[1]);          // 80ms / 2
    }

    [Fact]
    public void Rgb565_Matches_Known_Vector()
    {
        var one = new byte[] { 0x12, 0x34, 0x56, 0xFF, 0x80, 0x00 };
        var out565 = new byte[4];
        Protocol.RgbTo565(one, out565);
        Assert.Equal("aa1100fc", Hex(out565));
    }

    [Fact]
    public void Usb_Params_Match_Known_Vector()
    {
        var (frames, delays) = MakeFrames();
        var buf = Protocol.BuildBuffer(frames, delays);
        int blocks = Protocol.UsbBlockCount(buf.Length);
        Assert.Equal(48, blocks);
        Assert.Equal("0100000000003000", Hex(Protocol.UsbUploadParams(1, blocks)));
    }

    [Fact]
    public void Stream_Header_And_First_Packets_Match_Known_Vector()
    {
        var (frames, delays) = MakeFrames();
        var buf = Protocol.BuildBuffer(frames, delays);
        int count = Protocol.StreamPacketCount(buf.Length);
        Assert.Equal(6952, count);
        Assert.Equal(
            "7f030001281b00000000000000000000000000000000000000000000000000c6",
            Hex(Protocol.StreamHeader(1, count)));

        var pkt0 = Protocol.StreamDataPacket(0,
            buf.AsSpan(0, Protocol.StreamPacket));
        Assert.Equal(
            "80000003282d32fffffffffffffffffffffffffffffffffffffffffffffffff2",
            Hex(pkt0));

        var pkt1 = Protocol.StreamDataPacket(1,
            buf.AsSpan(Protocol.StreamPacket, Protocol.StreamPacket));
        Assert.Equal(
            "800100ffffffffffffffffffffffffffffffffffffffffffffffffffffffff65",
            Hex(pkt1));
    }

    [Fact]
    public void Stream_Last_Packet_Pads_With_0xFF()
    {
        var (frames, delays) = MakeFrames();
        var buf = Protocol.BuildBuffer(frames, delays);
        int last = Protocol.StreamPacketCount(buf.Length) - 1;
        int off = last * Protocol.StreamPacket;
        var pkt = Protocol.StreamDataPacket(last, buf.AsSpan(off));

        Assert.Equal(
            "80271b7eef21f8c4106621093acb526e63117cb39476a519bebbce5ee700f860",
            Hex(pkt));
    }

    [Fact]
    public void Command_Payloads_And_Response_Check()
    {
        Assert.Equal(
            "0418" + new string('0', 124),
            Hex(Protocol.MakePayload(0x18, ReadOnlySpan<byte>.Empty)));

        var p72 = Protocol.MakePayload(0x72, Protocol.UsbUploadParams(2, 538));
        Assert.StartsWith("04720200000000001a0200", Hex(p72));

        Assert.True(Protocol.ResponseOk(new byte[] { 0x04, 0x18, 0, 0x01 }));
        Assert.False(Protocol.ResponseOk(new byte[] { 0x04, 0x18, 0, 0x00 }));
        Assert.False(Protocol.ResponseOk(new byte[] { 0x00, 0x18, 0, 0x01 }));
    }
}
