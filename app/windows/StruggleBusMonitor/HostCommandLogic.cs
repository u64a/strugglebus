using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>
/// The host's own word on the last signed command it read (<c>last_command</c> in its status).
/// Display text only, and only ever for a command this app sent: see <see cref="HostCommandLogic.Answer"/>.
/// </summary>
public sealed record HostLastCommand(string Nonce, string Verb, string Result, string Reason);

/// <summary>
/// One command this app composed for one host. <see cref="Document"/> is the exact bytes the
/// hardware key signs and the bus carries; <see cref="RequestId"/> is fixed for its life, so a
/// post that is sent again is carried once.
/// </summary>
internal sealed record HostCommand(
    string AgentId, string Host, string Verb, string Channel, string Nonce,
    DateTimeOffset IssuedAt, DateTimeOffset ExpiresAt, byte[] Document, string RequestId);

/// <summary>
/// A signed command, and whether the bus has taken it. Held in memory only, by host: nothing is
/// written to disk, so after a restart the operator sends again.
/// </summary>
internal sealed record SignedHostCommand(HostCommand Command, string Signature, bool Posted);

/// <summary>
/// Signed commands to one worker host: pause, resume, drain and update
/// (worker-host/docs/app-host-integration.md, section 4). The hardware key signs each one for the
/// purpose <see cref="Namespace"/>, which no fleet or release signature uses, so a command can
/// never be replayed as a fleet nor a fleet as a command. The host checks everything again; the
/// app refuses what a host would refuse before any key is asked for anything.
/// </summary>
internal static partial class HostCommandLogic
{
    /// <summary>The only namespace a command is signed for. A constant, never read from a file or the bus.</summary>
    public const string Namespace = "strugglebus-host-command";
    public const string Type = "sb-host-command";
    public const int Version = 1;

    /// <summary>The bus's and the hosts' limit for a command document.</summary>
    public const int MaxBytes = 1024;

    /// <summary>How long a command can be used. Hosts allow up to ten minutes; five is plenty for the bus to carry it.</summary>
    public static readonly TimeSpan Lifetime = TimeSpan.FromMinutes(5);

    /// <summary>
    /// A signed but unsent command is sent again, rather than signed anew, only with at least this
    /// long left: the host must still be able to read it in time.
    /// </summary>
    public static readonly TimeSpan ResendMargin = TimeSpan.FromSeconds(30);

    /// <summary>The verbs this app sends from the card's buttons. Anything else is refused here, before anything is signed.</summary>
    public static readonly IReadOnlyList<string> Verbs = ["pause", "resume", "drain", "update"];

    /// <summary>The verbs that start a device-code sign-in on the host (section 4a). Like Pause, they carry no field.</summary>
    public const string SignInCopilot = "sign-in-copilot";
    public const string SignInGh = "sign-in-gh";

    /// <summary>The device sign-in verbs, sent only from their own buttons with their own words (<see cref="DeviceSignInLogic"/>).</summary>
    public static readonly IReadOnlyList<string> SignInVerbs = [SignInCopilot, SignInGh];

    /// <summary>The verb that carries a Claude token sealed to the host (section 4a).</summary>
    public const string SignInClaude = "sign-in-claude";

    /// <summary>The verb that carries a fine-grained GitHub token sealed to the host, for gh, git and Copilot.</summary>
    public const string SignInGitHubToken = "sign-in-github-token";

    /// <summary>
    /// The verbs that carry a sealed token, each with exactly the fields it must carry, in order.
    /// A host refuses one with any field missing or added, so the app refuses it first.
    /// </summary>
    private static readonly Dictionary<string, string[]> SealedFields = new(StringComparer.Ordinal)
    {
        [SignInClaude] = ["epk", "ct"],
        [SignInGitHubToken] = ["epk", "ct"]
    };

    /// <summary>Each sealed verb's kind of token, for what the card says about the one this app last sent.</summary>
    private static readonly Dictionary<string, SealedTokenKind> SealedKinds = new(StringComparer.Ordinal)
    {
        [SignInClaude] = ClaudeTokenLogic.Kind,
        [SignInGitHubToken] = GitHubTokenLogic.Kind
    };

