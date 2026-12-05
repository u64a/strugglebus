using System.IO;
using System.Runtime.InteropServices;
using System.Windows;

namespace StruggleBusMonitor;

/// <summary>
/// How a one-time secret leaves the App, and how the App keeps it out of sight of the rest of the PC
/// while it is shown: clipboard formats that keep it out of clipboard history, cloud sync and
/// clipboard monitors, and the display affinity that keeps the window out of screen captures.
/// </summary>
internal static class SecretClipboard
{
    /// <summary>Its presence asks clipboard monitors, clipboard history among them, to ignore the content.</summary>
    public const string ExcludeFromMonitors = "ExcludeClipboardContentFromMonitorProcessing";

    /// <summary>A DWORD: zero keeps the content out of Windows clipboard history.</summary>
    public const string CanIncludeInHistory = "CanIncludeInClipboardHistory";

    /// <summary>A DWORD: zero keeps the content out of cloud clipboard sync to the user's other devices.</summary>
    public const string CanUploadToCloud = "CanUploadToCloudClipboard";

    /// <summary>How long a copied secret stays on the clipboard before the App clears it.</summary>
    public static readonly TimeSpan ClearAfter = TimeSpan.FromSeconds(60);

    public const uint DisplayAffinityNone = 0x00;
    public const uint DisplayAffinityExcludeFromCapture = 0x11;

    /// <summary>The secret as text, with the three formats that keep it to this clipboard alone.</summary>
    public static DataObject Data(string text)
    {
        var data = new DataObject();
        data.SetText(text);
        data.SetData(ExcludeFromMonitors, Zero());
        data.SetData(CanIncludeInHistory, Zero());
        data.SetData(CanUploadToCloud, Zero());
        return data;
    }

    private static MemoryStream Zero() => new(new byte[sizeof(uint)]);

    /// <summary>Whether the clipboard, holding <paramref name="current"/> (null when no text), still holds the secret.</summary>
    public static bool Holds(string? current, string text) => text.Length > 0 && current == text;

    public static uint Affinity(bool exclude) => exclude ? DisplayAffinityExcludeFromCapture : DisplayAffinityNone;

    [DllImport("user32.dll", ExactSpelling = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool SetWindowDisplayAffinity(IntPtr window, uint affinity);
}
