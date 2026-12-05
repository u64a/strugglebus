using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>One of the removal script's eight local-removal sub-steps, as posted: its name and outcome, never its note.</summary>
public sealed record ReportLocalStep(string Detail, string Outcome);

/// <summary>The isolation check's counts; -1 means the check couldn't run.</summary>
public sealed record ReportIsolation(int Exec, int Info);

/// <summary>
/// A removal script's report, checked field by field (worker-host/docs/host-offboarding.md, "The report").
/// The unsaved-work summaries are already in the shape the bus takes, with the folder names left out.
/// </summary>
public sealed record HostRemovalReport(
    string Account, string Sid, bool HostReported, IReadOnlyList<JsonObject> Unsaved,
    IReadOnlyList<ReportLocalStep> LocalRemoval, IReadOnlyList<string> Leftovers, IReadOnlyList<string> Left,
    ReportIsolation? Isolation, string CredentialManager, DateTimeOffset WrittenAt, string Code);

/// <summary>
/// "Import the host's report…" (B-30, way A). The file is data: it is read bounded, checked strictly
/// against the format bootstrap.ps1 -Offboard writes, bound to this removal, and its confirmation code
/// worked out over its exact bytes. Nothing in it opens, runs or names anything: only the checked
/// fields are posted, and the rest is shown as plain text.
/// </summary>
internal static class HostReportLogic
{
    public const int MaxBytes = 1024 * 1024;
    public const int MaxFolders = 256;
    public const int MaxIds = 32;
    public const int MaxLeftovers = 32;

    /// <summary>The most unsaved-work summaries the bus records for one removal (offboarding.MAX_ITEMS).</summary>
    public const int MaxSummaries = 32;

    public static readonly TimeSpan MaxAge = TimeSpan.FromDays(7);

    /// <summary>How far ahead of this PC's clock the report's time may be, for a PC whose clock is a little fast.</summary>
    public static readonly TimeSpan Ahead = TimeSpan.FromMinutes(10);

    /// <summary>The report nests no deeper than its root, the unsaved list, a summary, and its unpushed ids.</summary>
    private const int Depth = 4;

    private const int MaxCount = 1_000_000;
    private const string HostReported = "host-reported";
    private const string AdminChecked = "admin-checked";
    private const string UnsavedStep = "unsaved-work";
    private const string OtherFinding = "refused:other";
    private const string HomeRoot = @"C:\ProgramData\strugglebus\host\";

    /// <summary>What the removal script's file-only check can find (bus offboarding.FINDINGS).</summary>
    public static readonly IReadOnlyList<string> Findings =
    [
        "in-sync", "differs", "no-remote-ref", "detached",
        "possibly-unsaved:no-git", "possibly-unsaved:git-file", "possibly-unsaved:head-unreadable",
        "possibly-unsaved:no-local-tip",
        "refused:folder-is-a-link", "refused:git-is-a-link", "refused:refs-is-a-link", "refused:a-link",
        "refused:too-big", "refused:too-many-refs", OtherFinding
    ];

    public const string HostCouldNotReport = "The host couldn't report; every folder was treated as possibly unsaved.";

    public const string AlreadyImported =
        "This removal already has the host's report, so another one can't be imported. Each removal takes one report.";

    public const string WayBHasNoReport = "A removal of a lost PC has no report from the PC: finish it without one.";

    public const string ImportedEarlier =
        "The host's report was imported into this record earlier. Finish with the confirmation code the removal script printed.";

    public static string AlreadyImportedWith(string code) =>
        $"This removal already has the host's report (confirmation code {code}), so another one can't be imported. Each removal takes one report.";

    public static string OtherCode(string code) =>
        $"This removal's report has confirmation code {code}. Finish with that code: the record can't be finished with another one.";

    public const string CaptionImport = "Import the host's removal report";

    private static readonly string[] RootKeys =
        ["v", "account", "sid", "home", "workers_root", "mode", "host_reported", "unsaved", "local_removal", "leftovers", "left", "isolation", "credential_manager", "written_at"];