    public const string NeedsOperator = "Sending a command to a host needs operator access saved on this PC. Save it on Admin first.";
    public const string NoChannel = "This host has not reported its channel on the bus, so there is nowhere to send it a command. Nothing was signed or sent.";
    public const string NoSigningKey =
        "This PC has no key file for any of its site signers, so the app cannot ask a hardware key to sign a command here. Nothing was sent. " + SiteSignersLogic.RestoreWhere +
        " Or sign it on a PC that has the key's file in its .ssh folder: a command lasts five minutes, so it is not saved for signing elsewhere.";
    public const string NoSigningTool =
        @"The app cannot ask the hardware key to sign on this PC: it found no ssh-keygen validly signed by Microsoft in C:\Program Files\OpenSSH or in Windows' own System32\OpenSSH. Nothing was sent. Add it in Windows Settings > System > Optional features > OpenSSH Client.";
    public const string NotSigned =
        "The hardware key did not sign. Nothing was sent. If no prompt appeared, check that the right key is plugged in: the app asked for";
    public const string Changed =
        "The command that was signed is not byte for byte what the app composed. The signature was thrown away and nothing was sent.";

    /// <summary>A command signature, checked exactly as a fleet signature is, in words about a command.</summary>
    public static readonly SignaturePurpose Purpose = new(
        Namespace,
        WrongPurpose: "The signature was not made for a host command (namespace " + Namespace + "). Nothing was sent.",
        UnknownSigner: "The signature was made by a key that is not one of this PC's signer lines for host commands. Nothing was sent.",
        NotAHardwareKey: "A host command must be signed with one of the site's hardware keys (a YubiKey). This signature was made by another kind of key. Nothing was sent.",
        NoTouchAndPin: "The hardware key did not record both a touch and the PIN for this signature, which every host requires. Nothing was sent.",
        BadSignature: "The signature does not verify for the exact command the app composed. Nothing was sent.",
        NoTool: @"Windows' own ssh-keygen was not found (System32\OpenSSH\ssh-keygen.exe), so the signature could not be checked and nothing was sent. Add it in Windows Settings > System > Optional features > OpenSSH Client.",
        UntrustedTool: @"The ssh-keygen in System32\OpenSSH on this PC is not validly signed by Microsoft, so the app will not take its word that a signature verifies. Nothing was sent. Repair it in Windows Settings > System > Optional features > OpenSSH Client.");

    [GeneratedRegex(@"\A[0-9a-f]{32}\z")]
    private static partial Regex NonceForm();

    [GeneratedRegex(@"\A[a-z][a-z_]{0,31}\z")]
    private static partial Regex FieldName();

    /// <summary>A value the document can hold as it is: printable ASCII with nothing JSON would escape.</summary>
    [GeneratedRegex(@"\A[\x20-\x21\x23-\x5B\x5D-\x7E]*\z")]
    private static partial Regex PlainValue();

    /// <summary>
    /// Throws, in words, unless a command with this verb can be sent to this host on this channel.
    /// Checked before the question, so nothing is ever signed for a command that cannot go.
    /// </summary>
    public static void RequireSendable(string host, string verb, string channel)
    {
        RequireVerb(verb);
        RequireHost(host);
        if (channel.Length == 0) throw new InvalidOperationException(NoChannel);
    }

    /// <summary>The same for a verb that carries a sealed token, which only its own flow sends.</summary>
    public static void RequireSealedSendable(string host, string verb, string channel)
    {
        if (!SealedFields.ContainsKey(verb)) throw new InvalidOperationException($"\"{verb}\" is not a command this app sends to a host. Nothing was signed or sent.");
        RequireHost(host);
        if (channel.Length == 0) throw new InvalidOperationException(NoChannel);
    }

    /// <summary>The same for a device sign-in, which only its own buttons send.</summary>
    public static void RequireSignInSendable(string host, string verb, string channel)
    {
        DeviceSignInLogic.Require(verb);
        RequireHost(host);
        if (channel.Length == 0) throw new InvalidOperationException(NoChannel);
    }

