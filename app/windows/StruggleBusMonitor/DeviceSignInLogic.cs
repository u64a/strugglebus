using System.Globalization;
using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>
/// The one-time code a host reported in its sign-in (<c>sign_in.code</c> and
/// <c>sign_in.expires_at</c>, admin only), exactly as it reported them. Never shown, logged or
/// kept unless <see cref="DeviceSignInLogic"/> says the code is for a command this app sent.
/// </summary>
public sealed record HostDeviceCode(string Code, string ExpiresAt);

/// <summary>One of the two tools a host signs itself in to with a device code.</summary>
/// <param name="Verb">The command that starts it.</param>
/// <param name="Tool">What the host names in <c>sign_in.tool</c>.</param>
/// <param name="Program">The name GitHub shows when the code is approved.</param>
/// <param name="Short">What the button and the sentences call it.</param>
/// <param name="Done">What the details say when the host is signed in.</param>
/// <param name="Grants">What the sign-in gives the host, said beside its button before it is pressed, in its question, and beside its code.</param>
internal sealed record DeviceSignInTool(string Verb, string Tool, string Program, string Short, string Done, string Grants);

/// <summary>
/// What the details say about a device sign-in. <see cref="Code"/> is empty unless the code may be
/// shown; <see cref="Dropped"/> is the line for the app's log when a code was not shown, without
/// the code; <see cref="ClearAt"/> is when a shown code must leave the screen.
/// </summary>
internal sealed record DeviceSignInView(
    string Text, string Code = "", string CodeFor = "", string TimeLeft = "", string RetryVerb = "", string Dropped = "", DateTimeOffset? ClearAt = null, string Grants = "")
{
    public static readonly DeviceSignInView None = new(string.Empty);
}

/// <summary>
/// Signing a host in to Copilot or to GitHub (gh and git) with a device code
/// (worker-host/docs/app-host-integration.md, section 4a, "gh and Copilot: a device code shown only
/// to the person who asked"). The app sends a signed <c>sign-in-copilot</c> or <c>sign-in-gh</c>
/// with no fields; the host runs the tool's own device sign-in and reports the code in its status.
/// <para>
/// The code is shown only for the command this app sent, by its nonce, for at most fifteen minutes
/// after it was issued and never past the code's own expiry. Any other code is not shown, and the
/// app's log says one was dropped, without the code. The only address offered is
/// <see cref="DevicePage"/>, this app's own constant.
/// </para>
/// </summary>
internal static partial class DeviceSignInLogic
{
    /// <summary>GitHub's page for approving a device code. A constant: nothing from the host is ever opened.</summary>
    public const string DevicePage = "https://github.com/login/device";

    /// <summary>Shown beside every code, word for word (section 4a, rule 4).</summary>
    public const string Approve = "Approve only at " + DevicePage + ", and check GitHub names GitHub CLI or GitHub Copilot";

    /// <summary>How long this app remembers the nonce of a sign-in it sent, and the longest a code is shown after it.</summary>
    public static readonly TimeSpan NonceLife = TimeSpan.FromMinutes(15);

    // What each sign-in grants, in the security reviewer's words (bus-dev's note 30771 on B-93). No
    // permission scope is named: GitHub may change them.
    public static readonly DeviceSignInTool Copilot = new(
        HostCommandLogic.SignInCopilot, "copilot", "GitHub Copilot", "Copilot", "This host is signed in to Copilot.",
        "Signing in gives this host your GitHub account's Copilot sign-in. That sign-in is not limited to Copilot: it can also read and change every repository your account can reach, private ones included. " +
        "Every worker on this host can use it. To take it back, remove \"GitHub Copilot CLI\" under Authorized OAuth Apps in your GitHub settings.");

    public static readonly DeviceSignInTool GitHub = new(
        HostCommandLogic.SignInGh, "gh", "GitHub CLI", "GitHub", "This host is signed in to GitHub. gh and git on it use the account you approved.",
        "Signing in gives this host your GitHub account's GitHub CLI sign-in. It grants what the GitHub CLI asks for, repositories included: it can read and change every repository your account can reach, private ones included. " +
        "Every worker on this host can use it. To take it back, remove \"GitHub CLI\" under Authorized OAuth Apps in your GitHub settings.");

    private static readonly DeviceSignInTool[] Tools = [Copilot, GitHub];

    public const string Waiting = "Waiting for the host to start the sign-in.";

    public const string AnotherConsole = "Another console started a sign-in on this host. Its code is shown only on the console that asked for it.";

