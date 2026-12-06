using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>Way A, the PC is here (<c>normal</c>), or way B, the PC is lost or can't be trusted (<c>lost</c>).</summary>
public enum RemovalMode { Normal, Lost }

/// <summary>How a step is carried out: by the App, by the owner's tick, by the signed offboard command, or from the host's report.</summary>
public enum RemovalWork { Fleet, Drain, Offboard, BusRevoke, DeviceRevoke, OwnerTick, CaTick, OutsideTick, Report }

/// <summary>Where a step stands on the checklist.</summary>
public enum RemovalState { ToDo, Waiting, Done, Failed, Skipped }

/// <summary>One step of a host's removal, in the design's order (worker-host/docs/host-offboarding.md, §3 to §5).</summary>
public sealed record RemovalStep(string Code, string Title, RemovalWork Work, string Who, string Proof, bool WayAOnly);

/// <summary>How a record was finished: the confirmation code sent and what the removal left in place.</summary>
public sealed record RemovalFinish(string Confirmation, IReadOnlyList<string> Left);

/// <summary>
/// A removal record as the App knows it: what was recorded when it started, the last outcome of
/// each step and, once finished, how. Rebuilt from the bus's trail when a record is reopened.
/// </summary>
public sealed record RemovalRecord(
    string Id, string HostName, string Spn, RemovalMode Mode, IReadOnlyList<string> AgentIds,
    IReadOnlyDictionary<string, string> Outcomes, RemovalFinish? Finished)
{
    public bool IsFinished => Finished is not null;

    /// <summary>The host's Windows account and SID as recorded at the start; empty when the record has none.</summary>
    public string Account { get; init; } = string.Empty;

    public string Sid { get; init; } = string.Empty;

    /// <summary>When the bus recorded the start; null when the trail doesn't say.</summary>
    public DateTimeOffset? StartedAt { get; init; }
}

/// <summary>One of a host's records, as the bus lists them.</summary>
public sealed record RemovalListed(string Id, RemovalMode Mode, string StartedAt, string FinishedAt)
{
    public bool IsFinished => FinishedAt.Length > 0;
    public string Label => HostRemovalLogic.ListedLabel(this);
}

/// <summary>What the owner entered from the CA script's report for <c>ca-revoked</c>.</summary>
public sealed record CaReport(string Serials, string Backup, bool ProvisionerAbsent, bool TokenMintRefused, bool HealthOk);

/// <summary>
/// The decisions behind "Remove this host…": the checklist for each way, the exact event bodies
/// the bus's offboarding routes accept (bus offboarding.py), the finish, and the record rebuilt
/// from its trail. No credential and no free text ever goes into a body: every value is a code,
/// a checked name, a number or a yes/no.
/// </summary>
internal static class HostRemovalLogic
{
    public const string Normal = "normal";
    public const string Lost = "lost";
    public const string Done = "done";
    public const string Failed = "failed";
    public const string Skipped = "skipped";

    /// <summary>The fixed code for a finish without the host's report: a lost PC, or a removal script that never ran.</summary>
    public const string NoReportCode = "NONE";

    public const string LocalNotRemoved = "local-not-removed";

    public const string FromReport = "Comes from the host's report: run the removal script on the PC, then import its report below.";

    public const string StillOnThePc =
        "The PC still holds this host's home folder, sign-ins and account. Remove them with the removal script, bootstrap.ps1 -Offboard.";

    /// <summary>The sub-steps of local removal, one event each (bus offboarding.LOCAL_REMOVAL).</summary>
    public static readonly IReadOnlyList<string> LocalRemoval =
        ["stopped", "task", "workers", "home", "machine-records", "profile", "user-rights", "account"];

    /// <summary>What a removal can leave in place (bus offboarding.LEFT), each with its words.</summary>
    public static readonly IReadOnlyList<(string Code, string Words)> LeftChoices =
    [
        ("tools", "The tools installed for every user (Python, Git, PowerShell 7, gh, Copilot CLI, Claude Code)"),
        ("updater", "The updater's task and folder (other hosts on the PC still use them)"),
        ("signers", "The pinned signer list and the bus's certificate (other hosts on the PC still use them)"),
        ("setup-policy", "The machine policy the setup applied"),
        ("profile-loaded", "The account's profile: it was still in use, so it goes after a restart"),
        (LocalNotRemoved, "The host's home folder, sign-ins and account: not removed")
    ];