    private static readonly string[] AdminKeys = ["folder", "source", "finding", "branch", "head"];
    private static readonly string[] UncheckedKeys = ["folder", "source", "unchecked"];
    private static readonly string[] HostKeys = ["folder", "source", "remote", "branch", "head", "unpushed_count", "unpushed", "uncommitted_count"];
    private static readonly string[] HostRequired = ["folder", "source", "unpushed_count", "unpushed", "uncommitted_count"];
    private static readonly string[] LocalKeys = ["detail", "outcome", "note"];
    private static readonly string[] IsolationKeys = ["exec", "info"];
    private static readonly string[] Outcomes = [HostRemovalLogic.Done, HostRemovalLogic.Failed, HostRemovalLogic.Skipped];

    private static readonly Regex Account = new("^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", RegexOptions.CultureInvariant);
    private static readonly Regex Sid = new("^S-1-[0-9]{1,13}(-[0-9]{1,10}){1,15}$", RegexOptions.CultureInvariant);
    private static readonly Regex FullPath = new(@"^[A-Za-z]:\\[^\\/:*?""<>|\x00-\x1f]+(\\[^\\/:*?""<>|\x00-\x1f]+)*\\?$", RegexOptions.CultureInvariant);
    private static readonly Regex Folder = new("^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$", RegexOptions.CultureInvariant);
    private static readonly Regex Remote = new("^https://[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*(:[0-9]{1,5})?/[A-Za-z0-9._~-]+(/[A-Za-z0-9._~-]+)*$", RegexOptions.CultureInvariant);
    private static readonly Regex Branch = new("^[A-Za-z0-9._/+-]{1,255}$", RegexOptions.CultureInvariant);
    private static readonly Regex Commit = new("^([0-9a-f]{40}|[0-9a-f]{64})$", RegexOptions.CultureInvariant);
    private static readonly Regex Plain = new("^[\\x20-\\x7e]*$", RegexOptions.CultureInvariant);
    private static readonly Regex Leftover = new("^[a-z][a-z0-9-]*(:[a-z0-9-]+)*$", RegexOptions.CultureInvariant);
    private static readonly Regex Stamp = new("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$", RegexOptions.CultureInvariant);
    private static readonly Regex Integer = new("^-?(0|[1-9][0-9]*)$", RegexOptions.CultureInvariant);
    private static readonly Regex Control = new("[\\p{Cc}\\p{Cf}\\u2028\\u2029]", RegexOptions.CultureInvariant);

    // ---- Reading ----------------------------------------------------------------------------

    /// <summary>The file's bytes, at most <see cref="MaxBytes"/>: its size is checked before anything is read, and no more than that is read.</summary>
    public static byte[] ReadFile(string path)
    {
        using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        if (stream.Length > MaxBytes) throw Refused(TooBig);
        var buffer = new byte[MaxBytes + 1];
        var total = 0;
        int read;
        while (total < buffer.Length && (read = stream.Read(buffer, total, buffer.Length - total)) > 0) total += read;
        return total > MaxBytes ? throw Refused(TooBig) : buffer[..total];
    }

    private const string TooBig = "it is bigger than 1 MB, and the removal script's reports are far smaller.";

    /// <summary>The confirmation code: the first 8 hex digits, in capitals, of the SHA-256 of the file's exact bytes.</summary>
    public static string Code(byte[] bytes) => Convert.ToHexString(SHA256.HashData(bytes))[..8];

    /// <summary>The report, checked whole: any problem refuses all of it, in plain words.</summary>
    public static HostRemovalReport Read(byte[] bytes)
    {
        if (bytes.Length > MaxBytes) throw Refused(TooBig);
        var body = WithoutBom(bytes);
        RequireUtf8(body);
        RequireUniqueKeys(body);
        using var document = JsonDocument.Parse(body, new JsonDocumentOptions { MaxDepth = Depth });
        return FromRoot(document.RootElement, Code(bytes));
    }

    private static ReadOnlyMemory<byte> WithoutBom(byte[] bytes) =>
        bytes.AsSpan().StartsWith((ReadOnlySpan<byte>)[0xEF, 0xBB, 0xBF]) ? bytes.AsMemory(3) : bytes.AsMemory();

