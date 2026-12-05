using System.Globalization;

namespace StruggleBusMonitor;

/// <summary>What a host said in its <c>host-offboarded</c> event: counts and one code, nothing else.</summary>
/// <remarks><see cref="SignOuts"/> is how many sign-outs the host tried: the event's <c>sign_outs</c>, or
/// <see cref="HostOffboardLogic.DefaultSignOuts"/> from a host that doesn't send it.</remarks>
public sealed record HostOffboarded(int UnsavedFolders, int UncheckedFolders, int AgentsRetired, int AgentsUnconfirmed, int KvDeleted, int SignedOut, string SignOutFailed, int SignOuts = HostOffboardLogic.DefaultSignOuts);

/// <summary>
/// The <c>host-tidy</c> step of a removal (worker-host/docs/host-offboarding.md §2b and §3 step 3):
/// the signed <c>offboard</c> command, offered only once the host is drained, and the host's
/// <c>host-offboarded</c> event read from the admin event log. The step is done only when every
/// agent the host held is confirmed retired and every sign-out it tried took.
/// </summary>
internal static class HostOffboardLogic
{
    public const string Event = "host-offboarded";
    public const string Step = "host-tidy";

    /// <summary>
    /// How many sign-outs a host made before it said so itself (<c>sign_outs</c>, bus PR 310): gh,
    /// Copilot, Claude and its GitHub token. A host with more engines (Codex, B-111) sends its own count.
    /// </summary>
    public const int DefaultSignOuts = 4;

    /// <summary>
    /// The fewest sign-outs an event may claim: every host tries at least gh, Copilot, Claude and its
    /// GitHub token, so fewer would let a host call itself clean having tried less (u64-security 35964).
    /// </summary>
    public const int MinSignOuts = DefaultSignOuts;

    /// <summary>The most sign-outs an event may claim; a larger <c>sign_outs</c> is not believed.</summary>
    public const int MaxSignOuts = 32;

    public const string Caption = "Tell a host to tidy itself away";

    public const string Effect =
        "The host takes no more work, ever. It reports any unsaved work in its worker folders, retires its workers' agents, deletes its own stored keys, " +
        "signs out of gh, Copilot, Claude and its GitHub token, then says on the bus that it has finished. It can't be undone: the removal goes on from there.";

    public const string DrainFirst = "Drain it first: the host refuses to tidy itself until it is drained.";

    public const string Waiting = "Waiting for the host's host-offboarded event. Check again in a minute or two.";

    public const string NotSent = "The offboard command was signed but the bus did not take it, so the host hasn't seen it. Press the button again to sign a new one.";

    private static readonly Dictionary<string, string> SignOutWords = new(StringComparer.Ordinal)
    {
        ["gh"] = "gh sign-out didn't take",
        ["copilot"] = "Copilot sign-out didn't take",
        ["claude"] = "Claude sign-out didn't take",
        ["github-token"] = "the GitHub token wasn't removed",
        ["codex"] = "Codex sign-out didn't take"
    };

    /// <summary>The question before anything is signed.</summary>
    public static string Question(string host, string channel, string record, SigningKey key) => string.Join("\n",
    [
        $"Tell host {host} to tidy itself away?",
        "",
        Effect,
        "",
        $"The command names removal record {record}. Your hardware key signs this one command, for this host only. Windows will ask for the key's PIN and a touch, then Windows Hello, " +
        $"and the app sends it to the host's channel #{channel}. It can be used for five minutes.",
        "",
        $"Key:  {key.Signer.Fingerprint}"
    ]);

    public static string HelloPrompt(string host) => $"Send the command to offboard {host}";

    /// <summary>The offboard command is offered only once the record says the host is drained.</summary>
    public static bool Offered(RemovalRecord record) => record.Outcomes.GetValueOrDefault("drain") == HostRemovalLogic.Done;

    /// <summary>The newest <c>host-offboarded</c> event from this host about this record; null when there is none yet.</summary>
    public static HostOffboarded? Find(BusLog log, string agent, string record) =>
        log.Entries
            .Where(entry => entry is { Source: "host", Event: Event } && entry.Subject == agent)
            .Select(entry => Fields(entry.Detail))
            .Where(fields => fields.GetValueOrDefault("record") == record)
            .Select(Read)
            .FirstOrDefault(found => found is not null);

