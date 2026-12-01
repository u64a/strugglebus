using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>
/// The one running task a stop-worker command names, exactly as the host's status row carried it:
/// its task id, its worker's name and when it started (whole seconds since 1970). The app never
/// makes, edits or guesses one; it only ever comes from <see cref="StopWorkerLogic.Target"/>.
/// </summary>
public sealed record StopTarget(string TaskId, string Worker, long LaunchedAt);

/// <summary>
/// What one press of Stop is about, captured once when the question opens: the host's agent id,
/// its bus identity (what the command is signed for), the computer name it reports about itself
/// (a label only), its channel, and the row's three fields. The question shows exactly these and
/// the key signs exactly these; a status refresh behind the open question changes nothing here.
/// </summary>
internal sealed record StopRequest(string AgentId, string Agent, string Computer, string Channel, StopTarget Target);

/// <summary>
/// One stop this app is making, for one task on one host (<see cref="Agent"/> is its bus identity).
/// <see cref="Signed"/> is null while the key and Windows Hello are asked and while the bus is
/// given it; <see cref="Reported"/> is set once its outcome has been said. A stop the host did not
/// answer is <see cref="Unanswered"/>, and holds the row's Stop until a status received after
/// <see cref="SeenAt"/> shows the same task still running. In memory only.
/// </summary>
internal sealed record StopAttempt(
    string AgentId, string Agent, StopTarget Target, SignedHostCommand? Signed = null,
    bool Reported = false, bool Unanswered = false, DateTimeOffset? SeenAt = null)
{
    public string Key => StopWorkerLogic.Key(AgentId, Target);
}

/// <summary>What came of a stop: a short code for the log, the sentence for the notice bar, its kind, and the log line's tone.</summary>
internal sealed record StopOutcome(string Code, string Text, NoticeKind Kind, string Tone);

/// <summary>
/// Stopping one running worker from the Hosts page (B-101c): the signed host command
/// <c>stop-worker</c> (worker-host/docs/app-host-integration.md, section 4). One Stop per running
/// worker whose row names its task; one press, one fresh signature, one send; never "stop all", and
/// never a stop the app repeats by itself. The three fields come only from the row as received; the
/// question leads with the host's bus identity and names the worker, the task and how long it has
/// run; what the host then reports is said in one plain sentence.
/// </summary>
internal static partial class StopWorkerLogic
{
    public const string Verb = "stop-worker";

    /// <summary>The latest start a host may report: whole seconds since 1970, at most ten digits.</summary>
    public const long MostLaunchedAt = 9_999_999_999;

    /// <summary>
    /// How long after a command expires the app waits for the host's report before it says the host
    /// has not answered: a host reports every minute, so this covers one read just before expiry.
    /// </summary>
    public static readonly TimeSpan AnswerGrace = HostsPageLogic.ReportingWindow;

    [GeneratedRegex(@"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\z")]
    private static partial Regex TaskIdForm();

    [GeneratedRegex(@"\A[A-Za-z0-9_-]{1,64}\z")]
    private static partial Regex WorkerForm();

    /// <summary>A JSON integer as written: digits only, no sign, fraction or exponent, no leading zero.</summary>
    [GeneratedRegex(@"\A[1-9][0-9]{0,9}\z")]
    private static partial Regex WholeSeconds();

    // ---- Reading the three fields from a status row ----

    /// <summary>The row's task id as received, or empty unless it is a JSON string in its form.</summary>
    public static string TaskIdOf(JsonElement? value) => Exact(value, TaskIdForm());

    /// <summary>The row's worker name as received, or empty unless it is a JSON string in its form.</summary>
    public static string WorkerOf(JsonElement? value) => Exact(value, WorkerForm());

    private static string Exact(JsonElement? value, Regex form) =>
        value is { ValueKind: JsonValueKind.String } text && text.GetString() is { } got && form.IsMatch(got) ? got : string.Empty;

    /// <summary>The row's start as received, or null unless it is a JSON integer from 1 to 9999999999: never text, a decimal or an exponent.</summary>
    public static long? LaunchedAtOf(JsonElement? value) =>
        value is { ValueKind: JsonValueKind.Number } number ? WholeSecondsOf(number.GetRawText()) : null;

    /// <summary>The number as written, when it is whole seconds in range; at most ten digits, so it always fits.</summary>
    private static long? WholeSecondsOf(string written) =>
        WholeSeconds().IsMatch(written) && long.Parse(written, CultureInfo.InvariantCulture) is var seconds && IsLaunchedAt(seconds) ? seconds : null;

