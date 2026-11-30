using System.Net.Http;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace StruggleBusMonitor;

/// <summary>
/// The draft Humans opens with when the operator replies to, or quotes, a message from Monitor.
/// A quoted message is someone else's text: it is marked as a quote and nothing in it is acted on.
/// </summary>
internal static class ReplyHandOff
{
    /// <summary>The most of a message that is quoted. The rest is left behind with a mark.</summary>
    public const int MaxQuote = 600;

    /// <summary>The bus links a reply only within one channel, and the operator posts only in #humans.</summary>
    public static bool CanLink(BusMessage message) => message.Channel == HumansLogic.Channel;

    /// <summary>"@name " when the bus would accept the author as a mention; otherwise nothing.</summary>
    internal static string Address(BusMessage message) =>
        FeedLogic.IsMentionable(message.AgentName) ? $"@{message.AgentName} " : string.Empty;

    /// <summary>
    /// A reply to a #humans message is linked by the bus, so the draft is only the author's name.
    /// A reply to a message anywhere else cannot be linked, so the draft says which message it is about.
    /// </summary>
    public static string ReplyDraft(BusMessage message) =>
        CanLink(message) ? Address(message) : $"{Address(message)}about message {message.Seq} in #{message.Channel}: ";

    public static string QuoteDraft(BusMessage message)
    {
        var body = message.Body.Trim();
        // The limit is counted on the text as written, before any "@" gains its zero-width space.
        var kept = body.Length <= MaxQuote ? body : Cut(body).TrimEnd() + " […]";
        var quoted = string.Join("\n", kept.Replace("\r", string.Empty).Split('\n').Select(line => "> " + DefuseMentions(line)));
        return $"{Address(message)}wrote in #{message.Channel} (message {message.Seq}):\n{quoted}\n\n";
    }

    /// <summary>
    /// Quoted text is another agent's words, so a mention in it must not become a new mention when
    /// the operator sends the quote. A zero-width space after every "@" stops the bus reading one,
    /// and stops "@everyone" being expanded, while the text looks the same.
    /// </summary>
    public static string DefuseMentions(string text) => text.Replace("@", "@" + FeedLogic.ZeroWidthSpace);

    /// <summary>The first <see cref="MaxQuote"/> characters, without splitting an emoji or other two-part character.</summary>
    private static string Cut(string body) => body[..(char.IsHighSurrogate(body[MaxQuote - 1]) ? MaxQuote - 1 : MaxQuote)];

    /// <summary>Whether a draft fits in one message, so a hand-off never fills the box past what can be sent.</summary>
    public static bool Fits(string draft) => draft.Length <= HumansLogic.MaxBodyChars;

    /// <summary>What was already being written is kept, with the new draft after it.</summary>
    public static string Merge(string existing, string draft) =>
        string.IsNullOrWhiteSpace(existing) ? draft : existing.TrimEnd() + "\n" + draft;
}

public enum OutgoingStatus { Sending, Failed }

public sealed class OutgoingPost
{
    /// <summary>Fixed for the life of the post so every retry is idempotent on the server.</summary>
    public required string RequestId { get; init; }
    public required string Body { get; init; }
    public required HumanMessageKind Kind { get; init; }
    public BusMessage? ReplyTo { get; init; }
    public OutgoingStatus Status { get; set; } = OutgoingStatus.Sending;
    public string? Error { get; set; }
    public bool Retryable { get; set; } = true;
}

public sealed record PostFailure(string Detail, bool Retryable, bool ClearGrant);

internal static class HumansLogic
{
    public const string Channel = "humans";
    public const string OperatorAuthor = "human:operator";
    public const string PostPath = "api/mobile/humans/messages";
    public const int MaxBodyChars = 4000;

    private static readonly JsonSerializerOptions PostJsonOptions = new()
    {
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull
    };

    public static string WireKind(HumanMessageKind kind) => kind switch
    {
        HumanMessageKind.Chat => "chat",
        HumanMessageKind.Question => "question",
        HumanMessageKind.Answer => "answer",
        _ => throw new ArgumentOutOfRangeException(nameof(kind))
    };

    public static string BuildPostJson(string requestId, string body, HumanMessageKind kind, long? replyTo, string grantSecret) =>
        JsonSerializer.Serialize(new HumanPostRequest(requestId, body, WireKind(kind), replyTo, grantSecret), PostJsonOptions);