    /// <summary>The event's <c>name=value</c> pairs, as the bus writes an event's detail.</summary>
    internal static Dictionary<string, string> Fields(string detail)
    {
        var fields = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var part in detail.Split(' ', StringSplitOptions.RemoveEmptyEntries))
        {
            var equals = part.IndexOf('=');
            if (equals > 0) fields.TryAdd(part[..equals], part[(equals + 1)..]);
        }
        return fields;
    }

    private static HostOffboarded? Read(Dictionary<string, string> fields)
    {
        var counts = new[] { "unsaved_folders", "unchecked_folders", "agents_retired", "agents_unconfirmed", "kv_deleted", "signed_out" }
            .Select(name => Count(fields.GetValueOrDefault(name))).ToArray();
        if (counts.Any(count => count is null)) return null;
        var tried = SignOutsTried(fields.GetValueOrDefault("sign_outs"));
        if (tried is null) return null;
        return new HostOffboarded(counts[0]!.Value, counts[1]!.Value, counts[2]!.Value, counts[3]!.Value, counts[4]!.Value, counts[5]!.Value,
            fields.GetValueOrDefault("sign_out_failed") ?? string.Empty, tried.Value);
    }

    /// <summary>The event's <c>sign_outs</c>: the default when absent, null (unreadable) when it isn't <see cref="MinSignOuts"/> to <see cref="MaxSignOuts"/>.</summary>
    private static int? SignOutsTried(string? text) =>
        text is null ? DefaultSignOuts : Count(text) is { } count && count is >= MinSignOuts and <= MaxSignOuts ? count : null;

    private static int? Count(string? text) =>
        int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out var count) && count <= 1_000_000 ? count : null;

    /// <summary>Done only with every agent confirmed retired and every sign-out it tried; failed otherwise.</summary>
    public static string Outcome(HostOffboarded tidy) =>
        tidy.AgentsUnconfirmed == 0 && tidy.SignedOut == tidy.SignOuts ? HostRemovalLogic.Done : HostRemovalLogic.Failed;

    /// <summary>What didn't take, in plain words; empty when the tidy is done.</summary>
    public static string Note(HostOffboarded tidy)
    {
        var problems = new List<string>();
        if (tidy.AgentsUnconfirmed > 0)
            problems.Add($"{tidy.AgentsUnconfirmed} agent{Plural(tidy.AgentsUnconfirmed)} not confirmed retired");
        if (tidy.SignedOut != tidy.SignOuts) problems.Add(SignOutProblem(tidy));
        return problems.Count == 0 ? string.Empty : string.Join("; ", problems) + ".";
    }

    private static string SignOutProblem(HostOffboarded tidy) =>
        SignOutWords.TryGetValue(tidy.SignOutFailed, out var words)
            ? $"{words} ({tidy.SignedOut} of {tidy.SignOuts} signed out)"
            : $"{Math.Max(tidy.SignOuts - tidy.SignedOut, 0)} of {tidy.SignOuts} sign-outs didn't take";

    private static string Plural(int count) => count == 1 ? "" : "s";

    /// <summary>What the row says after a check: the host's refusal on its own, or its answer and that the App is still waiting.</summary>
    public static string CheckNote(HostCommand? sent, HostLastCommand? last) =>
        Refused(sent, last) ? HostCommandLogic.Answer(sent!, last)! : WaitingNote(sent, last);

    /// <summary>What the row says while the App waits: the host's answer to the command, when it has given one.</summary>
    public static string WaitingNote(HostCommand? sent, HostLastCommand? last) =>
        sent is not null && HostCommandLogic.Answer(sent, last) is { } answer ? answer + " " + Waiting : Waiting;

    /// <summary>A refusal that means the command isn't being carried out, so the row offers it again; already-offboarding keeps waiting.</summary>
    public static bool Refused(HostCommand? sent, HostLastCommand? last) =>
        sent is not null && HostCommandLogic.IsAbout(sent, last) && last!.Result == "refused" && last.Reason != "already-offboarding";
}