    public const string BadCode = "The host reported a code that is not in GitHub's form, so it is not shown. Try again; if it happens again, check the host.";

    public const string Expired = "The code ran out before it was approved on GitHub. Try again for a new code.";

    public const string OpenPageFailed = "Windows could not open a browser. The address is " + DevicePage;

    /// <summary>GitHub's form for a device code: four capital letters or digits, a hyphen, four more.</summary>
    [GeneratedRegex(@"\A[A-Z0-9]{4}-[A-Z0-9]{4}\z")]
    private static partial Regex CodeForm();

    /// <summary>A reason a host gives that is safe to repeat in a sentence.</summary>
    [GeneratedRegex(@"\A[a-z0-9-]{1,40}\z")]
    private static partial Regex ReasonForm();

    public static bool IsCode(string code) => CodeForm().IsMatch(code);

    /// <summary>The tool a verb signs in to, or null for any other verb.</summary>
    public static DeviceSignInTool? ForVerb(string verb) => Tools.FirstOrDefault(tool => tool.Verb == verb);

    /// <summary>The tool a host names in its status, or null for any other (a sealed token's, say).</summary>
    private static DeviceSignInTool? ForTool(string tool) => Tools.FirstOrDefault(known => known.Tool == tool);

    /// <summary>Throws, in words, unless the verb is one of the two device sign-ins.</summary>
    public static DeviceSignInTool Require(string verb) =>
        ForVerb(verb) ?? throw new InvalidOperationException($"\"{verb}\" is not a command this app sends to a host. Nothing was signed or sent.");

    /// <summary>Whether this app still remembers the sign-in it sent: fifteen minutes from when it was issued.</summary>
    public static bool Remembered(HostCommand sent, DateTimeOffset now) => now - sent.IssuedAt < NonceLife;

    /// <summary>The question before anything is signed: which host, what it will do, and what the app will ask for.</summary>
    public static string Question(DeviceSignInTool tool, string name, string host, string channel, SigningKey key) => string.Join("\n",
    [
        $"Sign host {HostCommandLogic.HostLabel(name, host)} in to {tool.Short}?",
        "",
        $"The host starts {tool.Program}'s own sign-in and reports a one-time code. This app shows it here, and you approve it on GitHub with the account the host should use. A sign-in still running on the host is stopped.",
        "",
        tool.Grants,
        "",
        $"Your hardware key signs this one command, for this host only. Windows will ask for the key's PIN and a touch, then Windows Hello, and the app sends it to the host's channel #{channel}. It can be used for five minutes.",
        "",
        $"Key:  {key.Signer.Fingerprint}"
    ]);

    public static string Caption(DeviceSignInTool tool) => $"Sign a host in to {tool.Short}";

    public static string HelloPrompt(DeviceSignInTool tool, HostCommand command) => $"Send the command to sign {command.Host} in to {tool.Short}";

    public static string NotSentText(HostCommand command) =>
        $"The command to sign {command.Host} in was signed but the bus did not take it. Nothing reached the host. Try again to send a new one.";

    private static string NoAnswerText(HostCommand command) =>
        $"No answer from the host before the command expired at {Clock(command.ExpiresAt)}. " +
        "The host may be off or not reaching the bus, or its clock may be wrong, or it may need an update to know this command. Try again if it is still needed.";

    /// <summary>Each reason a host gives for a failed sign-in (section 4a, as built), in a person's words.</summary>
    private static readonly Dictionary<string, Func<DeviceSignInTool, string>> Reasons = new(StringComparer.Ordinal)
    {
        ["unexpected-prompt"] = tool => $"The sign-in stopped: {tool.Program} showed something other than GitHub's usual sign-in prompt, so the host ended it without showing a code. Try again; if it happens again, check {tool.Program} on the host.",
        ["no-code"] = tool => $"The sign-in stopped: {tool.Program} did not give a code within a minute. Try again; if it happens again, check {tool.Program} is installed and up to date on the host.",
        ["expired"] = _ => "The code ran out before it was approved on GitHub, so the host stopped the sign-in. Try again for a new code.",
        ["tool-exit"] = tool => $"The sign-in did not finish: {tool.Program} stopped after giving the code. It may have been cancelled or refused on GitHub. Try again.",
        ["setup-git"] = _ => "GitHub CLI signed in, but setting it up as git's sign-in failed, so git on this host may not reach GitHub. Try again; if it happens again, check the host.",
        ["replaced"] = _ => "This sign-in was stopped because another one started on this host. Try again if this host still needs it.",
        ["not-started"] = tool => $"The host could not start {tool.Program}. It may not be installed there. Install it on the host, then try again."
    };