    private static void RequireUtf8(ReadOnlyMemory<byte> body)
    {
        try
        {
            _ = new UTF8Encoding(false, true).GetCharCount(body.Span);
        }
        catch (DecoderFallbackException)
        {
            throw Refused("it isn't UTF-8 text.");
        }
    }

    /// <summary>One JSON object, read token by token first: no field named twice in any object, no comments, nothing after it.</summary>
    private static void RequireUniqueKeys(ReadOnlyMemory<byte> body)
    {
        var reader = new Utf8JsonReader(body.Span, new JsonReaderOptions { MaxDepth = Depth });
        var scopes = new Stack<HashSet<string>?>();
        try
        {
            while (reader.Read()) Note(ref reader, scopes);
        }
        catch (JsonException)
        {
            throw Refused("it isn't one well-formed JSON object of the report's shape.");
        }
    }

    private static void Note(ref Utf8JsonReader reader, Stack<HashSet<string>?> scopes)
    {
        switch (reader.TokenType)
        {
            case JsonTokenType.StartObject: scopes.Push(new HashSet<string>(StringComparer.Ordinal)); break;
            case JsonTokenType.StartArray: scopes.Push(null); break;
            case JsonTokenType.EndObject or JsonTokenType.EndArray: scopes.Pop(); break;
            case JsonTokenType.PropertyName when !scopes.Peek()!.Add(reader.GetString()!): throw Refused("it names one field twice.");
        }
    }

    private static HostRemovalReport FromRoot(JsonElement root, string code)
    {
        RequireKeys(root, RootKeys, RootKeys, "the report");
        if (Number(root, "v", 1, 1) != 1) throw Refused("it isn't version 1 of the report.");
        var account = Text(root, "account", Account, 64);
        RequireHome(root, account);
        Text(root, "workers_root", FullPath, 260);
        if (Text(root, "mode", Plain, 16) != HostRemovalLogic.Normal) throw Refused("it isn't from a normal removal (its mode isn't \"normal\").");
        return new HostRemovalReport(
            account, Text(root, "sid", Sid, 184), HostReportedOf(root), UnsavedOf(root), LocalOf(root), LeftoversOf(root), LeftOf(root),
            IsolationOf(root), Text(root, "credential_manager", Plain, 500), WrittenAtOf(root), code);
    }

    private static void RequireHome(JsonElement root, string account)
    {
        if (!string.Equals(Text(root, "home", Plain, 300), HomeRoot + account, StringComparison.OrdinalIgnoreCase))
            throw Refused($"its home isn't {HomeRoot}<account> for its own account.");
    }

    private static bool HostReportedOf(JsonElement root) => Text(root, "host_reported", Plain, 16) switch
    {
        "present" => true,
        "missing" => false,
        _ => throw Refused("its host_reported isn't present or missing.")
    };

    private static DateTimeOffset WrittenAtOf(JsonElement root) =>
        DateTimeOffset.TryParseExact(Text(root, "written_at", Stamp, 20), "yyyy-MM-dd'T'HH:mm:ss'Z'", CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out var at)
            ? at
            : throw Refused("its written_at isn't a real time.");

    // ---- Unsaved work -----------------------------------------------------------------------

    private static IReadOnlyList<JsonObject> UnsavedOf(JsonElement root)
    {
        var entries = List(root, "unsaved", MaxFolders).Select(Summary).ToList();
        if (entries.Count > MaxSummaries)
            throw Refused($"it lists {entries.Count} worker folders, and the bus records at most {MaxSummaries} unsaved-work summaries for one removal, so it couldn't all be posted.");
        return entries;
    }

    /// <summary>A summary as the bus takes it: one of the three shapes, without the folder's name.</summary>
    private static JsonObject Summary(JsonElement entry)
    {
        RequireObject(entry, "an unsaved-work entry");
        _ = Text(entry, "folder", Folder, 64);
        return Text(entry, "source", Plain, 16) switch
        {
            AdminChecked => AdminSummary(entry),
            HostReported when entry.TryGetProperty("unchecked", out _) => UncheckedSummary(entry),
            HostReported => HostSummary(entry),
            _ => throw Refused("an unsaved-work entry's source isn't host-reported or admin-checked.")
        };
    }

