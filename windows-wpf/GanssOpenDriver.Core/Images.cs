// Images.cs —— 用 WPF 的图像解码器把图片统一成型号屏幕尺寸的 RGB888 帧。
//
// BitmapDecoder / GifBitmapDecoder 覆盖 GIF（含动画）、PNG、JPEG、BMP、TIFF 等。
// 缩放 / 黑边 / 透明合成逻辑对应 docs/protocol.md 第 7 节。

using System.IO;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace GanssOpenDriver.Core;

public sealed class GanssFrame
{
    public byte[] Rgb = Array.Empty<byte>();
    public int DelayMs = 100;
}

public static class ImageLoader
{
    private const int DefaultDelayMs = 100;

    public static List<GanssFrame> Load(string path, bool stretch, int maxFrames,
        DeviceProfile? profile = null)
    {
        profile ??= Profiles.Default;
        if (maxFrames < 1)
            maxFrames = profile.MaxFrames;

        BitmapDecoder decoder;
        using (var stream = File.OpenRead(path))
        {
            decoder = BitmapDecoder.Create(stream,
                BitmapCreateOptions.PreservePixelFormat, BitmapCacheOption.OnLoad);
        }

        var result = new List<GanssFrame>();
        var frames = decoder.Frames;
        if (frames.Count == 0)
            throw new InvalidOperationException("图片没有可用的帧");

        int limit = Math.Min(frames.Count, maxFrames);
        for (int i = 0; i < limit; i++)
        {
            var src = frames[i];
            if (src.PixelWidth < 1 || src.PixelHeight < 1)
                continue;

            result.Add(new GanssFrame
            {
                Rgb = RenderFrame(src, stretch, profile),
                DelayMs = FrameDelayMs(src),
            });
        }

        if (result.Count == 0)
            throw new InvalidOperationException("图片没有可用的帧");
        return result;
    }

    /// <summary>从 GIF 帧元数据读取延迟；单位从厘秒换算为毫秒。</summary>
    private static int FrameDelayMs(BitmapFrame frame)
    {
        try
        {
            if (frame.Metadata is BitmapMetadata md)
            {
                object? v = md.GetQuery("/grctlext/Delay");
                int cs = v switch
                {
                    ushort u => u,
                    short s => s,
                    int i => i,
                    byte b => b,
                    _ => 0,
                };
                if (cs > 0)
                    return cs * 10;
            }
        }
        catch
        {
            // 元数据缺失或格式不支持时退回默认延迟
        }
        return DefaultDelayMs;
    }

    /// <summary>把一帧缩放/居中到型号屏幕尺寸的黑底画布，再转成 RGB888。</summary>
    private static byte[] RenderFrame(BitmapSource src, bool stretch, DeviceProfile profile)
    {
        int W = profile.ScreenW;
        int H = profile.ScreenH;
        int sw = src.PixelWidth;
        int sh = src.PixelHeight;

        int nw, nh;
        if (stretch)
        {
            nw = W;
            nh = H;
        }
        else
        {
            double scale = Math.Min((double)W / sw, (double)H / sh);
            nw = Math.Max(1, (int)Math.Round(sw * scale));
            nh = Math.Max(1, (int)Math.Round(sh * scale));
        }
        if (nw > W) nw = W;
        if (nh > H) nh = H;
        int ox = (W - nw) / 2;
        int oy = (H - nh) / 2;

        var visual = new DrawingVisual();
        using (DrawingContext dc = visual.RenderOpen())
        {
            dc.DrawRectangle(Brushes.Black, null, new Rect(0, 0, W, H));
            dc.DrawImage(src, new Rect(ox, oy, nw, nh));
        }

        // 用 Pbgra32（RenderTargetBitmap 支持最好），再手动转 RGB888。
        var rtb = new RenderTargetBitmap(W, H, 96, 96, PixelFormats.Pbgra32);
        rtb.Render(visual);

        int stride = W * 4;
        var bgra = new byte[stride * H];
        rtb.CopyPixels(bgra, stride, 0);

        var rgb = new byte[W * H * 3];
        for (int p = 0, s = 0, d = 0; p < W * H; p++, s += 4, d += 3)
        {
            rgb[d + 0] = bgra[s + 2];   // R
            rgb[d + 1] = bgra[s + 1];   // G
            rgb[d + 2] = bgra[s + 0];   // B
        }
        return rgb;
    }
}