    /// <summary>Why a host's sign-in failed, in a person's words. A reason this version does not know is repeated only when it is a plain code.</summary>
    internal static string Failed(DeviceSignInTool tool, string reason)
    {
        if (Reasons.TryGetValue(reason, out var words)) return words(tool);
        return ReasonForm().IsMatch(reason)
            ? $"The sign-in failed (the host said \"{reason}\"). Try again; if it keeps failing, check the host."
            : "The sign-in failed, and the host gave no reason this app can show. Try again; if it keeps failing, check the host.";
    }

    /// <summary>How long a shown code has left, to the minute, and the time it runs out.</summary>
    internal static string TimeLeft(DateTimeOffset until, DateTimeOffset now)
    {
        var minutes = (int)Math.Ceiling((until - now).TotalMinutes);
        var left = minutes <= 1 ? "less than a minute" : $"about {minutes} more minutes";
        return $"The code works for {left}, until {Clock(until)}.";
    }

    /// <summary>How long to wait before looking again to take a shown code away: until it runs out, and a second more.</summary>
    internal static TimeSpan Wait(DateTimeOffset until, DateTimeOffset now) =>
        (until > now ? until - now : TimeSpan.Zero) + TimeSpan.FromSeconds(1);

    private static string Clock(DateTimeOffset time) => time.ToLocalTime().ToString("HH:mm:ss", CultureInfo.InvariantCulture);

    private static string DroppedLine(string host, string why) =>
        $"Host {host} reported a sign-in code {why}. It was not shown.";

    /// <summary>
    /// What the details say about the host's device sign-in, given the sign-in this app last sent
    /// it (if any) and what the host last reported. The code is in the answer only when the host's
    /// nonce is the one this app sent, under fifteen minutes ago, for the same tool, in GitHub's
    /// form and before it runs out.
    /// </summary>
    public static DeviceSignInView View(SignedHostCommand? signed, HostSignIn? signIn, HostDeviceCode? code, HostLastCommand? last, string hostLabel, DateTimeOffset now)
    {
        if (signed is null || !Remembered(signed.Command, now)) return Unasked(signIn, code, hostLabel);
        var command = signed.Command;
        var tool = Require(command.Verb);
        if (!signed.Posted) return new DeviceSignInView(NotSentText(command), RetryVerb: tool.Verb);
        return IsAbout(command, tool, signIn)
            ? Answer(command, tool, signIn!, code, hostLabel, now)
            : NoAnswer(command, tool, signIn, code, last, hostLabel, now);
    }

    private static bool IsAbout(HostCommand command, DeviceSignInTool tool, HostSignIn? signIn) =>
        signIn is not null && signIn.Nonce == command.Nonce && signIn.Tool == tool.Tool;

    /// <summary>A device sign-in still running on the host: starting, or showing a code.</summary>
    private static bool IsLive(HostSignIn? signIn) =>
        signIn is { State: "starting" or "code" } && ForTool(signIn.Tool) is not null;

    /// <summary>This app sent nothing it remembers: a sign-in running there is another console's, and its code is never shown.</summary>
    private static DeviceSignInView Unasked(HostSignIn? signIn, HostDeviceCode? code, string hostLabel) =>
        IsLive(signIn) ? new DeviceSignInView(AnotherConsole, Dropped: Foreign(code, hostLabel)) : DeviceSignInView.None;

    private static string Foreign(HostDeviceCode? code, string hostLabel) =>
        code is null ? string.Empty : DroppedLine(hostLabel, "for a command this PC did not send");

    /// <summary>The host's word on the sign-in this app sent.</summary>
    private static DeviceSignInView Answer(HostCommand command, DeviceSignInTool tool, HostSignIn signIn, HostDeviceCode? code, string hostLabel, DateTimeOffset now) =>
        signIn.State switch
        {
            "code" => Code(command, tool, code, hostLabel, now),
            "done" => new DeviceSignInView(tool.Done),
            "failed" => new DeviceSignInView(Failed(tool, signIn.Reason), RetryVerb: tool.Verb),
            _ => new DeviceSignInView(Waiting)
        };