    /// <summary>The services the owner signs the host out of for <c>outside-services</c>.</summary>
    public static readonly IReadOnlyList<string> OutsideServices =
        ["GitHub: the host's token and any deploy keys", "Copilot", "Claude: its sign-in at claude.ai", "Forgejo"];

    private const string Security = "u64-security";
    private const string ProxManager = "prox-manager";
    private const string Owner = "You";

    private static readonly RemovalStep[] AllSteps =
    [
        new("out-of-fleet", "Take it out of the fleet", RemovalWork.Fleet, "You, with the site's hardware key",
            "The fleet on the bus no longer lists the host.", false),
        new("drain", "Drain it", RemovalWork.Drain, "You, with the site's hardware key, then the host",
            "The host's status shows it draining with no workers busy.", true),
        new("unsaved-work", "Unsaved work in its worker folders", RemovalWork.Report, "The host, in the removal script's report",
            "The host's report lists any work it would lose.", true),
        new("host-tidy", "The host tidies itself", RemovalWork.Offboard, "You, with the site's hardware key, then the host",
            "The host's host-offboarded event.", true),
        new("bus-revoked", "Retire its agents and revoke its service principal", RemovalWork.BusRevoke, Owner,
            "Each agent reads retired and the service principal reads revoked.", false),
        new("openbao-revoked", "OpenBao removal", RemovalWork.OwnerTick, Security,
            "u64-security's bus post saying the OpenBao removal ran and read back.", false),
        new("old-leaf-refused", "An old login is refused", RemovalWork.OwnerTick, Security,
            "u64-security's bus post saying a login with the old leaf is refused.", false),
        new("ca-revoked", "The CA removal", RemovalWork.CaTick, ProxManager,
            "prox-manager's bus post with the CA script's report.", false),
        new("device-revoked", "Revoke its App or phone device", RemovalWork.DeviceRevoke, Owner,
            "The device reads revoked, or the bus lists none for the host.", false),
        new("siem-removed", "SIEM agent removed", RemovalWork.OwnerTick, Security,
            "u64-security's bus post saying the Wazuh agent shows as removed.", false),
        new("outside-services", "Outside services", RemovalWork.OutsideTick, Owner,
            "You signed the host out of each service below.", false),
        new("local-removal", "Remove it from the PC", RemovalWork.Report, "An admin on the PC, with the removal script",
            "The removal script's report.", true),
        new("leftovers-check", "The leftovers check", RemovalWork.Report, "The removal script",
            "Nothing on the PC names the host's account any more.", true)
    ];

    private static readonly Regex Name = new("^[a-z0-9]+(-[a-z0-9]+)*$", RegexOptions.CultureInvariant);
    private static readonly Regex Uuid = new("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", RegexOptions.CultureInvariant);
    private static readonly Regex San = new(@"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$", RegexOptions.CultureInvariant);
    private static readonly Regex WindowsAccount = new("^[A-Za-z0-9][A-Za-z0-9._-]{0,19}$", RegexOptions.CultureInvariant);
    private static readonly Regex WindowsSid = new("^S-1-[0-9]{1,13}(-[0-9]{1,10}){1,15}$", RegexOptions.CultureInvariant);
    private static readonly Regex PostNumber = new("^[1-9][0-9]{0,11}$", RegexOptions.CultureInvariant);
    private static readonly Regex ReportCode = new("^[0-9a-fA-F]{8}$", RegexOptions.CultureInvariant);
    private static readonly Regex Backup = new("^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$", RegexOptions.CultureInvariant);

    public const int MaxAgents = 32;

    /// <summary>The checklist for a way: way B (lost) has only the fleet and the central steps.</summary>
    public static IReadOnlyList<RemovalStep> Steps(RemovalMode mode) =>
        AllSteps.Where(step => mode == RemovalMode.Normal || !step.WayAOnly).ToList();

    public static RemovalStep Step(string code) => AllSteps.First(step => step.Code == code);

    public static string ModeCode(RemovalMode mode) => mode == RemovalMode.Normal ? Normal : Lost;

