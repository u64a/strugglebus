namespace StruggleBusMonitor;

/// <summary>
/// Giving a host a fine-grained GitHub token from its details (B-01 piece 2, B-89): the owner makes
/// a token in their own GitHub account, pastes it into a password box, and the app seals it to the
/// host's pinned key and sends it in a signed <c>sign-in-github-token</c> command. The host gives it
/// to gh, git and Copilot. The sealing, sending and answer are <see cref="SealedSignIn"/>'s, as for
/// the Claude token; this holds what is the GitHub token's own: its words, the check of what was
/// pasted, and what the host reports about the token it keeps.
/// </summary>
internal static class GitHubTokenLogic
{
    public const string Verb = HostCommandLogic.SignInGitHubToken;

    /// <summary>The tool the host names in <c>sign_in</c> for this verb.</summary>
    public const string Tool = "github-token";

    public static readonly SealedTokenKind Kind = new(
        Verb, Tool, SealedToken.GitHubInfo, "GitHub token",
        Uses: "The host keeps the token and gives it to gh, git and Copilot, so its workers reach GitHub as you, in the repositories the token allows.",
        Stored: "The host stored the GitHub token. gh, git and its Copilot workers use it from now on. On GitHub, delete any older token you gave this host.");

    /// <summary>GitHub's page for a new fine-grained token. The only address this flow opens, and a constant.</summary>
    public const string TokenPage = "https://github.com/settings/personal-access-tokens/new";

    /// <summary>GitHub's own limit for a token's length. Within the host's 512.</summary>
    public const int MaxToken = 255;

    /// <summary>How a fine-grained token begins today. GitHub may change it, so a token without it is warned of, not refused.</summary>
    public const string FineGrainedPrefix = "github_pat_";

    public static readonly string Caption = SealedSignIn.Caption(Kind);

    public const string ClearClipboard = SealedSignIn.ClearClipboard;

    public const string OpenPageFailed = "Windows could not open a browser. The address is " + TokenPage;

    /// <summary>
    /// How to make the token, step by step, beside the box. The settings are quoted from the host's
    /// own list (worker-host/docs/app-host-integration.md, section 4a, "The token's exact
    /// permissions"): anything not listed there is not asked for.
    /// </summary>
    public static readonly IReadOnlyList<string> Steps =
    [
        "Make a fine-grained token in your own GitHub account:",
        "1. Choose Open GitHub's token page below, and sign in to GitHub as yourself if it asks (Settings, Developer settings, Fine-grained tokens).",
        "2. Name the token after this host, so you can tell later where it went. Resource owner: the account or organisation that owns the fleet's repositories.",
        "3. Expiration: a date 30 to 90 days away. This page warns you 14 days before it runs out, and you give the host a new one from here.",
        "4. Repository access: Only select repositories, and pick only the repositories the fleet works on.",
        "5. Repository permissions: Contents, Read and write. Pull requests, Read and write. Metadata, Read-only (GitHub adds it by itself).",
        "6. Account permissions: Copilot Requests, Read, if GitHub offers it. It may not be shown for your account; the token works without it where your account's Copilot policy allows.",
        "7. Never give it Workflows, Administration, Actions, Secrets, Variables, Environments, Webhooks or any organisation permission, not even to be safe: the host needs none of them.",
        "8. Generate the token, copy it and paste it below. It is sealed on this PC so that only this host can open it, and it is never saved, logged or shown."
    ];

    public static string HowToMake => string.Join("\n", Steps);

    public static string Heading(string hostLabel) => SealedSignIn.Heading(Kind, hostLabel);

    public static string Question(string name, string host, string channel, SigningKey key) => SealedSignIn.Question(Kind, name, host, channel, key);

    public static string HelloPrompt(HostCommand command) => SealedSignIn.HelloPrompt(Kind, command);

    public static HostCommand Compose(HostCard card, string nonce, SealedSecret sealedSecret, DateTimeOffset now) =>
        SealedSignIn.Compose(Kind, card, nonce, sealedSecret, now);

    public static string NotSentText(HostCommand command) => SealedSignIn.NotSentText(Kind, command);

    // ---- The check of what was pasted, before anything is asked ----

