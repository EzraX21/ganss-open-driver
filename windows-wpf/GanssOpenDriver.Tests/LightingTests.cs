// LightingTests.cs —— 键盘灯光协议层回归测试。
//
// 这些期望值与 Python 参考实现（ganss_open_driver/lighting.py）一致。

using GanssOpenDriver.Core;
using Xunit;

namespace GanssOpenDriver.Tests;

public class LightingTests
{
    private static string Hex(byte[] b) =>
        Convert.ToHexString(b).ToLowerInvariant();

    [Fact]
    public void Usb_Payload_Has_Expected_Layout()
    {
        var effect = new LightEffect
        {
            Mode = 7,
            Red = 1,
            Green = 2,
            Blue = 3,
            Colorful = 1,
            Brightness = 4,
            Speed = 2,
            Direction = 1,
        };
        var p = effect.ToUsbPayload();
        Assert.Equal(64, p.Length);
        Assert.Equal(7, p[0]);
        Assert.Equal(new byte[] { 1, 2, 3 }, p[1..4]);
        Assert.Equal(1, p[8]);
        Assert.Equal(4, p[9]);
        Assert.Equal(2, p[10]);
        Assert.Equal(1, p[11]);
        Assert.Equal(new byte[] { 0xAA, 0x55 }, p[14..16]);
        Assert.All(p[4..8], b => Assert.Equal(0, b));
        Assert.All(p[16..], b => Assert.Equal(0, b));
    }

    [Fact]
    public void Wireless_Payload_Has_Expected_Layout_And_Checksum()
    {
        var effect = new LightEffect
        {
            Mode = 11,
            Red = 255,
            Green = 128,
            Blue = 0,
            Colorful = 1,
            Brightness = 5,
            Speed = 3,
            Direction = 2,
        };
        var p = effect.ToWirelessPayload();
        Assert.Equal(32, p.Length);
        Assert.Equal(new byte[] { 0x05, 0x10, 0x00, 11 }, p[0..4]);
        Assert.Equal(new byte[] { 255, 128, 0 }, p[4..7]);
        Assert.Equal(1, p[11]);
        Assert.Equal(5, p[12]);
        Assert.Equal(3, p[13]);
        Assert.Equal(2, p[14]);
        Assert.Equal(new byte[] { 0xAA, 0x55 }, p[17..19]);
        int sum = 0;
        for (int i = 0; i < 31; i++)
            sum += p[i];
        Assert.Equal((byte)(sum & 0xFF), p[31]);
    }

    [Fact]
    public void PerKey_Payload_Has_144_Records_And_Trailer()
    {
        var colors = Lighting.NormalizeKeyColors(
            new Dictionary<int, Rgb> { [39] = new(255, 0, 0) });
        var payload = Lighting.BuildPerKeyPayload(colors);
        Assert.Equal(576, payload.Length);
        Assert.Equal(new byte[] { 0, 0, 0, 0 }, payload[0..4]);
        int off = 39 * 4;
        Assert.Equal(new byte[] { 39, 255, 0, 0 }, payload[off..(off + 4)]);
        Assert.Equal(143, payload[572]);
        Assert.Equal(new byte[] { 0xAA, 0x55 }, payload[574..576]);
    }