    public static RemovalMode? ModeOf(string? code) => code switch
    {
        Normal => RemovalMode.Normal,
        Lost => RemovalMode.Lost,
        _ => null
    };

    /// <summary>What starting a removal will do, in plain words, before Windows Hello.</summary>
    public static string Effects(RemovalMode mode, string host) => mode == RemovalMode.Normal
        ? $"The PC is here. The App opens a removal record for {host} on the bus and walks you through it: out of the fleet, drained, " +
          "its agents retired and its service principal revoked, the OpenBao, CA and SIEM removals ticked with their bus posts, " +
          "its devices and outside services signed out, then the removal from the PC. Each step is recorded on the bus. Nothing is changed until you act on a step."
        : $"The PC is lost or can't be trusted. The App opens a removal record for {host} on the bus and walks you through the central steps only: " +
          "out of the fleet, its agents retired and its service principal revoked, the OpenBao, CA and SIEM removals ticked with their bus posts, " +
          "its devices and outside services signed out. If the PC is found later, it is wiped, never brought back. Each step is recorded on the bus.";

    public static string StartHelloPrompt(string host, RemovalMode mode) =>
        $"Start removing worker host {host} ({(mode == RemovalMode.Normal ? "the PC is here" : "the PC is lost")})";

    // ---- The start --------------------------------------------------------------------------

    /// <summary>The host's agents as the bus takes them: lower-case ids, each once, at most <see cref="MaxAgents"/>.</summary>
    public static IReadOnlyList<string> AgentIds(IEnumerable<string> ids) =>
        ids.Select(id => id.ToLowerInvariant()).Where(id => Uuid.IsMatch(id)).Distinct(StringComparer.Ordinal).Take(MaxAgents).ToList();

    /// <summary>
    /// The fields of <c>offboarding-started</c>. Account and SID go together or not at all, as the
    /// bus requires: the owner gives both with the PC here (<see cref="PcProblem"/>), neither when
    /// it's lost. The serial lists are empty until a host reports its leaf's serials.
    /// </summary>
    public static JsonObject StartBody(string host, string spn, IReadOnlyList<string> agentIds, string leafSan, RemovalMode mode, string? account = null, string? sid = null)
    {
        var body = new JsonObject
        {
            ["host_name"] = host,
            ["spn"] = spn,
            ["agent_ids"] = Strings(agentIds),
            ["leaf_san"] = leafSan,
            ["leaf_serials"] = new JsonArray(),
            ["ca_serials"] = new JsonArray(),
            ["mode"] = ModeCode(mode)
        };
        if (!string.IsNullOrEmpty(account) && !string.IsNullOrEmpty(sid))
        {
            body["account"] = account;
            body["sid"] = sid;
        }
        return body;
    }

    /// <summary>Why a removal cannot start yet, in words; null when it can.</summary>
    public static string? StartProblem(string host, string? spn, string leafSan)
    {
        if (!Name.IsMatch(host) || host.Length > 64) return $"The host's name {host} isn't one the bus records.";
        if (spn is null) return $"The bus lists no service principal for {host}, so the removal can't be recorded. Reload Admin, Hosts and try again.";
        return LeafProblem(leafSan);
    }

    /// <summary>
    /// With the PC here, the record names the host's Windows account and its SID, copied from the
    /// plan <c>bootstrap.ps1 -Offboard &lt;account&gt; -PlanOnly</c> prints, so the host's report can
    /// be tied to it. A lost PC needs neither. Null when they're right.
    /// </summary>
    public static string? PcProblem(RemovalMode mode, string account, string sid)
    {
        if (mode == RemovalMode.Lost) return null;
        if (!WindowsAccount.IsMatch(account))
            return "Enter the host's Windows account as the plan from bootstrap.ps1 -Offboard <account> -PlanOnly shows it: up to 20 letters, digits, dots, dashes and underscores.";
        return sid.Length <= 184 && WindowsSid.IsMatch(sid)
            ? null
            : "Enter the account's SID as the plan from bootstrap.ps1 -Offboard <account> -PlanOnly shows it, for example S-1-5-21-…-1001.";
    }

