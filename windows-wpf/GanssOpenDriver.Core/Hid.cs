// Hid.cs —— Windows 原生 HID 后端。
//
// 不依赖 hidapi / pywin32 / libusb：设备通过 SetupAPI 枚举，报告通过 hid.dll 的
// HidD_SetFeature / HidD_GetFeature，批量数据通过 kernel32 的 WriteFile / ReadFile
// （Overlapped I/O 实现超时）。
//
// Windows 的 HID 缓冲区同样以 report ID 开头；本设备所有报告都没有编号，因此
// 发送时补一个 0，读取时把开头的 0 去掉。这里统一使用“不含 report ID”的长度。

using System.Runtime.InteropServices;
using System.Text;

namespace GanssOpenDriver.Core;

public class HidException : Exception
{
    public HidException(string message) : base(message) { }
}

public sealed class DeviceInfo
{
    public string Path = "";
    public ushort Vid;
    public ushort Pid;
    public int Interface = -1;
    public ushort UsagePage;
    public ushort Usage;
    public string Product = "";
    public int ReportIn;    // 不含 report ID
    public int ReportOut;
    public int ReportFeat;
    public bool QueryOnly;

    public string Name => (Vid, Pid) switch
    {
        (0x05AC, 0x024F) => "GS3108T-PRO",
        (0x32C2, 0x0066) => "2.4G 接收器",
        (0x0C45, 0x8009) => "Sonix ISP (8009)",
        (0x0C45, 0x8801) => "Sonix ISP (8801)",
        _ => Product,
    };

    public string Label =>
        $"{Vid:x4}:{Pid:x4} if={Interface} usage={UsagePage:x4}:{Usage:x4} " +
        $"I{ReportIn}/O{ReportOut}/F{ReportFeat}";
}

public interface IFeatureChannel : IDisposable
{
    void SendPayload(byte[] payload64);
    byte[] GetPayload(int timeoutMs = 1000);
}

public interface IRawChannel : IDisposable
{
    void Write(byte[] payload);
    int Read(byte[] buffer, int timeoutMs);
}

public static class Hid
{
    // ------------------------------------------------------------ P/Invoke

    private const uint GENERIC_READ = 0x80000000;
    private const uint GENERIC_WRITE = 0x40000000;
    private const uint FILE_SHARE_READ = 0x00000001;
    private const uint FILE_SHARE_WRITE = 0x00000002;
    private const uint OPEN_EXISTING = 3;
    private const uint FILE_FLAG_OVERLAPPED = 0x40000000;

    private const uint DIGCF_PRESENT = 0x00000002;
    private const uint DIGCF_DEVICEINTERFACE = 0x00000010;

    private const int ERROR_IO_PENDING = 997;
    private const uint WAIT_OBJECT_0 = 0;

    [StructLayout(LayoutKind.Sequential)]
    private struct SP_DEVICE_INTERFACE_DATA
    {
        public int cbSize;
        public Guid InterfaceClassGuid;
        public int Flags;
        public IntPtr Reserved;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct HIDD_ATTRIBUTES
    {
        public int Size;
        public ushort VendorID;
        public ushort ProductID;
        public ushort VersionNumber;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct HIDP_CAPS
    {
        public ushort Usage;
        public ushort UsagePage;
        public ushort InputReportByteLength;
        public ushort OutputReportByteLength;
        public ushort FeatureReportByteLength;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 17)]
        public ushort[] Reserved;
        public ushort NumberLinkCollectionNodes;
        public ushort NumberInputButtonCaps;
        public ushort NumberInputValueCaps;
        public ushort NumberInputDataIndices;
        public ushort NumberOutputButtonCaps;
        public ushort NumberOutputValueCaps;
        public ushort NumberOutputDataIndices;
        public ushort NumberFeatureButtonCaps;
        public ushort NumberFeatureValueCaps;
        public ushort NumberFeatureDataIndices;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct NativeOverlappedEx
    {
        public IntPtr Internal;
        public IntPtr InternalHigh;
        public uint Offset;
        public uint OffsetHigh;
        public IntPtr hEvent;
    }

    [DllImport("hid.dll")]
    private static extern void HidD_GetHidGuid(out Guid guid);

