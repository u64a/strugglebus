using System.Windows;
using System.Windows.Automation;

namespace StruggleBusMonitor.Tests;

public class NoticeLogicTests
{
    [Theory]
    [InlineData(NoticeKind.Failure, NoticeSeverity.Error)]
    [InlineData(NoticeKind.Refusal, NoticeSeverity.Error)]
    [InlineData(NoticeKind.Validation, NoticeSeverity.Error)]
    [InlineData(NoticeKind.Done, NoticeSeverity.Success)]
    [InlineData(NoticeKind.Information, NoticeSeverity.Info)]
    public void EachKindOfMessageHasItsSeverity(NoticeKind kind, NoticeSeverity expected) =>
        Assert.Equal(expected, NoticeLogic.Severity(kind));

    [Fact]
    public void InfoLooksAsTheBarAlwaysHas()
    {
        var look = NoticeLogic.Look(NoticeSeverity.Info);

        Assert.Equal(("S1", "Warn", "Fg"), (look.Background, look.Line, look.Text));
        Assert.Null(look.ButtonText);
        Assert.Equal(new Thickness(0, 2, 0, 0), look.LineThickness);
    }

    [Fact]
    public void AnErrorHasAHeavierAccentLineThanAnythingElse()
    {
        var error = NoticeLogic.Look(NoticeSeverity.Error).LineThickness;

        Assert.True(error.Left > NoticeLogic.Look(NoticeSeverity.Info).LineThickness.Left);
        Assert.True(error.Left > NoticeLogic.Look(NoticeSeverity.Success).LineThickness.Left);
    }

    [Fact]
    public void EveryThemeDefinesEveryNoticeColourAndItsTextIsReadable()
    {
        foreach (var theme in Themes.All)
        {
            var colors = Themes.Derive(theme);
            foreach (var severity in Enum.GetValues<NoticeSeverity>())
            {
                var look = NoticeLogic.Look(severity);
                Assert.True(colors.ContainsKey(look.Background) && colors.ContainsKey(look.Line), $"{theme.Id}: {severity}");
                Assert.True(Themes.Contrast(colors[look.Text], colors[look.Background]) >= 4.5, $"{theme.Id}: {severity} text");
                if (look.ButtonText is { } buttons)
                    Assert.True(Themes.Contrast(colors[buttons], colors[look.Background]) >= 4.5, $"{theme.Id}: {severity} buttons");
            }
        }
    }

    [Fact]
    public void AnErrorsBackgroundDiffersFromTheOrdinaryBarInEveryTheme()
    {
        foreach (var theme in Themes.All)
        {
            var colors = Themes.Derive(theme);
            Assert.NotEqual(colors["S1"], colors["NoticeErrorBg"]);
            Assert.NotEqual(colors["NoticeSuccessBg"], colors["NoticeErrorBg"]);
            Assert.Equal(Themes.Parse(theme.Bad), colors["NoticeErrorLine"]);
            Assert.Equal(Themes.Parse(theme.Ok), colors["NoticeSuccessLine"]);
        }
    }

    [Fact]
    public void OnlyAnErrorIsLabelledAndTheLabelIsSpoken()
    {
        Assert.Equal("Error", NoticeLogic.Label(NoticeSeverity.Error));
        Assert.Equal(string.Empty, NoticeLogic.Label(NoticeSeverity.Info));
        Assert.Equal(string.Empty, NoticeLogic.Label(NoticeSeverity.Success));
        Assert.Equal("Error: It failed.", NoticeLogic.Spoken(NoticeSeverity.Error, "It failed."));
        Assert.Equal("It worked.", NoticeLogic.Spoken(NoticeSeverity.Success, "It worked."));
    }

    [Theory]
    [InlineData(NoticeSeverity.Error, AutomationLiveSetting.Assertive)]
    [InlineData(NoticeSeverity.Success, AutomationLiveSetting.Polite)]
    [InlineData(NoticeSeverity.Info, AutomationLiveSetting.Polite)]
    public void AnErrorIsAnnouncedAsAnAlertAndTheRestPolitely(NoticeSeverity severity, AutomationLiveSetting expected) =>
        Assert.Equal(expected, NoticeLogic.LiveSetting(severity));

    [Theory]
    [InlineData(NoticeSeverity.Error, true, true)]
    [InlineData(NoticeSeverity.Error, false, false)]
    [InlineData(NoticeSeverity.Success, true, false)]
    [InlineData(NoticeSeverity.Info, true, false)]
    public void OnlyAnErrorPulsesAndOnlyWhenWindowsShowsAnimations(NoticeSeverity severity, bool animations, bool expected) =>
        Assert.Equal(expected, NoticeLogic.ShouldPulse(severity, animations));

    [Fact]
    public void ThePulseIsOneShortFade()
    {
        Assert.InRange(NoticeLogic.PulseLength.TotalMilliseconds, 400, 600);
        Assert.InRange(NoticeLogic.PulseStrength, 0.1, 1.0);
    }

    [Fact]
    public void CopyGivesTheWholeMessageTheVersionAndTheTimeAsPlainText()
    {
        var at = new DateTimeOffset(2026, 12, 1, 8, 7, 22, TimeSpan.FromHours(13));
        var message = "No key was made. ssh-keygen said: example failure\nsecond line";

        var text = NoticeLogic.CopyText(NoticeSeverity.Error, message, "1.2.3", at);

        Assert.Equal(string.Join(Environment.NewLine,
            "Error: " + message,
            "",
            "StruggleBus Monitor 1.2.3",
            "2026-12-01 08:07:22 +13:00"), text);
    }

    [Fact]
    public void CopyOfAnInfoNoticeHasNoLabel() =>
        Assert.StartsWith("Saved." + Environment.NewLine,
            NoticeLogic.CopyText(NoticeSeverity.Info, "Saved.", "1.2.3", DateTimeOffset.UnixEpoch));
}