    /// <summary>The task a Stop can name, or null unless all three are there, each in its form.</summary>
    public static StopTarget? Target(string? taskId, string? worker, long? launchedAt) =>
        IsTaskId(taskId) && IsWorker(worker) && IsLaunchedAt(launchedAt)
            ? new StopTarget(taskId!, worker!, launchedAt!.Value)
            : null;

    private static bool IsTaskId(string? taskId) => taskId is not null && TaskIdForm().IsMatch(taskId);

    private static bool IsWorker(string? worker) => worker is not null && WorkerForm().IsMatch(worker);

    private static bool IsLaunchedAt(long? seconds) => seconds is >= 1 and <= MostLaunchedAt;

    public const string NoTarget =
        "This worker's row does not say which task it runs, so there is nothing exact to stop. Nothing was signed or sent.";

    public const string HostGone = "That host is no longer listed, so nothing was signed or sent.";

    /// <summary>The target, checked again, or a refusal in words before anything is signed.</summary>
    public static StopTarget Require(StopTarget? target) =>
        target is not null && Target(target.TaskId, target.Worker, target.LaunchedAt) is not null
            ? target
            : throw new InvalidOperationException(NoTarget);

    /// <summary>
    /// What a press of Stop is about, taken from the card and the row at that moment and checked
    /// before the question: from then on the question and the signature use only this.
    /// </summary>
    public static StopRequest Capture(HostCard card, HostWorkerBlock block) =>
        new(card.AgentId, card.Agent, card.Computer, card.Channel, HostCommandLogic.RequireStopSendable(card.Agent, card.Channel, block.Target));

    /// <summary>Which stop this is: one host's one task, as its row named it.</summary>
    public static string Key(string agentId, StopTarget target) =>
        string.Join("\n", agentId, target.TaskId, target.Worker, target.LaunchedAt.ToString(CultureInfo.InvariantCulture));

    // ---- Showing the task ----

    /// <summary>A task id in short: its first eight and last four characters. The whole is in the tooltip and Copy.</summary>
    public static string Short(string taskId) =>
        taskId.Length <= 12 ? taskId : $"{taskId[..8]}…{taskId[^4..]}";

    /// <summary>How long it has run: from when it started where the host says, else the minutes it reported.</summary>
    public static int Minutes(StopTarget? target, int minutes, DateTimeOffset now) =>
        target is null ? minutes : (int)Math.Clamp((now.ToUnixTimeSeconds() - target.LaunchedAt) / 60, 0, 100_000);

    /// <summary>Said once under the workers when any of them cannot be stopped from here.</summary>
    public const string NotSaid = "This host does not yet say which task each worker runs; update it to stop a worker from here.";

    /// <summary>
    /// Puts each worker's Stop on the card. A Stop is shown only with operator access and a channel
    /// (<see cref="HostCard.CanCommand"/>) and a row that names its task; it cannot be pressed while
    /// a stop of that task is being signed, sent, waits for its answer or went unanswered. Other
    /// rows are not held up.
    /// </summary>
    public static void Offer(HostCard card, Func<string, StopAttempt?> attemptFor)
    {
        card.WorkerBlocks = card.WorkerBlocks.Select(block => Offered(block, card, attemptFor)).ToList();
        card.StopNote = card.CanCommand && card.WorkerBlocks.Any(block => block.Target is null) ? NotSaid : string.Empty;
    }

    private static HostWorkerBlock Offered(HostWorkerBlock block, HostCard card, Func<string, StopAttempt?> attemptFor)
    {
        if (!card.CanCommand || block.Target is not { } target) return block with { ShowStop = false, CanStop = false, StopState = string.Empty };
        var attempt = attemptFor(Key(card.AgentId, target));
        return block with { ShowStop = true, CanStop = !Busy(attempt), StopState = RowState(attempt) };
    }

    /// <summary>
    /// A stop that is being signed or sent, waits for its answer, or went unanswered and has not
    /// yet been seen still running. A press then does nothing: no path sends a second stop.
    /// </summary>
    public static bool Busy(StopAttempt? attempt) => attempt is { Reported: false } or { Unanswered: true };

    public const string Signing = "Stopping: waiting for your key and Windows Hello.";
    public const string Waiting = "Stop sent. Waiting for the host to answer.";
    public const string Unheard = "The host has not answered this stop. Stop comes back when the host reports this task still running.";