    [DllImport("hid.dll", SetLastError = true)]
    private static extern bool HidD_GetAttributes(IntPtr h, ref HIDD_ATTRIBUTES attrs);

    [DllImport("hid.dll", SetLastError = true)]
    private static extern bool HidD_GetPreparsedData(IntPtr h, out IntPtr preparsed);

    [DllImport("hid.dll", SetLastError = true)]
    private static extern bool HidD_FreePreparsedData(IntPtr preparsed);

    [DllImport("hid.dll", SetLastError = true)]
    private static extern int HidP_GetCaps(IntPtr preparsed, ref HIDP_CAPS caps);

    [DllImport("hid.dll", SetLastError = true)]
    private static extern bool HidD_SetFeature(IntPtr h, byte[] buffer, int length);

    [DllImport("hid.dll", SetLastError = true)]
    private static extern bool HidD_GetFeature(IntPtr h, byte[] buffer, int length);

    [DllImport("hid.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool HidD_GetProductString(IntPtr h, char[] buffer, int length);

    [DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr SetupDiGetClassDevsW(ref Guid guid, IntPtr enumerator,
        IntPtr hwndParent, uint flags);

    [DllImport("setupapi.dll", SetLastError = true)]
    private static extern bool SetupDiEnumDeviceInterfaces(IntPtr hdev, IntPtr devInfo,
        ref Guid guid, uint index, ref SP_DEVICE_INTERFACE_DATA did);

    [DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool SetupDiGetDeviceInterfaceDetailW(IntPtr hdev,
        ref SP_DEVICE_INTERFACE_DATA did, IntPtr detail, int detailSize,
        ref int required, IntPtr devInfo);

    [DllImport("setupapi.dll", SetLastError = true)]
    private static extern bool SetupDiDestroyDeviceInfoList(IntPtr hdev);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateFileW(string name, uint access, uint share,
        IntPtr sec, uint disposition, uint flags, IntPtr template);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr h);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool WriteFile(IntPtr h, byte[] buffer, uint length,
        out uint written, ref NativeOverlappedEx ov);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool ReadFile(IntPtr h, byte[] buffer, uint length,
        out uint read, ref NativeOverlappedEx ov);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateEventW(IntPtr sec, bool manual, bool initial,
        string? name);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint WaitForSingleObject(IntPtr h, uint ms);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetOverlappedResult(IntPtr h, ref NativeOverlappedEx ov,
        out uint transferred, bool wait);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CancelIoEx(IntPtr h, ref NativeOverlappedEx ov);

    private static readonly IntPtr InvalidHandle = new(-1);

    // ---------------------------------------------------------------- 打开

    private static IntPtr OpenHandle(string path, bool overlapped)
    {
        uint flags = overlapped ? FILE_FLAG_OVERLAPPED : 0;
        var h = CreateFileW(path, GENERIC_READ | GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE, IntPtr.Zero, OPEN_EXISTING, flags,
            IntPtr.Zero);
        if (h == InvalidHandle || h == IntPtr.Zero)
            throw new HidException($"无法打开 {path}（Windows 错误 {Marshal.GetLastWin32Error()}）");
        return h;
    }

    /// <summary>只查询属性时使用 0 访问权限，避免与系统独占的键盘接口冲突。</summary>
    private static IntPtr OpenQueryHandle(string path)
    {
        var h = CreateFileW(path, 0, FILE_SHARE_READ | FILE_SHARE_WRITE, IntPtr.Zero,
            OPEN_EXISTING, 0, IntPtr.Zero);
        if (h == InvalidHandle || h == IntPtr.Zero)
            throw new HidException($"无法查询 {path}（Windows 错误 {Marshal.GetLastWin32Error()}）");
        return h;
    }

    private static int InterfaceNumber(string path)
    {
        int idx = path.IndexOf("mi_", StringComparison.OrdinalIgnoreCase);
        if (idx < 0 || idx + 5 > path.Length)
            return -1;
        return int.TryParse(path.Substring(idx + 3, 2),
            System.Globalization.NumberStyles.HexNumber, null, out int v) ? v : -1;
    }

    // ---------------------------------------------------------------- 枚举

    private static DeviceInfo? Inspect(string path)
    {
        bool queryOnly = false;
        IntPtr h;
        try
        {
            h = OpenHandle(path, overlapped: false);
        }
        catch (HidException)
        {
            h = OpenQueryHandle(path);
            queryOnly = true;
        }

        try
        {
            var attrs = new HIDD_ATTRIBUTES { Size = Marshal.SizeOf<HIDD_ATTRIBUTES>() };
            if (!HidD_GetAttributes(h, ref attrs))
                return null;

            if (!HidD_GetPreparsedData(h, out IntPtr preparsed))
                return null;
            HIDP_CAPS caps;
            try
            {
                caps = new HIDP_CAPS { Reserved = new ushort[17] };
                if (HidP_GetCaps(preparsed, ref caps) != 0)
                    return null;
            }
            finally
            {
                HidD_FreePreparsedData(preparsed);
            }

            var chars = new char[256];
            string product = "";
            if (HidD_GetProductString(h, chars, chars.Length * 2))
                product = new string(chars).TrimEnd('\0');

            return new DeviceInfo
            {
                Path = path,
                Vid = attrs.VendorID,
                Pid = attrs.ProductID,
                Interface = InterfaceNumber(path),
                UsagePage = caps.UsagePage,
                Usage = caps.Usage,
                Product = product,
                ReportIn = Math.Max(0, caps.InputReportByteLength - 1),
                ReportOut = Math.Max(0, caps.OutputReportByteLength - 1),
                ReportFeat = Math.Max(0, caps.FeatureReportByteLength - 1),
                QueryOnly = queryOnly,
            };
        }
        finally
        {
            CloseHandle(h);
        }
    }

    public static List<DeviceInfo> EnumerateDevices()
    {
        var result = new List<DeviceInfo>();
        HidD_GetHidGuid(out Guid guid);
        var hdev = SetupDiGetClassDevsW(ref guid, IntPtr.Zero, IntPtr.Zero,
            DIGCF_PRESENT | DIGCF_DEVICEINTERFACE);
        if (hdev == InvalidHandle || hdev == IntPtr.Zero)
            return result;

        try
        {
            for (uint index = 0; ; index++)
            {
                var did = new SP_DEVICE_INTERFACE_DATA
                {
                    cbSize = Marshal.SizeOf<SP_DEVICE_INTERFACE_DATA>(),
                };
                if (!SetupDiEnumDeviceInterfaces(hdev, IntPtr.Zero, ref guid, index, ref did))
                    break;

                var detail = Marshal.AllocHGlobal(4096);
                string? path = null;
                try
                {
                    Marshal.WriteInt32(detail, IntPtr.Size == 8 ? 8 : 6);
                    int required = 0;
                    if (SetupDiGetDeviceInterfaceDetailW(hdev, ref did, detail, 4096,
                            ref required, IntPtr.Zero))
                    {
                        path = Marshal.PtrToStringUni(detail + 4);
                    }
                }
                finally
                {
                    Marshal.FreeHGlobal(detail);
                }

                if (string.IsNullOrEmpty(path))
                    continue;
                try
                {
                    var info = Inspect(path);
                    if (info != null)
                        result.Add(info);
                }
                catch (HidException)
                {
                    // 打不开就跳过，和 Python 版行为一致
                }
            }
        }
        finally
        {
            SetupDiDestroyDeviceInfoList(hdev);
        }
        return result;
    }

    // ---------------------------------------------------------- Overlapped

    private static bool WaitOverlapped(IntPtr handle, ref NativeOverlappedEx ov,
        int timeoutMs)
    {
        uint rc = WaitForSingleObject(ov.hEvent, (uint)Math.Max(0, timeoutMs));
        if (rc == WAIT_OBJECT_0)
            return true;
        // 超时：先请求取消并等待取消完成，避免调用方释放缓冲区时内核仍持有它。
        CancelIoEx(handle, ref ov);
        WaitForSingleObject(ov.hEvent, 1000);
        GetOverlappedResult(handle, ref ov, out _, false);
        return false;
    }

    // ---------------------------------------------------------------- 通道

    private sealed class FeatureChannel(string path) : IFeatureChannel
    {
        private readonly IntPtr _handle = OpenHandle(path, overlapped: false);

        public void SendPayload(byte[] payload64)
        {
            var buf = new byte[65];
            Array.Copy(payload64, 0, buf, 1, 64);
            if (!HidD_SetFeature(_handle, buf, buf.Length))
                throw new HidException($"SetFeature 失败（Windows 错误 {Marshal.GetLastWin32Error()}）");
        }

        public byte[] GetPayload(int timeoutMs = 1000)
        {
            var buf = new byte[65];
            if (!HidD_GetFeature(_handle, buf, buf.Length))
                throw new HidException($"GetFeature 失败（Windows 错误 {Marshal.GetLastWin32Error()}）");
            var outBuf = new byte[64];
            Array.Copy(buf, 1, outBuf, 0, 64);
            return outBuf;
        }

        public void Dispose() => CloseHandle(_handle);
    }

    private sealed class RawChannel : IRawChannel
    {
        private readonly IntPtr _handle;
        private readonly int _inputLen;    // 含 report ID

        public RawChannel(string path, int inputLen)
        {
            _inputLen = Math.Max(0, inputLen);
            _handle = OpenHandle(path, overlapped: true);
        }

        public void Write(byte[] payload)
        {
            var data = new byte[payload.Length + 1];
            Array.Copy(payload, 0, data, 1, payload.Length);

            var ov = new NativeOverlappedEx
            {
                hEvent = CreateEventW(IntPtr.Zero, true, false, null),
            };
            if (ov.hEvent == IntPtr.Zero)
                throw new HidException("CreateEventW 失败");

            try
            {
                bool ok = WriteFile(_handle, data, (uint)data.Length, out uint written, ref ov);
                if (!ok)
                {
                    if (Marshal.GetLastWin32Error() != ERROR_IO_PENDING)
                        throw new HidException($"HID 写入失败（Windows 错误 {Marshal.GetLastWin32Error()}）");
                    if (!WaitOverlapped(_handle, ref ov, 5000))
                        throw new HidException("HID 写入超时");
                    if (!GetOverlappedResult(_handle, ref ov, out written, false))
                        throw new HidException($"HID 写入失败（Windows 错误 {Marshal.GetLastWin32Error()}）");
                }
                if (written != (uint)data.Length)
                    throw new HidException($"HID 写入不完整：{written}/{data.Length}");
            }
            finally
            {
                CloseHandle(ov.hEvent);
            }
        }

        public int Read(byte[] buffer, int timeoutMs)
        {
            int readLen = Math.Max(Math.Max(buffer.Length, _inputLen), 1);
            var tmp = new byte[readLen];

            var ov = new NativeOverlappedEx
            {
                hEvent = CreateEventW(IntPtr.Zero, true, false, null),
            };
            if (ov.hEvent == IntPtr.Zero)
                throw new HidException("CreateEventW 失败");

            uint got;
            try
            {
                bool ok = ReadFile(_handle, tmp, (uint)readLen, out got, ref ov);
                if (!ok)
                {
                    if (Marshal.GetLastWin32Error() != ERROR_IO_PENDING)
                        return 0;
                    if (!WaitOverlapped(_handle, ref ov, timeoutMs))
                        return 0;
                    if (!GetOverlappedResult(_handle, ref ov, out got, false))
                        return 0;
                }
            }
            finally
            {
                CloseHandle(ov.hEvent);
            }

            int n = (int)got;
            // 去掉 Windows 补上的 report ID 0
            int srcStart = 0;
            if (n > 0 && tmp[0] == 0 && n == _inputLen)
            {
                srcStart = 1;
                n -= 1;
            }
            if (n > buffer.Length)
                n = buffer.Length;
            Array.Copy(tmp, srcStart, buffer, 0, n);
            return n;
        }

        public void Dispose() => CloseHandle(_handle);
    }

    public static IFeatureChannel OpenFeature(string path) => new FeatureChannel(path);

    public static IRawChannel OpenRaw(string path, int inputLen = 0) =>
        new RawChannel(path, inputLen);
}
