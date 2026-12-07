using System.Globalization;

namespace StruggleBusMonitor;

/// <summary>One line of Admin, Bus status: what it is, and what the bus says, in words.</summary>
public sealed record BusStatusRow(string Label, string Value);

/// <summary>
/// What Admin, Bus status shows (B-140b). <see cref="Updates"/> is empty and
/// <see cref="UpdatesUnavailable"/> says why when the bus could not read its updater; on a bus
/// too old for the status route, <see cref="TooOld"/> says so and only the About rows are known.
/// </summary>
internal sealed record BusStatusView(
    IReadOnlyList<BusStatusRow> About,
    IReadOnlyList<BusStatusRow> Updates,
    string? UpdatesUnavailable,
    string? TooOld,
    bool ShowsAccess);

/// <summary>
/// Turns the bus's status into rows of plain text. The bus sends only versions, times, numbers
/// and short codes; every word on the screen comes from here, and a code this app does not know
/// is shown as itself.
/// </summary>
internal static class BusStatusLogic
{
    public const string Version = "Version";
    public const string RunningSince = "Running since";
    public const string Schema = "Database schema";
    public const string Access = "Access";
    public const string Automatic = "Automatic updates";
    public const string LastCheck = "Last check";
    public const string NewerVersion = "Newer version";
    public const string InProgress = "Update in progress";
    public const string Window = "Update window";

    private static readonly Dictionary<string, string> Unavailable = new()
    {
        ["updater-unreachable"] = "the service didn't answer",
        ["not-self-updating"] = "this bus doesn't update itself",
        ["timeout"] = "the service took too long to answer"
    };

    private static readonly Dictionary<string, string> CheckResults = new()
    {
        ["up-to-date"] = "Up to date",
        ["update-available"] = "A newer version is available",
        ["blocked"] = "A newer version is held back",
        ["incomplete"] = "Couldn't finish",
        ["updated"] = "Updated",
        ["off"] = "Updates are off",
        ["source-unreachable"] = "Couldn't reach the release source",
        ["release-refused"] = "The release was refused",
        ["install-failed"] = "Install failed",
        ["check-failed"] = "Check failed",
        ["unknown"] = "Result not known"
    };

    private static readonly Dictionary<string, string> Actions = new()
    {
        ["check"] = "Checking for a new version",
        ["prepare"] = "Preparing an update",
        ["install"] = "Installing an update"
    };

    private static readonly Dictionary<string, string> Phases = new()
    {
        ["accepted"] = "waiting to start",
        ["running"] = "running",
        ["succeeded"] = "finished",
        ["failed"] = "failed",
        ["interrupted"] = "interrupted"
    };

    private static readonly Dictionary<string, string> Days = new() { ["daily"] = "Every day" };

    /// <summary>The screen for a bus that answered the status route.</summary>
    public static BusStatusView View(BusStatus status, DateTimeOffset now, TimeZoneInfo zone) => new(
        About(status, now, zone),
        status.Updates is { } updates ? Updates(updates, zone) : [],
        status.Updates is null ? UpdatesUnavailableText(status.UpdatesUnavailable) : null,
        null,
        true);

    /// <summary>
    /// The screen for a bus older than 0.2.90: the version and start its log gives, and one line
    /// saying what full status needs. <paramref name="log"/> is null when the log could not be read.
    /// </summary>
    public static BusStatusView OlderBus(BusVersion bus, BusLog? log, DateTimeOffset now, TimeZoneInfo zone) => new(
        [new(Version, log is { Version.Length: > 0 } ? log.Version : bus.ToString()), new(RunningSince, Running(log?.StartedAt, now, zone))],
        [],
        null,
        TooOld(bus),
        false);

    /// <summary>"Full status needs bus 0.2.90 or later. This bus is 0.2.89."; null when the bus is new enough or its version is unknown.</summary>
    public static string? TooOld(BusVersion? bus) => BusFeatures.TooOld(bus, BusFeatures.BusStatus);

    public static IReadOnlyList<BusStatusRow> About(BusStatus status, DateTimeOffset now, TimeZoneInfo zone) =>
    [
        new(Version, VersionText(status.Version, status.ReleaseId)),
        new(RunningSince, Running(status.StartedAt, now, zone)),
        new(Schema, status.Schema.ToString(CultureInfo.InvariantCulture)),
        new(Access, AccessText(status.Access))
    ];

