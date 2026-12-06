namespace StruggleBusMonitor;

/// <summary>What Continue leads to: the next step's own question, Windows Hello alone, or the hardware key's touch and then Windows Hello.</summary>
internal enum ReviewNext { NextStep, Hello, Touch }

/// <summary>
/// One signed change as the review panel shows it: the target, the action and the effect, then the
/// full text of the change. Every field is shown as text; nothing in it is ever run or signed.
/// </summary>
internal sealed record SignedChange(string Caption, string Target, string Action, string Effect, string Details, ReviewNext Next);

/// <summary>Where the review panel is: closed, asking, waiting for the key or Windows Hello, or showing how it ended.</summary>
internal enum ReviewStage { Closed, Asking, Waiting, Done, Stopped, Failed }

/// <summary>What the review panel shows. <see cref="Status"/> is the waiting or result text.</summary>
internal sealed record ReviewView(ReviewStage Stage, SignedChange? Change, string Status)
{
    public static readonly ReviewView Closed = new(ReviewStage.Closed, null, string.Empty);

    public bool IsOpen => Stage != ReviewStage.Closed;

    /// <summary>Continue and Cancel show only while the panel asks.</summary>
    public bool Asks => Stage == ReviewStage.Asking;

    /// <summary>Close shows only once the change has ended, one way or another.</summary>
    public bool Ended => Stage is ReviewStage.Done or ReviewStage.Stopped or ReviewStage.Failed;
}

/// <summary>
/// A step the operator, or Windows on their behalf, cancelled or let time out: the security key's
/// prompt or Windows Hello. Told apart from other failures so the review panel can say so plainly.
/// </summary>
internal sealed class StepCancelledException(string message) : InvalidOperationException(message);

/// <summary>
/// The review panel's states and words, for every change the app signs with the site's hardware
/// key or publishes signed. The panel asks (Cancel is the default and Esc cancels), then waits in
/// the window while Windows asks for the key's touch and Windows Hello, then shows how it ended.
/// Only where the question is asked lives here: what is signed and sent is each flow's own.
/// </summary>
internal sealed class SignReview
{
    public const string ContinueLabel = "Continue";
    public const string CancelLabel = "Cancel";
    public const string CloseLabel = "Close";

    public const string TouchText =
        "Touch your security key (and enter its PIN if asked). If you can't see Windows' prompt, look behind this window.";

    public const string HelloText =
        "Confirm with Windows Hello. If you can't see its prompt, look behind this window.";

    public const string DoneText = "Done.";

    public const string StoppedLead = "Cancelled or timed out. Nothing more was published or sent.";

    public const string FailedLead = "It did not finish.";

    public const string FleetTarget = "The site's fleet: every worker host that reads its fleet from the bus";

    public const string ToolsTarget = "The site's tool list: every worker host that installs its tools from it";

    public ReviewView View { get; private set; } = ReviewView.Closed;

    public bool IsWaiting => View.Stage == ReviewStage.Waiting;

    /// <summary>Opens the panel on a new change. Whatever it showed before is replaced.</summary>
    public ReviewView Ask(SignedChange change) => View = new(ReviewStage.Asking, change, string.Empty);

    /// <summary>
    /// The operator's answer. Continue waits for the key or Windows Hello in the panel, or closes it
    /// when the next step asks its own question; Cancel closes it. Ignored unless the panel asks.
    /// </summary>
    public ReviewView Answer(bool go)
    {
        if (!View.Asks) return View;
        var change = View.Change!;
        return View = !go || change.Next == ReviewNext.NextStep
            ? ReviewView.Closed
            : new(ReviewStage.Waiting, change, change.Next == ReviewNext.Touch ? TouchText : HelloText);
    }

    /// <summary>Windows Hello is asking now: the waiting words say so.</summary>
    public ReviewView Hello() => IsWaiting ? View = View with { Status = HelloText } : View;

    /// <summary>The change went through: the flow's own words for it, or plain "Done.".</summary>
    public ReviewView Finish(string? result) =>
        IsWaiting ? View = View with { Stage = ReviewStage.Done, Status = string.IsNullOrWhiteSpace(result) ? DoneText : result } : View;

    /// <summary>The change stopped: a cancelled or timed-out prompt is said apart from any other failure.</summary>
    public ReviewView Fail(Exception error)
    {
        if (!IsWaiting) return View;
        var stopped = error is StepCancelledException;
        return View = View with
        {
            Stage = stopped ? ReviewStage.Stopped : ReviewStage.Failed,
            Status = (stopped ? StoppedLead : FailedLead) + "\n\n" + WindowLogic.FailureText(error)
        };
    }

    public ReviewView Close() => View = ReviewView.Closed;

    /// <summary>What Esc does: cancels while the panel asks, closes once it has ended, and does nothing while it waits.</summary>
    public bool? EscapeAnswer() => View.Asks ? false : View.Ended ? true : null;

    private static readonly string[] CancelOrTimeoutWords =
        ["cancel", "timed out", "timeout", "time out", "waited too long", "not allowed", "0x800704c7", "0x800705b4"];

    /// <summary>
    /// Whether what ssh-keygen said means the security key's prompt was cancelled or timed out,
    /// rather than some other failure. Windows' prompt reports cancelling as "The operation was
    /// canceled by the user" (0x800704C7) and a timeout as 0x800705B4; the app's own limit says it
    /// "waited too long".
    /// </summary>
    public static bool IsCancelOrTimeout(string toolSaid) =>
        CancelOrTimeoutWords.Any(word => toolSaid.Contains(word, StringComparison.OrdinalIgnoreCase));

