using System.Security.Cryptography;

namespace StruggleBusMonitor.Tests;

/// <summary>Admin, Bus status (B-140b): the contract samples from PR 327 and the words the screen shows.</summary>
public class BusStatusTests
{
    private static readonly TimeZoneInfo Brisbane = TimeZoneInfo.CreateCustomTimeZone("Test/Brisbane", TimeSpan.FromHours(10), "Brisbane", "Brisbane");
    private static readonly DateTimeOffset Now = new(2026, 12, 11, 13, 0, 0, TimeSpan.Zero);

    private static string Sample(string name) => File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "BusStatus", name));

    [Theory]
    [InlineData("sample.json", "29acf29f01769e63ff8debe2fc6a5a946a0581253d53c7341f484a8fc22ebe7c")]
    [InlineData("sample-updates-null.json", "d0da7a1c3aa4fc766b51ca08a19904cc912bf49bb88bf0962ab93747d34bb263")]
    public void TheSamplesAreTheContractsByteForByte(string name, string sha256)
    {
        var bytes = File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "BusStatus", name));

        Assert.Equal(sha256, Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant());
    }

    [Fact]
    public void TheFullSampleParses()
    {
        var status = BusApi.ParseBusStatus(Sample("sample.json"));

        Assert.Equal(("0.2.90", "0.2.90", 28, "available"), (status.Version, status.ReleaseId, status.Schema, status.Access));
        Assert.Equal(new DateTimeOffset(2026, 12, 8, 9, 0, 0, TimeSpan.Zero), status.StartedAt);
        Assert.Null(status.UpdatesUnavailable);
        var updates = Assert.IsType<BusStatusUpdates>(status.Updates);
        Assert.Equal((true, "idle", "up-to-date"), (updates.Automatic, updates.State, updates.LastCheckResult));
        Assert.Equal(new DateTimeOffset(2026, 12, 8, 2, 0, 0, TimeSpan.Zero), updates.LastCheckAt);
        Assert.Null(updates.AvailableVersion);
        Assert.Null(updates.Operation);
        Assert.Equal(["daily"], updates.Window!.Days);
        Assert.Equal(("02:00", "Australia/Brisbane"), (updates.Window.Start, updates.Window.Timezone));
    }

    [Fact]
    public void TheNullUpdatesSampleParses()
    {
        var status = BusApi.ParseBusStatus(Sample("sample-updates-null.json"));

        Assert.Null(status.Updates);
        Assert.Equal("updater-unreachable", status.UpdatesUnavailable);
    }

    [Fact]
    public void AnUnknownFieldIsIgnored()
    {
        var json = Sample("sample.json").Replace("\"schema\":28,", "\"schema\":28,\"weather\":\"fine\",");

        Assert.Equal(28, BusApi.ParseBusStatus(json).Schema);
    }

    [Theory]
    [InlineData("\"schema\":28,")]
    [InlineData("\"started_at\":\"2026-12-08T09:00:00Z\",")]
    [InlineData("\"updates_unavailable\":null")]
    public void AMissingFieldIsAnError(string field)
    {
        var json = Sample("sample.json").Replace(field, string.Empty).Replace(",}", "}");

        var error = Assert.Throws<InvalidOperationException>(() => BusApi.ParseBusStatus(json));
        Assert.StartsWith("The bus's status could not be read", error.Message);
    }

    [Fact]
    public void ANullWhereTheContractNeedsAValueIsAnError()
    {
        Assert.Throws<InvalidOperationException>(() => BusApi.ParseBusStatus(Sample("sample.json").Replace("\"release_id\":\"0.2.90\"", "\"release_id\":null")));
        Assert.Equal("Bus returned an empty response.", Assert.Throws<InvalidOperationException>(() => BusApi.ParseBusStatus("null")).Message);
    }

    [Fact]
    public async Task TheStatusIsAGetOnTheAdminRoute()
    {
        var harness = new BusHarness();
        var api = harness.Enrolled();
        harness.Bus.Json(Sample("sample.json"));

        var status = await api.GetBusStatusAsync(CancellationToken.None);

        Assert.Equal("0.2.90", status.Version);
        Assert.Equal("GET", harness.Bus.Requests[0].Method);
        Assert.Equal("/api/mobile/admin/bus-status", harness.Bus.Requests[0].PathAndQuery);
    }

    [Fact]
    public void EveryRowOfTheFullSampleIsInWords()
    {
        var view = BusStatusLogic.View(BusApi.ParseBusStatus(Sample("sample.json")), Now, Brisbane);

        Assert.Equal(
            [
                new("Version", "0.2.90"),
                new("Running since", "8 Dec 2026 at 19:00, for 3 days 4 hours"),
                new("Database schema", "28"),
                new("Access", "Open")
            ],
            view.About);
        Assert.Equal(
            [
                new("Automatic updates", "On"),
                new("Last check", "8 Dec 2026 at 12:00: Up to date"),
                new("Newer version", "None"),
                new("Update in progress", "None"),
                new("Update window", "Every day from 02:00, Australia/Brisbane time")
            ],
            view.Updates);
        Assert.Null(view.UpdatesUnavailable);
        Assert.Null(view.TooOld);
        Assert.True(view.ShowsAccess);
    }

    [Fact]
    public void ABusMidUpdateSaysWhatItIsDoing()
    {
        var updates = new BusStatusUpdates(false, "installing", null, "check-failed", "0.2.91",
            new BusStatusOperation("install", "accepted", null), new BusStatusWindow(["mon", "thu"], "03:30", "UTC"));

        Assert.Equal(
            [
                new("Automatic updates", "Off"),
                new("Last check", "Check failed"),
                new("Newer version", "0.2.91"),
                new("Update in progress", "Installing an update: waiting to start"),
                new("Update window", "mon, thu from 03:30, UTC time")
            ],
            BusStatusLogic.Updates(updates, Brisbane));
    }

    [Fact]
    public void TheOtherWordsAreChosenFromTheCodes()
    {
        Assert.Equal("0.2.90 (release 0.2.90-hotfix)", BusStatusLogic.VersionText("0.2.90", "0.2.90-hotfix"));
        Assert.Equal("0.2.90", BusStatusLogic.VersionText("0.2.90", ""));
        Assert.Equal(["Open", "Frozen", "sealed"], new[] { "available", "frozen", "sealed" }.Select(BusStatusLogic.AccessText));
        Assert.Equal("Not known", BusStatusLogic.Running(null, Now, Brisbane));
        Assert.Equal("Never", BusStatusLogic.LastCheckText(null, null, Brisbane));
        Assert.Equal("8 Dec 2026 at 12:00", BusStatusLogic.LastCheckText(Now.AddDays(-3).AddHours(-11), null, Brisbane));
        Assert.Equal("8 Dec 2026 at 12:00: brand-new-result", BusStatusLogic.LastCheckText(Now.AddDays(-3).AddHours(-11), "brand-new-result", Brisbane));
        Assert.Equal("Checking for a new version: finished, 11 Dec 2026 at 23:00", BusStatusLogic.OperationText(new("check", "succeeded", Now), Brisbane));
        Assert.Equal("Preparing an update: running", BusStatusLogic.OperationText(new("prepare", "running", null), Brisbane));
        Assert.Equal("rollback: paused", BusStatusLogic.OperationText(new("rollback", "paused", null), Brisbane));
        Assert.Equal("Not set", BusStatusLogic.WindowText(null));
        Assert.Equal("No days from 02:00, UTC time", BusStatusLogic.WindowText(new([], "02:00", "UTC")));
        Assert.Equal("Read at 23:00:00", BusStatusLogic.ReadAt(Now, Brisbane));
    }

    [Theory]
    [InlineData(0, "less than a minute")]
    [InlineData(1, "1 minute")]
    [InlineData(59, "59 minutes")]
    [InlineData(60, "1 hour")]
    [InlineData(125, "2 hours 5 minutes")]
    [InlineData(1440, "1 day")]
    [InlineData(4560, "3 days 4 hours")]
    public void HowLongTheBusHasRunTakesTheTwoLargestUnits(int minutes, string words) =>
        Assert.Equal(words, BusStatusLogic.Duration(TimeSpan.FromMinutes(minutes)));

    [Theory]
    [InlineData("updater-unreachable", "the service didn't answer")]
    [InlineData("not-self-updating", "this bus doesn't update itself")]
    [InlineData("timeout", "the service took too long to answer")]
    [InlineData("disk-on-fire", "disk-on-fire")]
    [InlineData(null, "no reason given")]
    public void WhenTheUpdaterCannotBeReadOneLineSaysWhy(string? code, string words) =>
        Assert.Equal($"The bus couldn't read its update service right now ({words}).", BusStatusLogic.UpdatesUnavailableText(code));

    [Fact]
    public void TheNullUpdatesSampleShowsOneLineInsteadOfTheRows()
    {
        var view = BusStatusLogic.View(BusApi.ParseBusStatus(Sample("sample-updates-null.json")), Now, Brisbane);

        Assert.Empty(view.Updates);
        Assert.Equal("The bus couldn't read its update service right now (the service didn't answer).", view.UpdatesUnavailable);
        Assert.Equal(4, view.About.Count);
    }

    [Theory]
    [InlineData("0.2.89", "Full status needs bus 0.2.90 or later. This bus is 0.2.89.")]
    [InlineData("0.1.200", "Full status needs bus 0.2.90 or later. This bus is 0.1.200.")]
    [InlineData("0.2.90", null)]
    [InlineData("0.2.91", null)]
    [InlineData("1.0.0", null)]
    [InlineData(null, null)]
    public void FullStatusNeedsBus0290(string? bus, string? line) =>
        Assert.Equal(line, BusStatusLogic.TooOld(BusVersion.Parse(bus)));

    [Fact]
    public void AnOlderBusShowsWhatItsLogSays()
    {
        var log = new BusLog("0.2.89", Now.AddHours(-26), []);

        var view = BusStatusLogic.OlderBus(new(0, 2, 89), log, Now, Brisbane);

        Assert.Equal([new("Version", "0.2.89"), new("Running since", "10 Dec 2026 at 21:00, for 1 day 2 hours")], view.About);
        Assert.Empty(view.Updates);
        Assert.Null(view.UpdatesUnavailable);
        Assert.Equal("Full status needs bus 0.2.90 or later. This bus is 0.2.89.", view.TooOld);
        Assert.False(view.ShowsAccess);
        Assert.Equal([new("Version", "0.2.88"), new("Running since", "Not known")], BusStatusLogic.OlderBus(new(0, 2, 88), null, Now, Brisbane).About);
    }
}