    /// <summary>The leaf certificate's name: one DNS name in lower case, as the CA issued it.</summary>
    public static string? LeafProblem(string leafSan) =>
        leafSan.Length is > 0 and <= 253 && San.IsMatch(leafSan)
            ? null
            : "Enter the host's leaf certificate name, as the CA issued it: lower-case letters, digits, dashes and dots, for example office1.example.lan.";

    // ---- Steps ------------------------------------------------------------------------------

    /// <summary>An <c>offboarding-step</c> with no detail: every step except those that carry one.</summary>
    public static JsonObject StepBody(string code, string outcome, JsonObject? detail = null)
    {
        var body = new JsonObject { ["step"] = code, ["outcome"] = outcome };
        if (detail is not null) body["detail"] = detail;
        return body;
    }

    /// <summary>The bus post number the owner entered as the bus takes it, <c>seq-N</c>; null unless it is a post number.</summary>
    public static string? ProofOf(string? text) =>
        text?.Trim() is { } trimmed && PostNumber.IsMatch(trimmed) ? "seq-" + trimmed : null;

    /// <summary>
    /// An owner's tick on a step another agent reports (OpenBao, the old login, the SIEM). Done
    /// carries its proof, which the bus requires; failed carries it when the owner entered one.
    /// </summary>
    public static JsonObject TickBody(string code, string outcome, string? proofText)
    {
        var proof = ProofOf(proofText);
        if (outcome == Done && proof is null) throw new InvalidOperationException(ProofNeeded);
        return StepBody(code, outcome, proof is null ? null : new JsonObject { ["proof"] = proof });
    }

    public const string ProofNeeded = "Enter the number of the bus post that reported the work first.";

    /// <summary>Why the CA report can't be recorded with this outcome; null when it can.</summary>
    public static string? CaProblem(CaReport report, string outcome, string? proofText) =>
        ReportProblem(report) ?? (outcome == Done ? DoneProblem(report, proofText) : null);

    private static string? ReportProblem(CaReport report)
    {
        if (SerialsOf(report) is null) return "Enter how many serials the CA script revoked, as a number.";
        return Backup.IsMatch(report.Backup.Trim()) ? null : "Enter the name of the backup the CA script took, as it printed it.";
    }

    private static string? DoneProblem(CaReport report, string? proofText)
    {
        if (!AllChecks(report)) return "The CA removal is done only when all three checks are yes.";
        return ProofOf(proofText) is null ? ProofNeeded : null;
    }

    private static int? SerialsOf(CaReport report) =>
        int.TryParse(report.Serials.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var serials) && serials <= 1_000_000 ? serials : null;

    public static bool AllChecks(CaReport report) => report is { ProvisionerAbsent: true, TokenMintRefused: true, HealthOk: true };

    /// <summary><c>ca-revoked</c> with the CA script's report, exactly as the bus checks it.</summary>
    public static JsonObject CaBody(CaReport report, string outcome, string? proofText)
    {
        if (CaProblem(report, outcome, proofText) is { } problem) throw new InvalidOperationException(problem);
        var detail = new JsonObject
        {
            ["serials"] = SerialsOf(report),
            ["backup"] = report.Backup.Trim(),
            ["provisioner_absent"] = report.ProvisionerAbsent,
            ["token_mint_refused"] = report.TokenMintRefused,
            ["health_ok"] = report.HealthOk
        };
        if (ProofOf(proofText) is { } proof) detail["proof"] = proof;
        return StepBody("ca-revoked", outcome, detail);
    }

    /// <summary><c>outside-services</c> is done only when every service is ticked. It carries no detail.</summary>
    public static JsonObject OutsideBody(IReadOnlyCollection<bool> ticks) =>
        ticks.Count == OutsideServices.Count && ticks.All(tick => tick)
            ? StepBody("outside-services", Done)
            : throw new InvalidOperationException("Tick every service once the host is signed out of it.");

    // ---- The finish -------------------------------------------------------------------------

    /// <summary>The removal script's confirmation code as the bus takes it: its 8 hex digits in upper case; null otherwise.</summary>
    public static string? ConfirmationOf(string? text) =>
        text?.Trim() is { } trimmed && ReportCode.IsMatch(trimmed) ? trimmed.ToUpperInvariant() : null;