    /// <summary>What the row says about a stop of its task. Empty when there is none, or it has been answered.</summary>
    public static string RowState(StopAttempt? attempt) => attempt switch
    {
        null => string.Empty,
        { Unanswered: true } => Unheard,
        { Reported: true } => string.Empty,
        { Signed: null } => Signing,
        _ => Waiting
    };

    /// <summary>A stop the bus did not take is dropped, never sent again: a new press signs a new command.</summary>
    public static string NotSentText(StopRequest request) =>
        $"The bus did not take the stop of {request.Target.Worker} on {request.Agent}. Pressing Stop again signs a new command.";

    // ---- The question ----

    public const string Caption = "Stop a worker";

    /// <summary>
    /// The question before anything is signed, from the captured request only: the host's bus
    /// identity first (what the command is signed for), then the computer name it reports about
    /// itself as a label, the worker, the task and how long it has run, what happens and what does
    /// not, and what the app will ask for. The dialog's default button is Cancel.
    /// </summary>
    public static string Question(StopRequest request, DateTimeOffset now, SigningKey key) => string.Join("\n",
    [
        $"Stop worker {request.Target.Worker} on host {request.Agent}?",
        "",
        $"Host (bus identity): {request.Agent}",
        .. ComputerLine(request),
        $"Worker: {request.Target.Worker}",
        $"Task: {request.Target.TaskId}",
        $"Running for: {HostsListLogic.Elapsed(Minutes(request.Target, 0, now))}",
        "",
        "The worker's process is ended now.",
        "Its folder, and any unfinished work in it, is kept.",
        "The task is reported as interrupted and is not resumed automatically. Its coordinator can resume it.",
        "",
        $"Your hardware key signs this one command, for this one task on this host only. Windows will ask for the key's PIN and a touch, then Windows Hello, and the app sends it to the host's channel #{request.Channel}. It can be used for five minutes.",
        "",
        $"Key:  {key.Signer.Fingerprint}"
    ]);

    /// <summary>The computer name the host reports about itself, labelled as that; nothing when it reports none or the same name.</summary>
    private static string[] ComputerLine(StopRequest request) =>
        HostsListLogic.ComputerText(request.Agent, request.Computer) is { Length: > 0 } computer
            ? [$"Computer, as the host names itself: {computer}"]
            : [];

    public static string HelloPrompt(StopRequest request) => $"Send the command to stop {request.Target.Worker} on {request.Agent}";

    // ---- What came of it ----

    public const string NotRunning = "It had already finished; nothing was stopped.";
    public const string Mismatch = "That worker is now running something else; nothing was stopped. Look again.";
    public const string KillFailed = "The host could not end the process. It needs someone at the machine.";
    public const string RateLimited = "The host has had ten stops in ten minutes and is refusing more for now.";
    public const string NoAnswer = "The host has not answered. It may be offline; nothing is known to have been stopped.";

    public static string Stopped(string worker, string host) => $"Stopped {worker} on {host}. Its folder was kept.";

    /// <summary>The refusals a stop has of its own, in words. A kill that failed is an error; the rest are warnings.</summary>
    private static readonly Dictionary<string, (string Text, NoticeKind Kind, string Tone)> Refusals = new(StringComparer.Ordinal)
    {
        ["not-running"] = (NotRunning, NoticeKind.Information, "Warn"),
        ["mismatch"] = (Mismatch, NoticeKind.Information, "Warn"),
        ["kill-failed"] = (KillFailed, NoticeKind.Failure, "Bad"),
        ["rate-limited"] = (RateLimited, NoticeKind.Information, "Warn")
    };

    public const string NoAnswerCode = "no-answer";

    /// <summary>
    /// What came of a sent stop, or null while there is nothing yet to say. The host's own report
    /// about this command's nonce decides; without one, nothing is said until the command has
    /// expired and the host has had time to report, and then only that it has not answered.
    /// </summary>
    public static StopOutcome? Outcome(StopAttempt attempt, HostLastCommand? last, bool stillListed, DateTimeOffset now) =>
        Sent(attempt) is { } command ? Decide(attempt, command, last, stillListed, now) : null;

    /// <summary>The command of a stop the bus took and that has no outcome yet; null for any other.</summary>
    private static HostCommand? Sent(StopAttempt attempt) =>
        !attempt.Reported && attempt.Signed is { Posted: true } signed ? signed.Command : null;

    private static StopOutcome? Decide(StopAttempt attempt, HostCommand command, HostLastCommand? last, bool stillListed, DateTimeOffset now)
    {
        if (HostCommandLogic.IsAbout(command, last)) return Answered(attempt, last!);
        if (now < command.ExpiresAt + AnswerGrace) return null;
        return new StopOutcome(NoAnswerCode, stillListed ? NoAnswer : Gone(attempt), NoticeKind.Information, "Warn");
    }

