using System.Globalization;
using System.Runtime.InteropServices;
using System.Security;

namespace StruggleBusMonitor;

/// <summary>
/// The host's word on its last sign-in (<c>sign_in</c> in its status, admin only). Display text
/// only, and only ever for a command this app sent: see <see cref="ClaudeTokenLogic.Answer"/>.
/// </summary>
public sealed record HostSignIn(string Nonce, string Tool, string State, string Reason);

/// <summary>
/// Giving a host a Claude token from its card (section 4a): the operator makes a token on their
/// own PC, pastes it into a password box, and the app seals it to the host's pinned key and sends
/// it in a signed <c>sign-in-claude</c> command. The token is never kept, shown or written down:
/// it lives only in the box and, briefly, in a byte array that is wiped after sealing.
/// </summary>
internal static class ClaudeTokenLogic
{
    public const string Verb = HostCommandLogic.SignInClaude;

    /// <summary>The tool the host names in <c>sign_in</c> for this verb.</summary>
    public const string Tool = "claude";

    /// <summary>
    /// How long after its expiry this app still looks for the host's answer to a token it sent.
    /// After that the nonce is forgotten and the card says nothing more of it; the date the token
    /// arrived stays on the card.
    /// </summary>
    public static readonly TimeSpan AnswerWindow = TimeSpan.FromMinutes(15);

    public const string Caption = "Give a host a Claude token";

    public const string HowToMake =
        "Make a token on your own PC: in a terminal, run  claude setup-token , sign in to Claude in the browser it opens, and copy the token it prints. " +
        "Paste it below. It is sealed on this PC so that only this host can open it, and it is never saved, logged or shown.";

    public const string ClearClipboard = "If you pasted it, clear your clipboard afterwards.";

    public const string OldWarning =
        "Warning: this host's Claude token is nearly a year old. Make a new one with claude setup-token on your own PC and give it to the host from this card, then revoke the old one at claude.ai.";

    /// <summary>The line on the card for the day the host last stored a token. Empty when it reports none.</summary>
    public static string SinceText(string since) =>
        DateOnly.TryParseExact(since, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var day)
            ? $"Claude token given on {day.ToString("d MMMM yyyy", CultureInfo.InvariantCulture)}"
            : string.Empty;

    public static string Heading(string hostLabel) => $"Give host {hostLabel} a Claude token";

    /// <summary>The question before anything is signed: which host, that only it can open the token, and what the app will ask for.</summary>
    public static string Question(string name, string host, string channel, SigningKey key) => string.Join("\n",
    [
        $"Give host {HostCommandLogic.HostLabel(name, host)} this Claude token?",
        "",
        "The token is sealed on this PC so that only that host can open it, with the key you confirmed for it. The bus carries only the sealed copy. The host keeps the token and its Claude Code workers use it.",
        "",
        $"Your hardware key signs the command, for this host only. Windows will ask for the key's PIN and a touch, then Windows Hello, and the app sends it to the host's channel #{channel}. It can be used for five minutes.",
        "",
        $"Key:  {key.Signer.Fingerprint}"
    ]);

    public static string HelloPrompt(HostCommand command) => $"Send the Claude token to {command.Host}";

    /// <summary>The command carrying the sealed token. Its nonce is the one the token was sealed under.</summary>
    public static HostCommand Compose(HostCard card, string nonce, SealedSecret sealedSecret, DateTimeOffset now) =>
        HostCommandLogic.Compose(card.AgentId, card.Agent, Verb, card.Channel, now, nonce,
            [KeyValuePair.Create("epk", sealedSecret.Epk), KeyValuePair.Create("ct", sealedSecret.Ct)]);

    /// <summary>
    /// The box's text as bytes, read from its protected copy without ever making a string of it.
    /// A character outside ASCII becomes a byte the token check refuses. The caller wipes the result.
    /// </summary>
    public static byte[] TokenBytes(SecureString secure)
    {
        var pointer = Marshal.SecureStringToGlobalAllocUnicode(secure);
        try
        {
            var bytes = new byte[secure.Length];
            for (var index = 0; index < bytes.Length; index++)
                bytes[index] = Ascii((char)Marshal.ReadInt16(pointer, index * 2));
            return bytes;
        }
        finally
        {
            Marshal.ZeroFreeGlobalAllocUnicode(pointer);
        }
    }

    private static byte Ascii(char character) => character <= 0x7F ? (byte)character : (byte)0xFF;

    internal static bool Forgotten(HostCommand sent, DateTimeOffset now) => now > sent.ExpiresAt + AnswerWindow;

    /// <summary>
    /// The host's answer, in words, or null when nothing it reports is about this command. All of
    /// the host's agent id, the verb's tool and the nonce must match the command this app holds,
    /// and the command must not be long expired. The outcome is in <c>sign_in</c>; a refusal of
    /// the command itself is in <c>last_command</c>.
    /// </summary>
    public static string? Answer(HostCommand sent, HostCard card, DateTimeOffset now)
    {
        if (sent.AgentId != card.AgentId || Forgotten(sent, now)) return null;
        return SignInAnswer(sent, card.SignIn) ?? Refusal(sent, card.LastCommand);
    }

    private static string? SignInAnswer(HostCommand sent, HostSignIn? signIn) =>
        signIn is { Tool: Tool } && signIn.Nonce == sent.Nonce ? Outcome(signIn) : null;

    private static string? Refusal(HostCommand sent, HostLastCommand? last) =>
        last is { Result: "refused" } && last.Nonce == sent.Nonce
            ? $"The host refused the command carrying the Claude token: {HostCommandLogic.ReasonText(last.Reason)}"
            : null;

    private static string? Outcome(HostSignIn signIn) => signIn.State switch
    {
        "done" => "The host stored the Claude token. Its Claude Code workers use it from now on. Revoke any older token for this host at claude.ai.",
        "failed" => Failed(signIn.Reason),
        _ => null
    };

    /// <summary>Why the host could not store the token, in words.</summary>
    internal static string Failed(string reason) => reason switch
    {
        "decrypt" => "The Claude token was not stored: the host could not open it; its key may have changed. Compare the host's sign-in key fingerprint with the installer's printout, then give the token again.",
        "replaced" => "The host started another sign-in before it stored this token. Give the token again.",
        _ => $"The host could not store the token (it said \"{reason}\"). Give the token again; if it keeps failing, check the host."
    };

    public static string NotSentText(HostCommand command) =>
        $"The command carrying the Claude token for {command.Host} was signed but the bus did not take it. The token is not kept on this PC: paste it again to send it.";

    public static string WaitingText(HostCommand command) =>
        $"Sent the sealed Claude token, waiting for the host to answer. It can be used until {Clock(command.ExpiresAt)}.";

    public static string ExpiredText(HostCommand command) =>
        $"No answer from the host about the Claude token before the command expired at {Clock(command.ExpiresAt)}. " +
        "The host may be off or not reaching the bus, or its clock may be wrong. Give the token again if it is still needed.";

    private static string Clock(DateTimeOffset time) => time.ToLocalTime().ToString("HH:mm:ss", CultureInfo.InvariantCulture);

    /// <summary>What the card says about the token this app last sent the host: not sent, waiting, the answer, expired, or, long after, nothing.</summary>
    public static string Progress(SignedHostCommand signed, HostCard card, DateTimeOffset now)
    {
        var command = signed.Command;
        if (Forgotten(command, now)) return string.Empty;
        if (!signed.Posted) return NotSentText(command);
        if (Answer(command, card, now) is { } answer) return answer;
        return now < command.ExpiresAt ? WaitingText(command) : ExpiredText(command);
    }
}