    public static IReadOnlyList<BusStatusRow> Updates(BusStatusUpdates updates, TimeZoneInfo zone) =>
    [
        new(Automatic, updates.Automatic ? "On" : "Off"),
        new(LastCheck, LastCheckText(updates.LastCheckAt, updates.LastCheckResult, zone)),
        new(NewerVersion, updates.AvailableVersion ?? "None"),
        new(InProgress, OperationText(updates.Operation, zone)),
        new(Window, WindowText(updates.Window))
    ];

    /// <summary>"0.2.90", with the release after it when the bus was installed from a release named otherwise.</summary>
    public static string VersionText(string version, string releaseId) =>
        releaseId.Length == 0 || releaseId == version ? version : $"{version} (release {releaseId})";

    public static string AccessText(string access) => access switch
    {
        "available" => "Open",
        "frozen" => "Frozen",
        _ => access
    };

    /// <summary>"8 Dec 2026 at 19:00, for 3 days 4 hours"; "Not known" when the bus did not say.</summary>
    public static string Running(DateTimeOffset? startedAt, DateTimeOffset now, TimeZoneInfo zone) =>
        startedAt is { } started ? $"{When(started, zone)}, for {Duration(now - started)}" : "Not known";

    /// <summary>A local date and time: "8 Dec 2026 at 19:00".</summary>
    public static string When(DateTimeOffset moment, TimeZoneInfo zone) =>
        TimeZoneInfo.ConvertTime(moment, zone).ToString("d MMM yyyy 'at' HH:mm", CultureInfo.InvariantCulture);

    /// <summary>"3 days 4 hours", "2 hours 5 minutes", "1 minute", "less than a minute": the two largest units.</summary>
    public static string Duration(TimeSpan span)
    {
        if (span.TotalMinutes < 1) return "less than a minute";
        if (span.TotalHours < 1) return Count(span.Minutes, "minute");
        if (span.TotalDays < 1) return Pair(Count(span.Hours, "hour"), span.Minutes, "minute");
        return Pair(Count(span.Days, "day"), span.Hours, "hour");
    }

    private static string Pair(string first, int second, string unit) => second == 0 ? first : $"{first} {Count(second, unit)}";

    private static string Count(int count, string unit) => $"{count} {unit}{(count == 1 ? "" : "s")}";

    /// <summary>"8 Dec 2026 at 12:00: Up to date"; "Never" when the updater has not checked.</summary>
    public static string LastCheckText(DateTimeOffset? at, string? result, TimeZoneInfo zone)
    {
        var words = result is null ? null : Word(CheckResults, result);
        if (at is not { } checkedAt) return words ?? "Never";
        return words is null ? When(checkedAt, zone) : $"{When(checkedAt, zone)}: {words}";
    }

    /// <summary>"Installing an update: running"; "None" when the updater is doing nothing.</summary>
    public static string OperationText(BusStatusOperation? operation, TimeZoneInfo zone)
    {
        if (operation is null) return "None";
        var text = $"{Word(Actions, operation.Action)}: {Word(Phases, operation.Phase)}";
        return operation.FinishedAt is { } finished ? $"{text}, {When(finished, zone)}" : text;
    }

    /// <summary>"Every day from 02:00, Australia/Brisbane time"; "Not set" when the bus has no window.</summary>
    public static string WindowText(BusStatusWindow? window)
    {
        if (window is null) return "Not set";
        var days = window.Days.Count == 0 ? "No days" : string.Join(", ", window.Days.Select(day => Word(Days, day)));
        return $"{days} from {window.Start}, {window.Timezone} time";
    }

    /// <summary>The one line shown instead of the Updates rows when the bus could not read its updater.</summary>
    public static string UpdatesUnavailableText(string? code) =>
        $"The bus couldn't read its update service right now ({(code is null ? "no reason given" : Word(Unavailable, code))}).";

    /// <summary>When the status was last read: "Read at 07:52:18".</summary>
    public static string ReadAt(DateTimeOffset at, TimeZoneInfo zone) =>
        "Read at " + TimeZoneInfo.ConvertTime(at, zone).ToString("HH:mm:ss", CultureInfo.InvariantCulture);

    private static string Word(Dictionary<string, string> words, string code) => words.TryGetValue(code, out var word) ? word : code;
}
