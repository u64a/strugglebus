using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Media.Animation;
using System.Windows.Threading;

namespace StruggleBusMonitor;

/// <summary>
/// The notice bar: non-modal errors and status at the bottom of the window. What each notice looks
/// like, how it is announced, whether it pulses and what Copy copies are decided in <see cref="NoticeLogic"/>.
/// </summary>
public partial class MainWindow
{
    private Action? _noticeAction;
    private NoticeSeverity _noticeSeverity;
    private int _noticeCopies;

    /// <summary>How many times the bar has pulsed. For tests.</summary>
    internal int NoticePulses { get; private set; }

    internal NoticeSeverity NoticeSeverityShown => _noticeSeverity;

    /// <summary>
    /// Shows <paramref name="message"/> in the notice bar. <paramref name="kind"/> says what it
    /// reports, which sets its severity. Showing the same error again pulses the bar again.
    /// </summary>
    internal void ShowNotice(NoticeKind kind, string message, string? actionLabel = null, Action? action = null)
    {
        var severity = NoticeLogic.Severity(kind);
        _noticeSeverity = severity;
        NoticeText.Text = message;
        _noticeAction = action;
        NoticeActionButton.Content = actionLabel;
        NoticeActionButton.Visibility = VisibleWhen(action is not null);
        ResetNoticeCopy();
        ApplyNoticeLook(severity);
        NoticeScroll.ScrollToTop();
        NoticeBar.Visibility = Visibility.Visible;
        AnnounceNotice(severity, message);
        PulseNotice(severity);
    }

    private void ApplyNoticeLook(NoticeSeverity severity)
    {
        var look = NoticeLogic.Look(severity);
        NoticeBar.SetResourceReference(Border.BackgroundProperty, look.Background);
        NoticeBar.SetResourceReference(Border.BorderBrushProperty, look.Line);
        NoticeBar.BorderThickness = look.LineThickness;
        NoticeText.SetResourceReference(TextElement.ForegroundProperty, look.Text);
        NoticeLabel.SetResourceReference(TextElement.ForegroundProperty, look.Text);
        foreach (var button in new[] { NoticeDismissButton, NoticeCopyButton, NoticeActionButton })
        {
            if (look.ButtonText is { } key) button.SetResourceReference(TextElement.ForegroundProperty, key);
            else button.ClearValue(TextElement.ForegroundProperty);
        }
        var label = NoticeLogic.Label(severity);
        NoticeLabel.Text = label;
        NoticeLabel.Visibility = VisibleWhen(label.Length > 0);
        NoticeErrorIcon.Visibility = VisibleWhen(severity == NoticeSeverity.Error);
        NoticeSuccessIcon.Visibility = VisibleWhen(severity == NoticeSeverity.Success);
    }

    /// <summary>A screen reader hears an error at once and anything else when it is next free.</summary>
    private void AnnounceNotice(NoticeSeverity severity, string message)
    {
        AutomationProperties.SetLiveSetting(NoticeText, NoticeLogic.LiveSetting(severity));
        AutomationProperties.SetName(NoticeText, NoticeLogic.Spoken(severity, message));
        // After layout, so the bar is in the automation tree when the change is raised.
        Dispatcher.BeginInvoke(DispatcherPriority.Background, () =>
            UIElementAutomationPeer.CreatePeerForElement(NoticeText).RaiseAutomationEvent(AutomationEvents.LiveRegionChanged));
    }

    /// <summary>One fade of the error colour over the bar, never looping, and none when Windows' animations are off.</summary>
    private void PulseNotice(NoticeSeverity severity)
    {
        if (!NoticeLogic.ShouldPulse(severity, _platform.ShowsAnimations))
        {
            NoticePulse.BeginAnimation(OpacityProperty, null);
            return;
        }
        NoticePulse.BeginAnimation(OpacityProperty, new DoubleAnimation(NoticeLogic.PulseStrength, 0, NoticeLogic.PulseLength));
        NoticePulses++;
    }

    private void HideNotice()
    {
        NoticeBar.Visibility = Visibility.Collapsed;
        _noticeAction = null;
    }

    internal void NoticeDismiss_Click(object sender, RoutedEventArgs e) => HideNotice();

    private void NoticeAction_Click(object sender, RoutedEventArgs e)
    {
        var action = _noticeAction;
        HideNotice();
        action?.Invoke();
    }

    /// <summary>Copies what the notice shows, with the app's version and the time, then says "Copied" for a moment.</summary>
    internal async void NoticeCopy_Click(object sender, RoutedEventArgs e)
    {
        var text = NoticeLogic.CopyText(_noticeSeverity, NoticeText.Text, _platform.CurrentVersion, DateTimeOffset.Now);
        var copy = ++_noticeCopies;
        try
        {
            _platform.SetClipboardText(text);
            NoticeCopyButton.Content = NoticeLogic.CopiedLabel;
        }
        // Said on the button: a notice about the clipboard would replace the one being copied.
        catch (COMException) { NoticeCopyButton.Content = NoticeLogic.ClipboardBusyLabel; }
        await _platform.Delay(NoticeLogic.CopiedFor);
        if (copy == _noticeCopies) ResetNoticeCopy();
    }

    private void ResetNoticeCopy()
    {
        _noticeCopies++;
        NoticeCopyButton.Content = NoticeLogic.CopyLabel;
    }
}