    /// <summary>
    /// What the removal left, in the bus's order. In way A, finishing without the host's report
    /// always says the local removal didn't happen: it can't look like a clean removal.
    /// </summary>
    public static IReadOnlyList<string> LeftFor(RemovalMode mode, bool withReport, IEnumerable<string> chosen)
    {
        var picked = chosen.ToHashSet(StringComparer.Ordinal);
        if (MustSayNotRemoved(mode, withReport)) picked.Add(LocalNotRemoved);
        return LeftChoices.Select(choice => choice.Code).Where(picked.Contains).ToList();
    }

    public static bool MustSayNotRemoved(RemovalMode mode, bool withReport) => mode == RemovalMode.Normal && !withReport;

    public static JsonObject FinishBody(string confirmation, IReadOnlyList<string> left) =>
        new() { ["confirmation"] = confirmation, ["left"] = Strings(left) };

    /// <summary>The steps with no outcome yet, named, for the question before finishing.</summary>
    public static IReadOnlyList<string> Open(RemovalRecord record) =>
        Steps(record.Mode).Where(step => !record.Outcomes.ContainsKey(step.Code)).Select(step => step.Title).ToList();

    public static string FinishReview(RemovalRecord record, string confirmation, IReadOnlyList<string> left)
    {
        var open = Open(record);
        var lines = new List<string>
        {
            $"Finish the removal of {record.HostName}?",
            "",
            confirmation == NoReportCode
                ? "Without the host's report: the confirmation code is NONE."
                : $"Confirmation code from the removal script's report: {confirmation}.",
            left.Count == 0 ? "Left in place: nothing." : "Left in place: " + string.Join(", ", left) + ".",
            open.Count == 0 ? "Every step has an outcome." : "These steps have no outcome yet: " + string.Join("; ", open) + ".",
            "",
            "The record is read-only once finished."
        };
        if (left.Contains(LocalNotRemoved)) lines.Insert(2, StillOnThePc);
        return string.Join("\n", lines);
    }

    public static string NoReportHelloPrompt(string host) => $"Finish removing {host} without the host's report";

    public const string FinishCaption = "Finish a host's removal";

    public const string CodeNeeded =
        "Enter the confirmation code from the removal script's report: 8 letters and digits. Without the report, finish without it instead.";

    public const string FleetNotPublished =
        "Waiting: the fleet on the bus still lists the host. Once the signed change is published, take it out again and the step is recorded.";

    public const string RecordFinished = "This removal is finished, so it can't change. Start a new one to record more.";

    /// <summary>What a removal can say it left: way B has nothing on the PC to account for, as a found PC is wiped.</summary>
    public static IReadOnlyList<(string Code, string Words)> LeftOffered(RemovalMode mode) =>
        mode == RemovalMode.Normal ? LeftChoices : [];

    // ---- The record and its trail -----------------------------------------------------------

    /// <summary>A record just started: nothing recorded yet.</summary>
    public static RemovalRecord Started(string id, string host, string spn, RemovalMode mode, IReadOnlyList<string> agentIds) =>
        new(id, host, spn, mode, agentIds, new Dictionary<string, string>(), null);

    /// <summary>The record with one more outcome, as the bus recorded it.</summary>
    public static RemovalRecord With(RemovalRecord record, string code, string outcome) =>
        record with { Outcomes = new Dictionary<string, string>(record.Outcomes) { [code] = outcome } };

    /// <summary>
    /// The record rebuilt from <c>…/{record}/trail</c>: what was recorded at the start, each
    /// step's last outcome, and the finish. Local removal's sub-steps add up: failed if any
    /// failed, skipped if every one was, done otherwise.
    /// </summary>
    public static RemovalRecord FromTrail(JsonElement answer)
    {
        var trail = Items(answer, "trail").ToList();
        var startedEntry = trail.FirstOrDefault(entry => Text(entry, "type") == "offboarding-started");
        var started = Fields(startedEntry);
        return new RemovalRecord(
            RecordIdOf(answer, started), Text(started, "host_name"), Text(started, "spn"), ModeOf(Text(started, "mode")) ?? RemovalMode.Lost,
            Strings(started, "agent_ids"), OutcomesOf(trail), FinishOf(trail))
        {
            Account = Text(started, "account"),
            Sid = Text(started, "sid"),
            StartedAt = TimeOf(Text(startedEntry, "recorded_at"))
        };
    }