    public const string TooLong =
        "That is longer than a GitHub token can be (255 characters at most). Check you copied only the token. Nothing was sent.";

    public const string NotATokenCharacter =
        "That holds a character a GitHub token cannot have. A token is one line of letters, digits and underscores, with no spaces: check you copied only the token. Nothing was sent.";

    public const string NotFineGrainedCaption = "Not a fine-grained token?";

    public const string NotFineGrainedQuestion =
        "This does not look like a fine-grained GitHub token: those begin github_pat_.\n\n" +
        "Another kind of token, such as a classic one, can reach every repository your account can. Make a fine-grained one with the steps beside the box instead.\n\n" +
        "GitHub may change how its tokens look. If you are sure this is a fine-grained token, send it anyway.\n\n" +
        "Send it anyway?";

    /// <summary>
    /// Throws, in words, unless the box holds something a GitHub token could be: 1 to 255 letters,
    /// digits or underscores. Checked before anything is asked or sealed. The text is never put in
    /// the words.
    /// </summary>
    public static void RequireToken(ReadOnlySpan<byte> token)
    {
        if (token.IsEmpty) throw new SealRefusedException(SealedToken.Empty);
        if (token.Length > MaxToken) throw new SealRefusedException(TooLong);
        foreach (var character in token)
            if (!IsTokenCharacter(character)) throw new SealRefusedException(NotATokenCharacter);
    }

    private static bool IsTokenCharacter(byte character) => char.IsAsciiLetterOrDigit((char)character) || character == (byte)'_';

    /// <summary>Whether the token begins as a fine-grained one does. One that does not is warned of, and may still be sent.</summary>
    public static bool LooksFineGrained(ReadOnlySpan<byte> token) => token.StartsWith("github_pat_"u8);

    // ---- What the host reports about the token it keeps ----

    public const string ExpiringWarning = "github-token-expiring";
    public const string ExpiredProblem = "github-token-expired";

    public const string ExpiringText =
        "Warning: this host's GitHub token expires within 14 days. When it does, gh, git and Copilot stop working on this host. Make a new token and give it to the host.";

    public const string ExpiredText =
        "Problem: this host's GitHub token has expired, so gh, git and Copilot cannot sign in there and it takes no Copilot work. Make a new token and give it to the host.";

    /// <summary>
    /// The details' line for the token the host keeps: "This host has a GitHub token, given on 30
    /// November 2026, expiring 28 February 2027". Without an expiry yet (the host reads it once a
    /// day), only the day it was given. Empty when the host reports no token.
    /// </summary>
    public static string SinceText(string since, string expires)
    {
        if (SealedSignIn.Day(since) is not { } given) return string.Empty;
        return SealedSignIn.Day(expires) is { } until
            ? $"This host has a GitHub token, given on {given}, expiring {until}"
            : $"This host has a GitHub token, given on {given}";
    }

    /// <summary>The host's problem in words: the expired token in this app's, any other as the host wrote it.</summary>
    public static string ProblemLine(HostStatus status) =>
        status.ProblemCode == ExpiredProblem ? ExpiredText : $"Problem: {status.ProblemText}";

    /// <summary>Whether the host says its token is running out or has run out, so the details offer to give it a new one.</summary>
    public static bool NeedsNewToken(HostStatus status) =>
        status.ProblemCode == ExpiredProblem || status.Warnings.Contains(ExpiringWarning, StringComparer.Ordinal);

    /// <summary>The Copilot engine's name as the host reports it.</summary>
    public const string CopilotEngine = "ghcp";

    /// <summary>
    /// An engine in the details: for Copilot, whether it is signed in, where the host says, since a
    /// host that is not takes no Copilot work. It is signed in either by a device-code sign-in or
    /// by a GitHub token. Any other engine as the host list shows it.
    /// </summary>
    public static string EngineLabel(HostEngine engine) => (engine.Name, engine.SignedIn) switch
    {
        (CopilotEngine, true) => "Copilot (ghcp) signed in",
        (CopilotEngine, false) => "Copilot (ghcp) not signed in, so this host takes no Copilot work. Sign it in to Copilot, or give it a GitHub token",
        _ => HostsLogic.EngineLabel(engine)
    };
}
