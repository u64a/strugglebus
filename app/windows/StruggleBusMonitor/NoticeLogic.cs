using System.Globalization;
using System.Windows;
using System.Windows.Automation;

namespace StruggleBusMonitor;

/// <summary>How much a notice matters: it decides the notice bar's look and how a screen reader announces it.</summary>
public enum NoticeSeverity { Info, Success, Error }

/// <summary>What a notice reports. Each caller of the notice bar says which, and <see cref="NoticeLogic.Severity"/> decides the rest.</summary>
public enum NoticeKind
{
    /// <summary>Something the operator asked for did not happen, or something broke.</summary>
    Failure,

    /// <summary>The app will not do it until something else is done first.</summary>
    Refusal,

    /// <summary>What was typed or chosen cannot be used as it is.</summary>
    Validation,

    /// <summary>What the operator asked for is done.</summary>
    Done,

    /// <summary>Anything else worth knowing.</summary>
    Information
}

/// <summary>
/// The theme brushes a notice is drawn with, by resource key (see <see cref="Themes.Derive"/>).
/// <paramref name="ButtonText"/> is null when the buttons keep their usual colours.
/// </summary>
public sealed record NoticeLook(string Background, string Line, string Text, string? ButtonText, Thickness LineThickness);

/// <summary>
/// The notice bar's decisions, kept apart from the window so they can be tested: the severity of each
/// kind of message, how each severity looks and is announced, whether it pulses, and what Copy puts
/// on the clipboard. The window only shows what these say.
/// </summary>
public static class NoticeLogic
{
    public const string ErrorLabel = "Error";
    public const string CopyLabel = "Copy";
    public const string CopiedLabel = "Copied";
    public const string ClipboardBusyLabel = "Clipboard busy";

    /// <summary>How long Copy says "Copied" before it reads "Copy" again.</summary>
    public static readonly TimeSpan CopiedFor = TimeSpan.FromSeconds(2);

    /// <summary>The single fade when an error appears.</summary>
    public static readonly TimeSpan PulseLength = TimeSpan.FromMilliseconds(500);

    /// <summary>How strongly the pulse starts, as the opacity of the error colour laid over the bar.</summary>
    public const double PulseStrength = 0.45;

    /// <summary>The tallest the message may grow, in device-independent pixels, before it scrolls.</summary>
    public const double MaxMessageHeight = 160;

    public static NoticeSeverity Severity(NoticeKind kind) => kind switch
    {
        NoticeKind.Failure or NoticeKind.Refusal or NoticeKind.Validation => NoticeSeverity.Error,
        NoticeKind.Done => NoticeSeverity.Success,
        _ => NoticeSeverity.Info
    };

    /// <summary>Info looks as the bar always has; Success is quietly tinted; Error is tinted, with a heavier accent line.</summary>
    public static NoticeLook Look(NoticeSeverity severity) => severity switch
    {
        NoticeSeverity.Error => new NoticeLook("NoticeErrorBg", "NoticeErrorLine", "NoticeErrorFg", "NoticeErrorFg", new Thickness(4, 2, 0, 0)),
        NoticeSeverity.Success => new NoticeLook("NoticeSuccessBg", "NoticeSuccessLine", "NoticeSuccessFg", "NoticeSuccessFg", new Thickness(0, 2, 0, 0)),
        _ => new NoticeLook("S1", "Warn", "Fg", null, new Thickness(0, 2, 0, 0))
    };

    /// <summary>The word shown before the message, so an error is never told by colour alone. Empty when none.</summary>
    public static string Label(NoticeSeverity severity) => severity == NoticeSeverity.Error ? ErrorLabel : string.Empty;

    /// <summary>An error interrupts a screen reader; anything else waits its turn.</summary>
    public static AutomationLiveSetting LiveSetting(NoticeSeverity severity) =>
        severity == NoticeSeverity.Error ? AutomationLiveSetting.Assertive : AutomationLiveSetting.Polite;

    /// <summary>What a screen reader says: the label as well as the message.</summary>
    public static string Spoken(NoticeSeverity severity, string message) =>
        Label(severity) is { Length: > 0 } label ? $"{label}: {message}" : message;

    /// <summary>Only an error pulses, and only when Windows' "Show animations" is on. Each time it is shown, it pulses again.</summary>
    public static bool ShouldPulse(NoticeSeverity severity, bool windowsShowsAnimations) =>
        severity == NoticeSeverity.Error && windowsShowsAnimations;

    /// <summary>
    /// What Copy puts on the clipboard, as plain text: exactly what the notice shows, the app's
    /// version and when it was copied. Nothing else, so it carries nothing the notice did not show.
    /// </summary>
    public static string CopyText(NoticeSeverity severity, string message, string appVersion, DateTimeOffset at) =>
        string.Join(Environment.NewLine,
            Spoken(severity, message),
            string.Empty,
            $"StruggleBus Monitor {appVersion}",
            at.ToString("yyyy-MM-dd HH:mm:ss zzz", CultureInfo.InvariantCulture));
}