    private static DateTimeOffset? TimeOf(string text) =>
        DateTimeOffset.TryParse(text, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var at) ? at : null;

    private static string RecordIdOf(JsonElement answer, JsonElement? started) =>
        Text(Property(answer, "record"), "record") is { Length: > 0 } recordId ? recordId : Text(started, "record");

    private static Dictionary<string, string> OutcomesOf(IEnumerable<JsonElement> trail)
    {
        var outcomes = new Dictionary<string, string>(StringComparer.Ordinal);
        var local = new List<string>();
        foreach (var fields in trail.Where(entry => Text(entry, "type") == "offboarding-step").Select(Fields))
            NoteStep(outcomes, local, Text(fields, "step"), Text(fields, "outcome"));
        if (local.Count > 0) outcomes["local-removal"] = LocalOutcome(local);
        return outcomes;
    }

    private static RemovalFinish? FinishOf(IEnumerable<JsonElement> trail)
    {
        var finished = Fields(trail.LastOrDefault(entry => Text(entry, "type") == "offboarding-finished"));
        return finished is null ? null : new RemovalFinish(Text(finished, "confirmation"), Strings(finished, "left"));
    }

    private static void NoteStep(Dictionary<string, string> outcomes, List<string> local, string step, string outcome)
    {
        if (step == "local-removal") local.Add(outcome);
        else if (step.Length > 0) outcomes[step] = outcome;
    }

    private static string LocalOutcome(IReadOnlyCollection<string> outcomes) =>
        outcomes.Contains(Failed) ? Failed : outcomes.All(outcome => outcome == Skipped) ? Skipped : Done;

    /// <summary>The trail, one line per entry, oldest first, for a finished record shown read-only.</summary>
    public static string TrailText(JsonElement answer) =>
        string.Join("\n", Items(answer, "trail").Select(TrailLine));

    private static string TrailLine(JsonElement entry)
    {
        var fields = Fields(entry);
        var what = Text(entry, "type") switch
        {
            "offboarding-started" => $"started, {Text(fields, "mode")}, by {Text(fields, "by")}",
            "offboarding-step" => $"{Text(fields, "step")}: {Text(fields, "outcome")}{DetailText(Property(fields, "detail"))}",
            "offboarding-finished" => $"finished, code {Text(fields, "confirmation")}, left: {LeftText(Strings(fields, "left"))}",
            var other => other
        };
        return $"#{Number(entry, "seq")}  {Text(entry, "recorded_at")}  {what}";
    }

    private static string LeftText(IReadOnlyList<string> left) => left.Count == 0 ? "nothing" : string.Join(", ", left);

    private static string DetailText(JsonElement? detail) => detail switch
    {
        { ValueKind: JsonValueKind.String } text => $" ({text.GetString()})",
        { ValueKind: JsonValueKind.Object } values => " (" + string.Join(", ", values.EnumerateObject().Select(field => $"{field.Name} {field.Value}")) + ")",
        _ => string.Empty
    };

    /// <summary>A host's records, newest first, as <c>…/offboarding/records</c> lists them.</summary>
    public static IReadOnlyList<RemovalListed> Records(JsonElement answer) =>
        Items(answer, "records")
            .Select(entry => new RemovalListed(Text(entry, "record"), ModeOf(Text(entry, "mode")) ?? RemovalMode.Lost, Text(entry, "started_at"), Text(entry, "finished_at")))
            .Where(listed => listed.Id.Length > 0)
            .ToList();

    public static string ListedLabel(RemovalListed listed) =>
        $"Started {listed.StartedAt}, {(listed.Mode == RemovalMode.Normal ? "the PC is here" : "the PC is lost")}: " +
        (listed.IsFinished ? $"finished {listed.FinishedAt}" : "not finished");

    // ---- The checklist ----------------------------------------------------------------------

    /// <summary>Where a step stands, from its recorded outcome and whether the App is waiting on the host.</summary>
    public static RemovalState StateOf(RemovalStep step, RemovalRecord record, bool waiting)
    {
        if (record.Outcomes.TryGetValue(step.Code, out var outcome)) return Recorded(outcome);
        return waiting ? RemovalState.Waiting : RemovalState.ToDo;
    }