    private static JsonObject AdminSummary(JsonElement entry)
    {
        RequireKeys(entry, AdminKeys, ["folder", "source", "finding"], "an admin-checked entry");
        var finding = Text(entry, "finding", Plain, 64);
        var summary = new JsonObject { ["source"] = AdminChecked, ["finding"] = Findings.Contains(finding) ? finding : OtherFinding };
        AddBranchAndHead(summary, entry);
        return summary;
    }

    private static JsonObject UncheckedSummary(JsonElement entry)
    {
        RequireKeys(entry, UncheckedKeys, UncheckedKeys, "an unchecked entry");
        if (entry.GetProperty("unchecked").ValueKind != JsonValueKind.True) throw Refused("an unchecked entry's unchecked isn't true.");
        return new JsonObject { ["source"] = HostReported, ["unchecked"] = true };
    }

    private static JsonObject HostSummary(JsonElement entry)
    {
        RequireKeys(entry, HostKeys, HostRequired, "a host-reported entry");
        var summary = new JsonObject { ["source"] = HostReported };
        if (Given(entry, "remote")) AddRemote(summary, entry.GetProperty("remote"));
        AddBranchAndHead(summary, entry);
        var unpushed = List(entry, "unpushed", MaxIds).Select(id => Item(id, Commit, 64, NotACommit)).ToList();
        var count = Number(entry, "unpushed_count", 0, MaxCount);
        if (unpushed.Distinct(StringComparer.Ordinal).Count() != unpushed.Count) throw Refused("a summary lists one unpushed commit twice.");
        if (count < unpushed.Count) throw Refused("a summary's unpushed_count is less than the commits it lists.");
        summary["unpushed_count"] = count;
        summary["unpushed"] = new JsonArray(unpushed.Select(id => (JsonNode?)JsonValue.Create(id)).ToArray());
        summary["uncommitted_count"] = Number(entry, "uncommitted_count", 0, MaxCount);
        return summary;
    }

    /// <summary>An optional field the script wrote with a value: it writes "" for a remote, branch or head it doesn't know, and the bus takes those only left out.</summary>
    private static bool Given(JsonElement entry, string name) =>
        entry.TryGetProperty(name, out var value) && !(value.ValueKind == JsonValueKind.String && value.GetString()!.Length == 0);

    private const string NotACommit = "a commit id in it isn't 40 or 64 lower-case hex digits.";

    /// <summary>
    /// A remote in the bus's exact form is posted; any other text (a capital in the host, a
    /// trailing slash) is treated as not given and left out, so an older script's stray slash
    /// doesn't block the trail. Anything but text still refuses the file.
    /// </summary>
    private static void AddRemote(JsonObject summary, JsonElement remote)
    {
        if (remote.ValueKind != JsonValueKind.String) throw Refused("its remote isn't in the form the removal script writes.");
        if (TextFits(remote, Remote, 255)) summary["remote"] = remote.GetString();
    }

    private static void AddBranchAndHead(JsonObject summary, JsonElement entry)
    {
        if (Given(entry, "branch")) summary["branch"] = BranchOf(entry);
        if (Given(entry, "head")) summary["head"] = Text(entry, "head", Commit, 64);
    }

    /// <summary>A branch name by the bus's rules (git's ref-name rules, in a short set of plain characters).</summary>
    private static string BranchOf(JsonElement entry)
    {
        var branch = Text(entry, "branch", Branch, 255);
        return BranchFits(branch) ? branch : throw Refused("a branch name in it isn't one git allows.");
    }

    internal static bool BranchFits(string branch) =>
        EndsFit(branch) && !branch.Contains("..") && !branch.Contains("//") && branch.Split('/').All(PartFits);

    private static bool EndsFit(string branch) =>
        !(branch.StartsWith('-') || branch.StartsWith('/') || branch.EndsWith('/') || branch.EndsWith('.'));

    private static bool PartFits(string part) => !part.StartsWith('.') && !part.EndsWith(".lock", StringComparison.Ordinal);

    // ---- Local removal, leftovers, left, isolation ----------------------------------------------