    [Fact]
    public void Mode_Color_And_Key_Resolution()
    {
        Assert.Equal(1, Lighting.ResolveMode("static"));
        Assert.Equal(7, Lighting.ResolveMode("breathing"));
        Assert.Equal(7, Lighting.ResolveMode("动态呼吸"));
        Assert.Equal(11, Lighting.ResolveMode("wave"));
        Assert.Equal(20, Lighting.ResolveMode("off"));
        Assert.Equal(20, Lighting.ResolveMode("0x14"));
        Assert.Equal(20, Lighting.ResolveMode("20"));
        Assert.Throws<ArgumentException>(() => Lighting.ResolveMode("0"));
        Assert.Throws<ArgumentException>(() => Lighting.ResolveMode("21"));
        Assert.Throws<ArgumentException>(() => Lighting.ResolveMode("no-such-mode"));

        Assert.Equal(new Rgb(255, 128, 0), Lighting.ParseColor("#ff8000"));
        Assert.Equal(new Rgb(255, 0, 0), Lighting.ParseColor("f00"));
        Assert.Equal(new Rgb(255, 0, 1), Lighting.ParseColor("255,0,1"));
        Assert.Equal(new Rgb(255, 0, 0), Lighting.ParseColor("red"));
        Assert.Equal(new Rgb(255, 0, 0), Lighting.ParseColor("红"));
        Assert.Throws<ArgumentException>(() => Lighting.ParseColor("#12"));
        Assert.Throws<ArgumentException>(() => Lighting.ParseColor("256,0,0"));

        Assert.Equal(0, Lighting.ParseColorful("0"));
        Assert.Equal(1, Lighting.ParseColorful("1"));
        Assert.Equal(1, Lighting.ParseColorful("on"));
        Assert.Equal(0, Lighting.ParseColorful("off"));
        Assert.Equal(1, Lighting.ParseColorful("多彩"));
        Assert.Equal(0, Lighting.ParseColorful("单色"));
        Assert.Throws<ArgumentException>(() => Lighting.ParseColorful("2"));

        Assert.Equal(39, Lighting.ResolveKey("W"));
        Assert.Equal(39, Lighting.ResolveKey("w"));
        Assert.Equal(94, Lighting.ResolveKey("Space"));
        Assert.Equal(1, Lighting.ResolveKey("Esc"));
        Assert.Equal(101, Lighting.ResolveKey("↑"));
        Assert.Equal(99, Lighting.ResolveKey("left"));
        Assert.Equal(85, Lighting.ResolveKey("Enter"));
        Assert.Equal(106, Lighting.ResolveKey("numpad_enter"));
        Assert.Equal(20, Lighting.ResolveKey("!1"));
        Assert.Equal(86, Lighting.ResolveKey("1"));
        Assert.Equal(34, Lighting.ResolveKey("#34"));
        Assert.Equal(34, Lighting.ResolveKey("led34"));
        Assert.Throws<ArgumentException>(() => Lighting.ResolveKey("NoSuchKey"));
        Assert.Throws<ArgumentException>(() => Lighting.ResolveKey("#144"));
    }

    [Fact]
    public void Validate_Checks_Profile_Ranges()
    {
        var profile = Profiles.Default;
        var effect = new LightEffect { Brightness = 5, Speed = 5 };
        effect.Validate(profile);
        effect.Brightness = 0;
        effect.Speed = 0;
        effect.Validate(profile);
        effect.Brightness = 6;
        Assert.Throws<ArgumentException>(() => effect.Validate(profile));
        effect.Brightness = 5;
        effect.Speed = 6;
        Assert.Throws<ArgumentException>(() => effect.Validate(profile));
        effect.Speed = 3;
        effect.Direction = 4;
        Assert.Throws<ArgumentException>(() => effect.Validate(profile));
        effect.Direction = 0;
        effect.Colorful = 2;
        Assert.Throws<ArgumentException>(() => effect.Validate(profile));
        effect.Colorful = 0;
        effect.Mode = 0;
        Assert.Throws<ArgumentException>(() => effect.Validate(profile));
        effect.Mode = 21;
        Assert.Throws<ArgumentException>(() => effect.Validate(profile));
    }

    [Fact]
    public void Key_Color_Store_Roundtrips()
    {
        string dir = Path.Combine(Path.GetTempPath(), "ganss-lighting-test-" + Guid.NewGuid());
        try
        {
            string path = Path.Combine(dir, "per-key-colors.json");
            var colors = Lighting.NormalizeKeyColors(
                new Dictionary<int, Rgb> { [39] = new(255, 0, 0) });
            Assert.Equal(new Rgb(0, 0, 0), Lighting.LoadKeyColors(path)[39]);
            Lighting.SaveKeyColors(colors, path);
            var loaded = Lighting.LoadKeyColors(path);
            Assert.Equal(new Rgb(255, 0, 0), loaded[39]);
            Assert.Equal(new Rgb(0, 0, 0), loaded[38]);
            string json = File.ReadAllText(path);
            Assert.Contains("\"colors\"", json);
            Assert.Contains("#FF0000", json);
        }
        finally
        {
            if (Directory.Exists(dir))
                Directory.Delete(dir, recursive: true);
        }
    }
}