    private static RemovalState Recorded(string outcome) => outcome switch
    {
        Done => RemovalState.Done,
        Failed => RemovalState.Failed,
        _ => RemovalState.Skipped
    };

    public static string StateLabel(RemovalState state) => state switch
    {
        RemovalState.ToDo => "to do",
        RemovalState.Waiting => "waiting",
        RemovalState.Done => "done",
        RemovalState.Failed => "failed",
        _ => "skipped"
    };

    /// <summary>Whether the host's report has been imported into this record: any of its steps has an outcome.</summary>
    public static bool ReportImported(RemovalRecord record) =>
        AllSteps.Any(step => step.Work == RemovalWork.Report && record.Outcomes.ContainsKey(step.Code));

    /// <summary>The checklist as text, one step per line, with the finish at the end: for reading, copying and the record.</summary>
    public static string ChecklistText(RemovalRecord record, IReadOnlySet<string> waiting)
    {
        var text = new StringBuilder(Heading(record));
        foreach (var (step, index) in Steps(record.Mode).Select((step, index) => (step, index + 1)))
            text.Append($"{index,2}. [{StateLabel(StateOf(step, record, waiting.Contains(step.Code)))}] {step.Title} ({step.Code})\n");
        return text.Append(Ending(record)).ToString();
    }

    private static string Heading(RemovalRecord record)
    {
        var way = record.Mode == RemovalMode.Normal ? "way A, the PC is here" : "way B, the PC is lost";
        var heading = $"Removing {record.HostName} ({way}), record {record.Id}\n";
        return record.Finished?.Left.Contains(LocalNotRemoved) == true ? heading + StillOnThePc + "\n" : heading;
    }

    private static string Ending(RemovalRecord record) => record.Finished is { } finished
        ? $"Finished: code {finished.Confirmation}, left: {LeftText(finished.Left)}."
        : "Not finished.";

    // ---- Drain ------------------------------------------------------------------------------

    /// <summary>The host's name on the record: its agent's name less "-host", which is also its service principal's name.</summary>
    public static string HostNameOf(string agentName) =>
        agentName.EndsWith(HostsLogic.HostSuffix, StringComparison.Ordinal) ? agentName[..^HostsLogic.HostSuffix.Length] : agentName;

    /// <summary>The host as the signed drain command needs it, from what it last reported.</summary>
    public static HostCard DrainCard(HostReport report, string host)
    {
        var state = StatusOf(report)?.State ?? string.Empty;
        return new()
        {
            AgentId = report.AgentId,
            Name = host,
            StateLabel = state,
            Tone = "Off",
            Agent = report.Agent,
            Channel = ChannelOf(report),
            State = state
        };
    }

    /// <summary>What the host last said of itself; null when it hasn't reported.</summary>
    public static HostStatus? StatusOf(HostReport? report) => report?.Snapshot?.Basic;

    private static string ChannelOf(HostReport report) => report.Snapshot?.Channel ?? string.Empty;

    public static string NoStatus(string agent) =>
        $"The bus has no status from {agent}, so it can't be drained from here. If the PC is lost, choose that way instead; otherwise mark it as a host on Admin, Hosts first.";

    /// <summary>Drained once the host says it is draining with no worker busy.</summary>
    public static bool Drained(HostStatus? status) => status is { State: "draining", Busy: 0 };

    public static string DrainWaiting(HostStatus? status) => status is null
        ? "Waiting: the host hasn't reported since. Check again in a minute."
        : $"Waiting: the host says {status.State} with {status.Busy} worker{(status.Busy == 1 ? "" : "s")} busy. Check again in a minute.";

    // ---- Revoking on the bus ----------------------------------------------------------------

    /// <summary>The host's agents the bus still has active, which the step retires.</summary>
    public static IReadOnlyList<ManagedAgent> ToRetire(IEnumerable<ManagedAgent> agents, string prefix) =>
        agents.Where(agent => BelongsTo(agent, prefix) && agent.State != "retired").ToList();

    /// <summary>The host's agents are the ones its service principal made: named with its prefix, then a dash.</summary>
    public static bool BelongsTo(ManagedAgent agent, string prefix) =>
        prefix.Length > 0 && agent.Name.StartsWith(prefix + "-", StringComparison.Ordinal);