    private static IReadOnlyList<ReportLocalStep> LocalOf(JsonElement root)
    {
        var steps = List(root, "local_removal", HostRemovalLogic.LocalRemoval.Count).Select(LocalStep).ToList();
        if (!steps.Select(step => step.Detail).SequenceEqual(HostRemovalLogic.LocalRemoval))
            throw Refused("its local_removal isn't the script's eight steps in their order.");
        return steps;
    }

    private static ReportLocalStep LocalStep(JsonElement entry)
    {
        RequireKeys(entry, LocalKeys, LocalKeys, "a local_removal entry");
        Text(entry, "note", Plain, 200);
        var outcome = Text(entry, "outcome", Plain, 16);
        return Outcomes.Contains(outcome)
            ? new ReportLocalStep(Text(entry, "detail", Plain, 32), outcome)
            : throw Refused("a local_removal outcome isn't done, failed or skipped.");
    }

    private static IReadOnlyList<string> LeftoversOf(JsonElement root) =>
        List(root, "leftovers", MaxLeftovers).Select(item => Item(item, Leftover, 128, "a leftover isn't one of the script's codes.")).ToList();

    private static IReadOnlyList<string> LeftOf(JsonElement root)
    {
        var codes = HostRemovalLogic.LeftChoices.Select(choice => choice.Code).ToList();
        var left = List(root, "left", codes.Count).Select(item => Item(item, Plain, 32, "")).ToList();
        if (!left.All(codes.Contains)) throw Refused("its left names something the removal can't leave.");
        return left.Distinct(StringComparer.Ordinal).Count() == left.Count ? left : throw Refused("its left names one thing twice.");
    }

    private static ReportIsolation? IsolationOf(JsonElement root)
    {
        var isolation = root.GetProperty("isolation");
        if (isolation.ValueKind == JsonValueKind.Null) return null;
        RequireObject(isolation, "isolation");
        RequireKeys(isolation, IsolationKeys, IsolationKeys, "isolation");
        return new ReportIsolation(Number(isolation, "exec", -1, MaxCount), Number(isolation, "info", -1, MaxCount));
    }

    // ---- Field checks -----------------------------------------------------------------------

    private static void RequireObject(JsonElement value, string what)
    {
        if (value.ValueKind != JsonValueKind.Object) throw Refused($"{what} isn't an object.");
    }

    /// <summary>Only the named fields, and every required one: a field this app doesn't know refuses the report.</summary>
    private static void RequireKeys(JsonElement value, IReadOnlyCollection<string> allowed, IReadOnlyCollection<string> required, string what)
    {
        RequireObject(value, what);
        var names = value.EnumerateObject().Select(field => field.Name).ToList();
        if (names.Any(name => !allowed.Contains(name))) throw Refused($"{what} holds a field this app doesn't know.");
        if (required.Any(name => !names.Contains(name))) throw Refused($"{what} is missing a field.");
    }

    private static string Text(JsonElement parent, string name, Regex form, int longest)
    {
        var value = parent.GetProperty(name);
        return Item(value, form, longest, $"its {name} isn't in the form the removal script writes.");
    }

    private static string Item(JsonElement value, Regex form, int longest, string why) =>
        TextFits(value, form, longest) ? value.GetString()! : throw Refused(why.Length > 0 ? why : "a value in it isn't text of the right form.");

    private static bool TextFits(JsonElement value, Regex form, int longest) =>
        value.ValueKind == JsonValueKind.String && value.GetString()! is var text && text.Length <= longest && form.IsMatch(text);

    /// <summary>A JSON integer in range: no fraction, no exponent, no quotes.</summary>
    private static int Number(JsonElement parent, string name, int least, int most)
    {
        var value = parent.GetProperty(name);
        return WholeNumber(value) is { } number && number >= least && number <= most
            ? number
            : throw Refused($"its {name} isn't a whole number from {least} to {most:N0}.");
    }

    private static int? WholeNumber(JsonElement value) =>
        value.ValueKind == JsonValueKind.Number && Integer.IsMatch(value.GetRawText()) && value.TryGetInt32(out var number) ? number : null;