    /// <summary>The code, if it is in GitHub's form and has time left; it runs out at its own expiry or fifteen minutes after the command, whichever is first.</summary>
    private static DeviceSignInView Code(HostCommand command, DeviceSignInTool tool, HostDeviceCode? code, string hostLabel, DateTimeOffset now)
    {
        if (code is null || !IsCode(code.Code))
            return new DeviceSignInView(BadCode, RetryVerb: tool.Verb, Dropped: DroppedLine(hostLabel, "that is not in GitHub's form"));
        var until = Until(command, code);
        if (now >= until) return new DeviceSignInView(Expired, RetryVerb: tool.Verb);
        return new DeviceSignInView(
            $"Enter this code on GitHub to sign the host in to {tool.Short}.",
            Code: code.Code,
            CodeFor: $"{tool.Program} on host {hostLabel}",
            TimeLeft: TimeLeft(until, now),
            ClearAt: until,
            Grants: tool.Grants);
    }

    private static DateTimeOffset Until(HostCommand command, HostDeviceCode code)
    {
        var cap = command.IssuedAt + NonceLife;
        return DateTimeOffset.TryParse(code.ExpiresAt, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var expires) && expires < cap
            ? expires
            : cap;
    }

    /// <summary>Nothing the host reports is about the sign-in this app sent: a refusal, another console's sign-in, the wait, or no answer in time.</summary>
    private static DeviceSignInView NoAnswer(HostCommand command, DeviceSignInTool tool, HostSignIn? signIn, HostDeviceCode? code, HostLastCommand? last, string hostLabel, DateTimeOffset now)
    {
        if (Refused(command, last)) return new DeviceSignInView(RefusedText(tool, last!), RetryVerb: tool.Verb);
        if (IsLive(signIn)) return new DeviceSignInView(AnotherConsole, RetryVerb: tool.Verb, Dropped: Foreign(code, hostLabel));
        return now < command.ExpiresAt
            ? new DeviceSignInView(Waiting)
            : new DeviceSignInView(NoAnswerText(command), RetryVerb: tool.Verb);
    }

    private static bool Refused(HostCommand command, HostLastCommand? last) =>
        last is { Result: "refused" } && last.Nonce == command.Nonce;

    private static string RefusedText(DeviceSignInTool tool, HostLastCommand last) =>
        $"The host refused the command to sign in to {tool.Short}: {HostCommandLogic.ReasonText(last.Reason)}";

    /// <summary>
    /// Puts the sign-in on a card, and lets go of the host's code unless it is shown: a code that
    /// is not shown is kept nowhere.
    /// </summary>
    public static DeviceSignInView Offer(HostCard card, SignedHostCommand? signed, DateTimeOffset now)
    {
        var view = View(signed, card.SignIn, card.DeviceCode, card.LastCommand, HostCommandLogic.HostLabel(card.Name, card.Agent), now);
        if (view.Code.Length == 0) card.DeviceCode = null;
        card.SignInText = view.Text;
        card.SignInCode = view.Code;
        card.SignInCodeFor = view.CodeFor;
        card.SignInTimeLeft = view.TimeLeft;
        card.SignInRetryVerb = view.RetryVerb;
        card.SignInGrants = view.Grants;
        return view;
    }
}

/// <summary>What the details show of a device sign-in. Set only by <see cref="DeviceSignInLogic.Offer"/>.</summary>
public sealed partial class HostCard
{
    /// <summary>The code the host reported, until the app has decided whether it may be shown. Null after, unless it is shown.</summary>
    public HostDeviceCode? DeviceCode { get; set; }

    public string SignInText { get; set; } = string.Empty;
    public bool HasSignInText => SignInText.Length > 0;

    /// <summary>The code, for the command this app sent only. Empty otherwise.</summary>
    public string SignInCode { get; set; } = string.Empty;
    public bool HasSignInCode => SignInCode.Length > 0;
    public string SignInCodeFor { get; set; } = string.Empty;
    public string SignInTimeLeft { get; set; } = string.Empty;
    public string SignInApprove => DeviceSignInLogic.Approve;

    /// <summary>What the sign-in whose code is shown grants, kept beside the code until it is approved.</summary>
    public string SignInGrants { get; set; } = string.Empty;

    /// <summary>What each sign-in grants, beside its button before it is pressed.</summary>
    public string CopilotGrants => DeviceSignInLogic.Copilot.Grants;
    public string GitHubGrants => DeviceSignInLogic.GitHub.Grants;

    /// <summary>The verb the Try again button sends. Empty when there is nothing to try again.</summary>
    public string SignInRetryVerb { get; set; } = string.Empty;
    public bool HasSignInRetry => SignInRetryVerb.Length > 0;
}