    // ---- Each kind of signed change ------------------------------------------------------------

    /// <summary>A fleet change signed here with the hardware key, then published.</summary>
    public static SignedChange SignFleet(long serial, string change, byte[] document, SigningKey key) => new(
        "Sign the fleet", FleetTarget,
        $"Sign fleet serial {serial} with your hardware key, then publish it",
        FleetEffect(change), FleetSignLogic.TouchText(serial, change, document, key), ReviewNext.Touch);

    /// <summary>A fleet signed elsewhere, published from here after Windows Hello.</summary>
    public static SignedChange PublishFleet(SignedFleet fleet, long? stored, string note) => new(
        "Publish the fleet", FleetTarget,
        $"Publish fleet serial {fleet.Serial}, signed elsewhere by {fleet.Signer.Principal}",
        stored is { } held ? $"It replaces serial {held}. Every worker host that reads its fleet from the bus takes it up." : "The bus's first fleet. Every worker host that reads its fleet from the bus takes it up.",
        FleetPublishLogic.ConfirmText(fleet, stored) + note, ReviewNext.Hello);

    /// <summary>The fleet the hosts already run, published unchanged after Windows Hello.</summary>
    public static SignedChange TakeOverFleet(TakeOver chosen, IReadOnlyList<FleetAgent>? listed) => new(
        FleetTakeOverLogic.Caption, FleetTarget,
        $"Publish fleet serial {chosen.Fleet.Serial}, the one the hosts already run, unchanged",
        "The bus holds the fleet from now on, and it is changed here in the app. Nothing is re-signed.",
        FleetTakeOverLogic.ReviewText(chosen, listed), ReviewNext.Hello);

    /// <summary>A fleet change composed here; Continue goes on to sign it, or to save it for signing elsewhere.</summary>
    public static SignedChange ChangeFleet(string caption, long serial, string words, string question) => new(
        caption, FleetTarget, $"Make fleet serial {serial}, for a site signer's hardware key to sign", FleetEffect(words), question, ReviewNext.NextStep);

    /// <summary>A command to one host, signed here with the hardware key, then sent after Windows Hello.</summary>
    public static SignedChange HostCommand(string verb, string name, string host, string channel, SigningKey key) => new(
        HostCommandLogic.Caption(verb), HostTarget(name, host, channel),
        $"{HostCommandLogic.Label(verb)}: one command, signed by your hardware key",
        HostCommandLogic.Effect(verb), HostCommandLogic.Question(verb, name, host, channel, key), ReviewNext.Touch);

    /// <summary>A command signed earlier that the bus did not take, sent again unchanged after Windows Hello.</summary>
    public static SignedChange ResendHostCommand(HostCommand command) => new(
        HostCommandLogic.Caption(command.Verb), HostTarget(string.Empty, command.Host, command.Channel),
        $"Send the signed command to {command.Verb} again, unchanged",
        "The host carries it out at most once.", HostCommandLogic.ResendQuestion(command), ReviewNext.Hello);

    public static SignedChange StopWorker(StopRequest request, DateTimeOffset now, SigningKey key) => new(
        StopWorkerLogic.Caption, HostTarget(string.Empty, request.Agent, request.Channel),
        $"Stop worker {request.Target.Worker}, task {request.Target.TaskId}: one command, signed by your hardware key",
        "The worker's process is ended now. Its folder is kept. The task is reported as interrupted.",
        StopWorkerLogic.Question(request, now, key), ReviewNext.Touch);

    /// <summary>The removal's offboard command to one drained host, signed here with the hardware key, then sent after Windows Hello.</summary>
    public static SignedChange Offboard(string host, string channel, string record, SigningKey key) => new(
        HostOffboardLogic.Caption, HostTarget(string.Empty, host, channel),
        $"Offboard: one command for removal record {record}, signed by your hardware key",
        HostOffboardLogic.Effect, HostOffboardLogic.Question(host, channel, record, key), ReviewNext.Touch);

    public static SignedChange SealToken(SealedTokenKind kind, string name, string host, string channel, SigningKey key) => new(
        SealedSignIn.Caption(kind), HostTarget(name, host, channel),
        $"Send a {kind.Name}, sealed so only that host can open it, in one command signed by your hardware key",
        kind.Uses, SealedSignIn.Question(kind, name, host, channel, key), ReviewNext.Touch);

    public static SignedChange DeviceSignIn(DeviceSignInTool tool, string name, string host, string channel, SigningKey key) => new(
        DeviceSignInLogic.Caption(tool), HostTarget(name, host, channel),
        $"Sign it in to {tool.Short}: one command, signed by your hardware key",
        tool.Grants, DeviceSignInLogic.Question(tool, name, host, channel, key), ReviewNext.Touch);

    public static SignedChange SignTools(long serial, IReadOnlyList<ToolEntry> tools, IReadOnlyList<string> changes, byte[] document, SigningKey key) => new(
        "Sign and publish the tool list", ToolsTarget,
        $"Sign tool list serial {serial} with your hardware key, then publish it",
        changes.Count == 0 ? "No change from the list on the bus." : string.Join("\n", changes),
        ToolsSignLogic.ConfirmText(serial, tools, changes, document, key), ReviewNext.Touch);

    /// <summary>A fleet change's own words as a sentence, and what follows from it.</summary>
    private static string FleetEffect(string change) =>
        $"{HostCommandLogic.Label(change.Trim().TrimEnd('.'))}. Every worker host that reads its fleet from the bus takes up the new fleet.";

    private static string HostTarget(string name, string host, string channel) =>
        $"Worker host {HostCommandLogic.HostLabel(name, host)}, through its channel #{channel}";
}