    private static JsonElement.ArrayEnumerator List(JsonElement parent, string name, int most)
    {
        var value = parent.GetProperty(name);
        if (value.ValueKind != JsonValueKind.Array) throw Refused($"its {name} isn't a list.");
        return value.GetArrayLength() <= most ? value.EnumerateArray() : throw Refused($"its {name} holds more than {most} entries.");
    }

    private static InvalidOperationException Refused(string why) =>
        new($"This report can't be imported: {why} Nothing was posted.");

    // ---- Binding it to this removal ---------------------------------------------------------

    /// <summary>Why this report can't be this removal's, in plain words; null when it can.</summary>
    public static string? BindProblem(HostRemovalReport report, RemovalRecord record, DateTimeOffset now)
    {
        if (record.IsFinished) return HostRemovalLogic.RecordFinished;
        if (record.Mode != RemovalMode.Normal) return WayBHasNoReport;
        if (HostRemovalLogic.ReportImported(record)) return AlreadyImported;
        return AccountProblem(report, record) ?? TimeProblem(report, record, now);
    }

    private static string? AccountProblem(HostRemovalReport report, RemovalRecord record)
    {
        if (record.Account.Length == 0 || record.Sid.Length == 0) return NoAccountOnRecord;
        if (!string.Equals(record.Account, report.Account, StringComparison.OrdinalIgnoreCase))
            return $"This report is for account {Clean(report.Account, 64)}, but this removal recorded account {record.Account}. Nothing was posted.";
        return !string.Equals(record.Sid, report.Sid, StringComparison.OrdinalIgnoreCase)
            ? $"This report is for another Windows account (SID {Clean(report.Sid, 184)}) than this removal recorded ({record.Sid}). Nothing was posted."
            : null;
    }

    public const string NoAccountOnRecord =
        "This removal was started without the PC's account and SID, so no report can be tied to it. Start a new removal with the account and SID that bootstrap.ps1 -Offboard <account> -PlanOnly prints. Nothing was posted.";

    private static string? TimeProblem(HostRemovalReport report, RemovalRecord record, DateTimeOffset now)
    {
        if (record.StartedAt is not { } started)
            return "The bus's record of this removal doesn't say when it started, so the report can't be tied to it. Nothing was posted.";
        if (report.WrittenAt <= started)
            return "This report was written before this removal started, so it belongs to another one. Nothing was posted.";
        if (report.WrittenAt > now + Ahead) return "This report says it was written in the future. Check this PC's clock and the host PC's. Nothing was posted.";
        return now - report.WrittenAt > MaxAge
            ? "This report is more than 7 days old. Run the removal script again and import its new report. Nothing was posted."
            : null;
    }

    /// <summary>A code the owner already typed must be the file's: a copy whose bytes changed has another code.</summary>
    public static string? CodeProblem(string computed, string? typed) =>
        HostRemovalLogic.ConfirmationOf(typed) is { } entered && entered != computed
            ? $"This file's confirmation code is {computed}, not {entered} as entered. The file isn't the one the script wrote, or it was changed (even a copy that changed its line endings has another code). Nothing was posted."
            : null;

    // ---- What is posted ---------------------------------------------------------------------

    /// <summary>
    /// The steps the report posts, in order: one unsaved-work per folder (or one skipped with none),
    /// the eight local-removal sub-steps, then the leftovers check. No folder name and no note goes on the bus.
    /// </summary>
    public static IReadOnlyList<JsonObject> Bodies(HostRemovalReport report) =>
        UnsavedBodies(report).Concat(LocalBodies(report)).Append(LeftoversBody(report)).ToList();

    public static IReadOnlyList<JsonObject> UnsavedBodies(HostRemovalReport report) => report.Unsaved.Count == 0
        ? [HostRemovalLogic.StepBody(UnsavedStep, HostRemovalLogic.Skipped)]
        : report.Unsaved.Select(summary => HostRemovalLogic.StepBody(UnsavedStep, HostRemovalLogic.Done, (JsonObject)summary.DeepClone())).ToList();

    public static IReadOnlyList<JsonObject> LocalBodies(HostRemovalReport report) =>
        report.LocalRemoval.Select(step => new JsonObject { ["step"] = "local-removal", ["outcome"] = step.Outcome, ["detail"] = step.Detail }).ToList();