    /// <summary>A sealed verb carries exactly its own fields, a device sign-in none; a plain verb is checked as it always was.</summary>
    private static void RequireDocumentVerb(string verb, IReadOnlyList<KeyValuePair<string, string>> extra)
    {
        if (SignInVerbs.Contains(verb, StringComparer.Ordinal))
        {
            if (extra.Count > 0) throw new InvalidOperationException($"A {verb} command carries no field of its own, so it is not signed.");
            return;
        }
        if (!SealedFields.TryGetValue(verb, out var fields))
        {
            RequireVerb(verb);
            return;
        }
        if (!extra.Select(field => field.Key).SequenceEqual(fields, StringComparer.Ordinal))
            throw new InvalidOperationException($"A {verb} command carries exactly the fields {string.Join(" and ", fields)}, so it is not signed.");
    }

    private static void RequireVerb(string verb)
    {
        if (!Verbs.Contains(verb, StringComparer.Ordinal)) throw new InvalidOperationException($"\"{verb}\" is not a command this app sends to a host. Nothing was signed or sent.");
    }

    private static void RequireHost(string host)
    {
        if (!FleetCompose.IsHostName(host)) throw new InvalidOperationException($"\"{host}\" is not a worker host's bus name, so no command is signed for it.");
    }

    /// <summary>A fresh 128-bit nonce from the system's cryptographic generator, as 32 lower-case hex.</summary>
    public static string NewNonce() => Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(16));

    /// <summary>A time as the document states it: UTC, to the second.</summary>
    public static string Time(DateTimeOffset time) =>
        time.UtcDateTime.ToString("yyyy'-'MM'-'dd'T'HH':'mm':'ss'Z'", CultureInfo.InvariantCulture);

    /// <summary>
    /// The exact bytes signed: one line of UTF-8 JSON, keys in the specification's order, no
    /// spaces, <c>expires_at</c> five minutes after <c>issued_at</c>. A verb that carries more (the
    /// sign-in verbs to come) passes its own fields in <paramref name="extra"/>, which follow in
    /// the order given. Every value is checked to need no escaping, so what is signed is exactly
    /// what the operator was told.
    /// </summary>
    public static byte[] Document(string host, string verb, string nonce, DateTimeOffset issuedAt, IEnumerable<KeyValuePair<string, string>>? extra = null)
    {
        var fields = (extra ?? []).ToList();
        RequireDocumentVerb(verb, fields);
        var written = Fixed(host, verb, nonce, issuedAt);
        written.AddRange(fields.Select(field => Field(field.Key, field.Value)));
        return Bytes(written);
    }

    /// <summary>The fields every command starts with, in the specification's order, once the host and nonce are checked.</summary>
    private static List<string> Fixed(string host, string verb, string nonce, DateTimeOffset issuedAt)
    {
        RequireHost(host);
        if (!NonceForm().IsMatch(nonce)) throw new InvalidOperationException("A command's nonce must be 32 lower-case hex characters.");
        return
        [
            $"\"v\":{Version}", Field("type", Type), Field("host", host), Field("verb", verb), Field("nonce", nonce),
            Field("issued_at", Time(issuedAt)), Field("expires_at", Time(issuedAt + Lifetime))
        ];
    }

    /// <summary>The written fields as one line of UTF-8 JSON, refused over the size a host reads.</summary>
    private static byte[] Bytes(IEnumerable<string> written)
    {
        var bytes = Encoding.UTF8.GetBytes("{" + string.Join(",", written) + "}");
        return bytes.Length <= MaxBytes
            ? bytes
            : throw new InvalidOperationException($"The command is {bytes.Length:N0} bytes. A host reads at most {MaxBytes:N0}, so it is not signed.");
    }

    /// <summary>
    /// The exact bytes signed to stop one running task: the fixed fields, then <c>task_id</c>,
    /// <c>worker</c> and <c>launched_at</c>, the last a JSON integer. Nothing else is added. The
    /// three are refused here, before any key is asked, unless each is in its form.
    /// </summary>
    public static byte[] StopDocument(string host, string nonce, DateTimeOffset issuedAt, StopTarget? target)
    {
        var stop = StopWorkerLogic.Require(target);
        var written = Fixed(host, StopWorkerLogic.Verb, nonce, issuedAt);
        written.Add(Field("task_id", stop.TaskId));
        written.Add(Field("worker", stop.Worker));
        written.Add($"\"launched_at\":{stop.LaunchedAt.ToString(CultureInfo.InvariantCulture)}");
        return Bytes(written);
    }

    /// <summary>Throws, in words, unless a stop of this task can be sent to this host on this channel.</summary>
    public static StopTarget RequireStopSendable(string host, string channel, StopTarget? target)
    {
        var stop = StopWorkerLogic.Require(target);
        RequireHost(host);
        return channel.Length > 0 ? stop : throw new InvalidOperationException(NoChannel);
    }

    /// <summary>A new command to stop one task, issued now to the whole second, with a fresh request id.</summary>
    public static HostCommand ComposeStop(string agentId, string host, string channel, DateTimeOffset now, string nonce, StopTarget? target)
    {
        var stop = RequireStopSendable(host, channel, target);
        var issued = new DateTimeOffset(now.UtcTicks - now.UtcTicks % TimeSpan.TicksPerSecond, TimeSpan.Zero);
        return new HostCommand(agentId, host, StopWorkerLogic.Verb, channel, nonce, issued, issued + Lifetime, StopDocument(host, nonce, issued, stop), Guid.NewGuid().ToString("D"));
    }

    /// <summary>The verb that tells a drained host to tidy itself away (B-30, host-offboarding.md §2b).</summary>
    public const string Offboard = "offboard";

    /// <summary>
    /// The exact bytes signed to tell a host to tidy itself away: the fixed fields, then
    /// <c>record</c>, the removal record's id (contracts/host-command/offboard-composed.json).
    /// Only the removal page sends it, so neither <see cref="Document"/> nor a card's buttons can.
    /// </summary>
    public static byte[] OffboardDocument(string host, string nonce, DateTimeOffset issuedAt, string record)
    {
        if (!RecordForm().IsMatch(record)) throw new InvalidOperationException("The removal record's id isn't in its form, so no offboard command is signed.");
        var written = Fixed(host, Offboard, nonce, issuedAt);
        written.Add(Field("record", record));
        return Bytes(written);
    }

    /// <summary>A new offboard command for one host and one removal record, issued now to the whole second.</summary>
    public static HostCommand ComposeOffboard(string agentId, string host, string channel, DateTimeOffset now, string nonce, string record)
    {
        RequireHost(host);
        if (channel.Length == 0) throw new InvalidOperationException(NoChannel);
        var issued = new DateTimeOffset(now.UtcTicks - now.UtcTicks % TimeSpan.TicksPerSecond, TimeSpan.Zero);
        return new HostCommand(agentId, host, Offboard, channel, nonce, issued, issued + Lifetime, OffboardDocument(host, nonce, issued, record), Guid.NewGuid().ToString("D"));
    }

    [GeneratedRegex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", RegexOptions.CultureInvariant)]
    private static partial Regex RecordForm();

    private static string Field(string name, string value)
    {
        if (!FieldName().IsMatch(name) || !PlainValue().IsMatch(value)) throw new InvalidOperationException($"The command's field \"{name}\" cannot be written exactly as it is, so it is not signed.");
        return $"\"{name}\":\"{value}\"";
    }

    /// <summary>
    /// A new command for one host, issued now to the whole second, with a fresh request id. A
    /// sealed verb passes its sealed fields in <paramref name="extra"/>.
    /// </summary>
    public static HostCommand Compose(string agentId, string host, string verb, string channel, DateTimeOffset now, string nonce, IEnumerable<KeyValuePair<string, string>>? extra = null)
    {
        if (SealedFields.ContainsKey(verb)) RequireSealedSendable(host, verb, channel);
        else if (SignInVerbs.Contains(verb, StringComparer.Ordinal)) RequireSignInSendable(host, verb, channel);
        else RequireSendable(host, verb, channel);
        var issued = new DateTimeOffset(now.UtcTicks - now.UtcTicks % TimeSpan.TicksPerSecond, TimeSpan.Zero);
        return new HostCommand(agentId, host, verb, channel, nonce, issued, issued + Lifetime, Document(host, verb, nonce, issued, extra), Guid.NewGuid().ToString("D"));
    }

    /// <summary>The button's words for a verb.</summary>
    public static string Label(string verb) => verb.Length == 0 ? verb : char.ToUpperInvariant(verb[0]) + verb[1..];

    private static readonly Dictionary<string, string> Effects = new(StringComparer.Ordinal)
    {
        ["pause"] = "Workers that are running carry on. It takes no new work until you resume it.",
        ["resume"] = "It starts taking new work again.",
        ["drain"] = "It takes no new work. Workers that are running carry on, and when the last one ends the host stays running and paused, so you can resume it from here.",
        ["update"] = "It installs the newest release signed by the project, as soon as no worker is running. The app cannot choose a version: the host takes only what the project signed."
    };

    /// <summary>What the verb does, in the operator's words.</summary>
    internal static string Effect(string verb)
    {
        RequireVerb(verb);
        return Effects[verb];
    }

    /// <summary>The name the operator knows the host by, with its bus name when that is different.</summary>
    internal static string HostLabel(string name, string host) =>
        name.Length == 0 || name == host ? host : $"{name} ({host})";

    /// <summary>The question before anything is signed: what will happen, and what the app will ask for.</summary>
    public static string Question(string verb, string name, string host, string channel, SigningKey key) => string.Join("\n",
    [
        $"{Label(verb)} host {HostLabel(name, host)}?",
        "",
        Effect(verb),
        "",
        $"Your hardware key signs this one command, for this host only. Windows will ask for the key's PIN and a touch, then Windows Hello, and the app sends it to the host's channel #{channel}. It can be used for five minutes.",
        "",
        $"Key:  {key.Signer.Fingerprint}"
    ]);

    public static string Caption(string verb) => $"{Label(verb)} a host";

    public static string HelloPrompt(HostCommand command) => $"Send the command to {command.Verb} {command.Host}";

    /// <summary>The question before a command that was signed but not taken by the bus is sent again, unchanged.</summary>
    public static string ResendQuestion(HostCommand command) =>
        $"Send the signed command to {command.Verb} {command.Host} again?\n\n" +
        $"The bus did not take it the first time. It is the same command, so the host carries it out at most once, and it can be used until {Clock(command.ExpiresAt)}.";

    /// <summary>Whether a signed command can be sent again instead of a new one being signed: same verb, not yet taken, still time left.</summary>
    public static bool CanResend(SignedHostCommand? signed, string verb, DateTimeOffset now) =>
        signed is { Posted: false } && signed.Command.Verb == verb && signed.Command.ExpiresAt - now >= ResendMargin;

    public static string NotSentText(HostCommand command) =>
        $"The command to {command.Verb} {command.Host} was signed but the bus did not take it. Press {Label(command.Verb)} again before {Clock(command.ExpiresAt)} to send the same command.";

    private static string Clock(DateTimeOffset time) => time.ToLocalTime().ToString("HH:mm:ss", CultureInfo.InvariantCulture);

    /// <summary>
    /// The host's answer, in words, or null when <paramref name="last"/> is not about this
    /// command. Only the nonce this app issued counts: a host's report about any other command, or
    /// one naming another verb, is ignored. A host refusing an unknown verb reports no verb.
    /// </summary>
    public static string? Answer(HostCommand sent, HostLastCommand? last)
    {
        if (!IsAbout(sent, last)) return null;
        return last!.Result switch
        {
            "done" => Dones[sent.Verb],
            "refused" => $"The host refused the command to {sent.Verb}: {ReasonText(last.Reason)}",
            _ => $"The host answered \"{last.Result}\" to the command to {sent.Verb}."
        };
    }

    /// <summary>Whether the host's report is about this command: its nonce, and its verb when it names one.</summary>
    internal static bool IsAbout(HostCommand sent, HostLastCommand? last) =>
        last is not null && last.Nonce == sent.Nonce && (last.Verb.Length == 0 || last.Verb == sent.Verb);

    private static readonly Dictionary<string, string> Dones = new(StringComparer.Ordinal)
    {
        ["pause"] = "The host paused. Workers that were running carry on; it takes no new work until you resume it.",
        ["resume"] = "The host resumed and takes new work again.",
        ["drain"] = "The host is draining: no new work, and it stays running and paused when its last worker ends.",
        ["update"] = "The host took the update: it installs the newest release signed by the project as soon as no worker is running.",
        [Offboard] = "The host took the offboard command: it is tidying itself away and reports when it has finished."
    };

    /// <summary>Every reason a host gives for refusing a command (section 4), in words.</summary>
    internal static readonly IReadOnlyDictionary<string, string> Reasons = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["bad-signature"] = "the signature did not verify against the keys the host trusts for commands. The host may not have this hardware key, or not for commands; it is given its keys when it is installed.",
        ["not-this-host"] = "the command was for another host.",
        ["expired"] = "it had expired before the host read it. Send it again.",
        ["bad-time"] = "its times do not fit the host's clock. Check the host PC's clock (Windows Settings > Time & language > Date & time, Sync now), then send it again.",
        ["replayed"] = "the host has already carried out a command with this nonce, and never carries one out twice.",
        ["bad-verb"] = "the host does not know this command. It may need an update first.",
        ["unknown-field"] = "the command held a field the host does not accept.",
        ["duplicate-key"] = "the command named one of its fields twice.",
        ["bad-document"] = "the host could not read the command.",
        ["not-drained"] = "it isn't drained yet: it is still running or holding work. Drain it first and wait until no worker is busy.",
        ["offboarding"] = "it is being removed, so it takes no command but the removal's own.",
        ["already-offboarding"] = "it is already tidying itself away for a removal. Look for its report instead of sending the command again.",
        [""] = "it gave no reason."
    };

    /// <summary>A host's reason for refusing, in words. One this version does not know is shown as the host sent it.</summary>
    public static string ReasonText(string reason) =>
        Reasons.TryGetValue(reason, out var words) ? words : $"it gave the reason \"{reason}\", which this version of the app does not know.";

    public static string WaitingText(HostCommand command) =>
        $"Sent the command to {command.Verb}, waiting for the host to answer. It can be used until {Clock(command.ExpiresAt)}.";

    public static string ExpiredText(HostCommand command) =>
        $"No answer from the host to the command to {command.Verb} before it expired at {Clock(command.ExpiresAt)}. " +
        "The host may be off or not reaching the bus, or its clock may be wrong; a host also cannot say which command it refused when it could not read the command or its signature. " +
        "That command can no longer be used: send it again if it is still wanted.";

    /// <summary>What the card says about the command this app last sent to the host: nothing, not sent, waiting, the answer, or expired.</summary>
    public static string Progress(SignedHostCommand? signed, HostLastCommand? last, DateTimeOffset now)
    {
        if (signed is null) return string.Empty;
        var command = signed.Command;
        if (!signed.Posted) return NotSentText(command);
        if (Answer(command, last) is { } answer) return answer;
        return now < command.ExpiresAt ? WaitingText(command) : ExpiredText(command);
    }

    /// <summary>
    /// Puts the commands on a card: offered only with operator access and a channel the host
    /// reported, and the progress of the one this app last sent to that host.
    /// </summary>
    public static void Offer(HostCard card, bool operatorAccess, SignedHostCommand? signed, DateTimeOffset now)
    {
        card.CanCommand = operatorAccess && card.Channel.Length > 0;
        card.CommandText = signed is not null && SealedKinds.TryGetValue(signed.Command.Verb, out var kind)
            ? SealedSignIn.Progress(kind, signed, card, now)
            : Progress(signed, card.LastCommand, now);
    }
}