    public static bool IsOperator(BusMessage message) =>
        message.AgentName.Equals(OperatorAuthor, StringComparison.Ordinal);

    public const string OperatorMention = "@" + OperatorAuthor;

    /// <summary>
    /// True when an agent's message is for the operator: it names them (@human:operator) or it
    /// replies to something they posted. Agents talking to each other in #humans do neither, and
    /// those are counted on the badge without asking for the operator's attention.
    /// </summary>
    public static bool AddressesOperator(BusMessage message, BusMessage? parent)
    {
        if (IsOperator(message)) return false;
        return (parent is not null && IsOperator(parent)) || NamesOperator(message.Body);
    }

    /// <summary>The mention as a whole name: "@human:operator-two" is someone else.</summary>
    private static readonly System.Text.RegularExpressions.Regex OperatorNamed = new(
        System.Text.RegularExpressions.Regex.Escape(OperatorMention) + "(?![A-Za-z0-9_-])",
        System.Text.RegularExpressions.RegexOptions.IgnoreCase | System.Text.RegularExpressions.RegexOptions.CultureInvariant,
        TimeSpan.FromMilliseconds(250));

    private static bool NamesOperator(string body) => OperatorNamed.IsMatch(body);

    /// <summary>Whether a batch of new messages should flash the taskbar button, given the operator's choice in Settings.</summary>
    public static bool Flashes(HumansChange change, bool flashWhenAddressed) => flashWhenAddressed && change.FreshForOperator > 0;

    /// <summary>Trimmed body with Unix newlines, or null when empty or too long.</summary>
    public static string? NormalizeBody(string? text)
    {
        var body = (text ?? string.Empty).Replace("\r\n", "\n").Replace('\r', '\n').Trim();
        return body.Length == 0 || body.Length > MaxBodyChars ? null : body;
    }

    public static IReadOnlyList<BusMessage> Conversation(IEnumerable<BusMessage> messages) =>
        messages.Where(message => message.Channel.Equals(Channel, StringComparison.Ordinal))
            .OrderBy(message => message.Seq)
            .ToList();

    public static int UnreadCount(IEnumerable<BusMessage> messages, long lastSeenSequence) =>
        messages.Count(message =>
            message.Channel.Equals(Channel, StringComparison.Ordinal) &&
            message.Seq > lastSeenSequence &&
            !IsOperator(message));

    public static HumanMessageKind DefaultKindForReply(BusMessage target, HumanMessageKind current) =>
        target.Kind.Equals("question", StringComparison.OrdinalIgnoreCase) ? HumanMessageKind.Answer : current;

    public static PostFailure ClassifyFailure(Exception failure) =>
        failure is BusApiException refusal ? ClassifyRefusal(refusal) : ClassifyOther(failure);

    /// <summary>Refusals whose meaning does not depend on what the bus wrote in its detail.</summary>
    private static readonly Dictionary<int, PostFailure> KnownRefusals = new()
    {
        [401] = new(
            "Operator access was revoked or replaced. Save operator access again on the ADMIN page, then retry.",
            Retryable: true,
            ClearGrant: true),
        [409] = new(
            "The server already holds a different post with this ID. Discard it and write it again.",
            Retryable: false,
            ClearGrant: false),
        [413] = new("The message is too long for the server.", false, false)
    };

    private static PostFailure ClassifyRefusal(BusApiException refusal)
    {
        if (KnownRefusals.TryGetValue(refusal.StatusCode, out var known)) return known;
        return refusal.StatusCode is 400 or 422
            ? new(refusal.Detail, false, false)
            : new($"StruggleBus refused the post: {refusal.Detail}", true, false);
    }

    private static PostFailure ClassifyOther(Exception failure)
    {
        if (failure is HttpRequestException or TaskCanceledException)
            return new($"Unable to reach StruggleBus: {failure.Message}", true, false);
        return new(string.IsNullOrWhiteSpace(failure.Message) ? failure.GetType().Name : failure.Message, true, false);
    }

    private sealed record HumanPostRequest(
        [property: JsonPropertyName("request_id")] string RequestId,
        [property: JsonPropertyName("body")] string Body,
        [property: JsonPropertyName("kind")] string Kind,
        [property: JsonPropertyName("reply_to")] long? ReplyTo,
        [property: JsonPropertyName("grant_secret")] string GrantSecret);
}