    public static JsonObject LeftoversBody(HostRemovalReport report) =>
        HostRemovalLogic.StepBody("leftovers-check", report.Leftovers.Count == 0 ? HostRemovalLogic.Done : HostRemovalLogic.Failed);

    /// <summary>What the record is finished with: the report's code and what it left, as the bus knows them.</summary>
    public static IReadOnlyList<string> LeftFor(HostRemovalReport report) =>
        HostRemovalLogic.LeftFor(RemovalMode.Normal, withReport: true, report.Left);

    // ---- What is shown ----------------------------------------------------------------------

    /// <summary>The question before Windows Hello: the code to compare, and what will be posted.</summary>
    public static string Review(HostRemovalReport report, RemovalRecord record) => string.Join("\n",
    [
        $"Import the removal report for {record.HostName}?",
        "",
        $"Confirmation code worked out from the file: {report.Code}",
        "Compare it with the code the removal script printed on the PC. If they differ, choose No: this isn't the file the script wrote.",
        "",
        $"Written {report.WrittenAt:yyyy-MM-dd HH:mm:ss} UTC for account {Clean(report.Account, 64)}.",
        "The app posts, in this order:",
        "  " + UnsavedLine(report),
        "  local-removal: " + string.Join(", ", report.LocalRemoval.Select(step => $"{step.Detail} {step.Outcome}")),
        "  leftovers-check: " + (report.Leftovers.Count == 0 ? "done, nothing left" : $"failed, {report.Leftovers.Count} found (shown here, not posted)"),
        $"Then it finishes the record with code {report.Code}, left: {LeftText(LeftFor(report))}."
    ]);

    private static string UnsavedLine(HostRemovalReport report) => report.Unsaved.Count == 0
        ? "unsaved-work: skipped, no worker folders"
        : $"unsaved-work: {report.Unsaved.Count} summar{(report.Unsaved.Count == 1 ? "y" : "ies")}, without folder names";

    private static string LeftText(IReadOnlyList<string> left) => left.Count == 0 ? "nothing" : string.Join(", ", left);

    public static string HelloPrompt(string host) => $"Post the removal report for {host}";

    /// <summary>The unsaved-work row's note once imported.</summary>
    public static string UnsavedNote(HostRemovalReport report) =>
        report.HostReported ? $"From the host's report: {UnsavedLine(report)}." : HostCouldNotReport;

    public static string LeftoversNote(HostRemovalReport report) =>
        report.Leftovers.Count == 0 ? string.Empty : "Leftovers: " + string.Join(", ", report.Leftovers.Select(item => Clean(item, 128))) + ".";

    /// <summary>The report's information for the record's page, never posted: isolation, Credential Manager, leftovers and the code used.</summary>
    public static string Info(HostRemovalReport report) => string.Join("\n",
    [
        $"Imported the host's report, confirmation code {report.Code} (written {report.WrittenAt:yyyy-MM-dd HH:mm:ss} UTC). Shown for information, not posted:",
        "Isolation check: " + IsolationText(report.Isolation),
        "Credential Manager: " + Clean(report.CredentialManager, 300),
        report.Leftovers.Count == 0 ? "Leftovers: none." : LeftoversNote(report)
    ]);

    private static string IsolationText(ReportIsolation? isolation) => isolation switch
    {
        null => "it didn't run (the removal stopped before the account step).",
        { Exec: < 0 } or { Info: < 0 } => $"it couldn't run (exec {Count(isolation.Exec)}, info {Count(isolation.Info)}).",
        _ => $"{FindingCount(isolation.Exec, "exec")}, {FindingCount(isolation.Info, "info")}."
    };

    private static string FindingCount(int count, string kind) => $"{count} {kind} finding{(count == 1 ? "" : "s")}";

    private static string Count(int count) => count < 0 ? "couldn't run" : count.ToString(CultureInfo.InvariantCulture);

    /// <summary>A value from the file as plain text: control and format characters taken out, and cut short when long.</summary>
    public static string Clean(string value, int longest)
    {
        var plain = Control.Replace(value, string.Empty);
        return plain.Length <= longest ? plain : plain[..longest] + "…";
    }
}