    /// <summary>The worker left the status without the host saying why: it may have ended by itself, so nothing is claimed.</summary>
    public static string Gone(StopAttempt attempt) =>
        $"{attempt.Target.Worker} is no longer running on {attempt.Agent}, but the host has not said whether it stopped it.";

    private static StopOutcome Answered(StopAttempt attempt, HostLastCommand last) => last.Result switch
    {
        "done" => new StopOutcome("stopped", Stopped(attempt.Target.Worker, attempt.Agent), NoticeKind.Done, "Ok"),
        "refused" => Refused(attempt, last.Reason),
        _ => new StopOutcome(last.Result, $"The host answered \"{last.Result}\" to the stop of {attempt.Target.Worker}; nothing is known to have been stopped.", NoticeKind.Information, "Warn")
    };

    private static StopOutcome Refused(StopAttempt attempt, string reason) =>
        Refusals.TryGetValue(reason, out var refusal)
            ? new StopOutcome(reason, refusal.Text, refusal.Kind, refusal.Tone)
            : new StopOutcome(reason.Length > 0 ? reason : "refused", $"The host refused to stop {attempt.Target.Worker}: {HostCommandLogic.ReasonText(reason)}", NoticeKind.Information, "Warn");

    /// <summary>
    /// Each stop that now has something to say: the stop as it is to be kept from now on, and
    /// what to say. A stop's host is looked up among the cards; while that host is not listed or
    /// has not reported, its worker counts as still listed, so nothing is claimed about it. An
    /// unanswered stop keeps the time of the status it was decided on, so only a later one frees it.
    /// </summary>
    public static IReadOnlyList<(StopAttempt Next, StopOutcome Outcome)> Outcomes(IEnumerable<StopAttempt> attempts, IReadOnlyList<HostCard> cards, DateTimeOffset now) =>
        attempts
            .Select(attempt => (Attempt: attempt, Card: HostOf(attempt, cards)))
            .Select(one => (one.Attempt, one.Card, Outcome: Outcome(one.Attempt, one.Card?.LastCommand, StillListed(one.Attempt, one.Card), now)))
            .Where(one => one.Outcome is not null)
            .Select(one => (After(one.Attempt, one.Outcome!, one.Card), one.Outcome!))
            .ToList();

    private static HostCard? HostOf(StopAttempt attempt, IReadOnlyList<HostCard> cards) =>
        cards.FirstOrDefault(card => card.AgentId == attempt.AgentId);

    private static bool StillListed(StopAttempt attempt, HostCard? card) =>
        card is not { HasReport: true } || Runs(card, attempt.Target);

    private static bool Runs(HostCard card, StopTarget target) => card.WorkerBlocks.Any(block => block.Target == target);

    private static StopAttempt After(StopAttempt attempt, StopOutcome outcome, HostCard? card) =>
        attempt with { Reported = true, Unanswered = outcome.Code == NoAnswerCode, SeenAt = card?.ReceivedAt };

    /// <summary>
    /// The unanswered stops whose Stop comes back: their host has reported since the stop went
    /// unanswered, and that report shows the same task still running. Nothing is sent by this.
    /// </summary>
    public static IReadOnlyList<StopAttempt> Freed(IEnumerable<StopAttempt> attempts, IReadOnlyList<HostCard> cards) =>
        attempts.Where(attempt => attempt.Unanswered && HostOf(attempt, cards) is { } card && ReportedSince(card, attempt.SeenAt) && Runs(card, attempt.Target)).ToList();

    private static bool ReportedSince(HostCard card, DateTimeOffset? seenAt) =>
        card.ReceivedAt is { } received && (seenAt is null || received > seenAt);

    // ---- The app's log ----

    /// <summary>One line of the app's log about a stop: the host, the worker, the task id and what came of it. Never the signature.</summary>
    public static string LogLine(string agent, StopTarget target, string what) =>
        $"Stop of worker {target.Worker}, task {target.TaskId}, on {agent}: {what}.";

    public const string LogCancelled = "cancelled at the question, nothing signed";
    public const string LogSent = "sent, waiting for the host";
    public const string LogFreed = "the host reports it still running, so Stop is offered again; nothing was sent";

    public static string LogNotSent(string why) => $"not sent ({why.TrimEnd('.')})";

    public static string LogOutcome(StopOutcome outcome) => $"{outcome.Code}: {outcome.Text.TrimEnd('.')}";
}