    /// <summary>The host's agents for the record: the active ones first, so a long history can't crowd them out.</summary>
    public static IReadOnlyList<string> HostAgentIds(IEnumerable<ManagedAgent> agents, string prefix) =>
        AgentIds(agents.Where(agent => BelongsTo(agent, prefix))
            .OrderBy(agent => agent.State == "retired")
            .ThenBy(agent => agent.Name, StringComparer.Ordinal)
            .Select(agent => agent.Id));

    /// <summary>
    /// The read-back after retiring and revoking: each agent this step retired reads retired and
    /// the service principal reads revoked. Empty when everything reads back; otherwise what doesn't.
    /// </summary>
    public static IReadOnlyList<string> NotReadBack(IEnumerable<ManagedAgent> agents, IReadOnlyCollection<string> retired, ManagedServicePrincipal? principal, string spn)
    {
        var byId = agents.ToDictionary(agent => agent.Id, StringComparer.Ordinal);
        var problems = retired
            .Where(id => !byId.TryGetValue(id, out var agent) || agent.State != "retired")
            .Select(id => $"agent {(byId.TryGetValue(id, out var agent) ? agent.Name : id)} does not read retired")
            .ToList();
        if (principal?.Status != "revoked") problems.Add($"the service principal {spn} does not read revoked");
        return problems;
    }

    public static string BusRevokeReview(string host, IReadOnlyList<ManagedAgent> agents, ManagedServicePrincipal principal) => string.Join("\n",
    [
        $"Retire {host}'s agents and revoke its service principal?",
        "",
        agents.Count == 0 ? "None of its agents is still active." : "Retired, permanently: " + string.Join(", ", agents.Select(agent => agent.Name)) + ".",
        $"Revoked, permanently: the service principal {principal.Name}. It can't make agents again, and its name is never reused.",
        "",
        "Each is read back from the bus before the step is recorded as done."
    ]);

    public static string Reason(string host) => $"Removing worker host {host}";

    // ---- Devices ----------------------------------------------------------------------------

    /// <summary>
    /// The App or phone devices that belong to the host: enrolled under the host's name or one of
    /// its names ("office1-…"), not already revoked, and never this PC.
    /// </summary>
    public static IReadOnlyList<ManagedDevice> HostDevices(IEnumerable<ManagedDevice> devices, string host) =>
        devices.Where(device => !device.ThisDevice && device.Status != "revoked"
                && (device.Label == host || device.Label.StartsWith(host + "-", StringComparison.Ordinal)))
            .ToList();

    public static string DeviceReview(string host, IReadOnlyList<ManagedDevice> devices) =>
        $"Revoke {host}'s devices, permanently?\n\n{string.Join("\n", devices.Select(device => "  " + device.Label))}\n\n" +
        "Each is read back from the bus before the step is recorded as done.";

    // ---- Reading JSON -----------------------------------------------------------------------

    private static JsonArray Strings(IEnumerable<string> values) => new(values.Select(value => (JsonNode?)JsonValue.Create(value)).ToArray());

    private static IEnumerable<JsonElement> Items(JsonElement? parent, string name) =>
        Property(parent, name) is { ValueKind: JsonValueKind.Array } list ? list.EnumerateArray() : [];

    private static JsonElement? Fields(JsonElement entry) => entry.ValueKind == JsonValueKind.Object ? Property(entry, "fields") : null;

    private static JsonElement? Property(JsonElement? parent, string name) =>
        parent is { ValueKind: JsonValueKind.Object } value && value.TryGetProperty(name, out var found) ? found : null;

    private static string Text(JsonElement? parent, string name) =>
        Property(parent, name) is { ValueKind: JsonValueKind.String } value ? value.GetString()! : string.Empty;

    private static long Number(JsonElement parent, string name) =>
        Property(parent, name) is { ValueKind: JsonValueKind.Number } value && value.TryGetInt64(out var number) ? number : 0;

    private static IReadOnlyList<string> Strings(JsonElement? parent, string name) =>
        Items(parent, name).Where(item => item.ValueKind == JsonValueKind.String).Select(item => item.GetString()!).ToList();
}
