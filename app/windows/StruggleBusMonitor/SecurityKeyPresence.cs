using System.Runtime.InteropServices;
using Windows.Devices.Enumeration;
using Windows.Devices.HumanInterfaceDevice;

namespace StruggleBusMonitor;

/// <summary>
/// Whether a FIDO2 security key is plugged in by USB, asked of Windows' own device list: the
/// devices that say they speak FIDO (HID usage page 0xF1D0, usage 1). Nothing is opened and the
/// key is never asked anything, so its contents are not touched. Whether the key has a PIN cannot
/// be learned this way: that needs a question to the key itself, which Windows lets only an
/// administrator ask.
/// </summary>
internal static class SecurityKeyPresence
{
    public const ushort FidoUsagePage = 0xF1D0;
    public const ushort FidoUsage = 0x0001;

    /// <summary>True when one is listed, false when none is, null when Windows could not say.</summary>
    public static Task<bool?> PluggedInAsync() => PluggedInAsync(async selector => (await DeviceInformation.FindAllAsync(selector)).Count);

    internal static async Task<bool?> PluggedInAsync(Func<string, Task<int>> count)
    {
        try
        {
            return await count(HidDevice.GetDeviceSelector(FidoUsagePage, FidoUsage)) > 0;
        }
        catch (Exception error) when (error is COMException or UnauthorizedAccessException or InvalidOperationException)
        {
            return null;
        }
    }
}
