using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>A person on the site, as the bus lists them. The bus never sends a password verifier.</summary>
public sealed record BusHuman(string Id, string Name, string DisplayName, string Status, DateTimeOffset CreatedAt)
{
    public bool IsActive => Status == PeopleLogic.Active;
}

/// <summary>The people on the site, and the id of the one this device belongs to; null when the bus does not say.</summary>
public sealed record BusHumans(IReadOnlyList<BusHuman> Humans, string? You);

/// <summary>An invite still waiting, as its maker sees it in a list. Never the invite itself.</summary>
public sealed record BusHumanInvite(string Id, string Name, DateTimeOffset CreatedAt, DateTimeOffset ExpiresAt);

/// <summary>A new invite: the only time the invite itself is ever in the App's hands.</summary>
public sealed record NewHumanInvite(string Id, string Name, DateTimeOffset ExpiresAt, string Invite);

/// <summary>The bus's answer to a removal: done, with the devices it revoked, or held until it is confirmed with the id.</summary>
public sealed record HumanRemoval(bool Removed, int DevicesRevoked, string? ConfirmationId);

/// <summary>How long a new invite works: fixed choices rather than free entry.</summary>
public sealed record InviteLifetime(string Label, TimeSpan Lifetime)
{
    public override string ToString() => Label;
}

/// <summary>One line of Admin, People: a person's display name with <c>human:&lt;name&gt;</c> beside it, never alone.</summary>
public sealed class PersonRow
{
    public required BusHuman Human { get; init; }
    public required string DisplayName { get; init; }
    public required string Handle { get; init; }
    public required string StatusLabel { get; init; }
    public required string Added { get; init; }
    public bool IsYou { get; init; }
    public bool CanRemove { get; init; }
    public bool IsRemoved => !Human.IsActive;

    /// <summary>The waiting invites this person made, when this App can see them: only its own human's.</summary>
    public IReadOnlyList<InviteRow> Invites { get; init; } = [];
    public bool HasInvites => Invites.Count > 0;

    /// <summary>What the row says, as one line: for screen readers, and for the text of the screen.</summary>
    public string Label => $"{DisplayName} ({Handle})";

    public override string ToString() => Label;
}

/// <summary>One waiting invite: who it is for and until when it works. Never the invite itself.</summary>
public sealed class InviteRow
{
    public required BusHumanInvite Invite { get; init; }
    public required string Handle { get; init; }
    public required string Until { get; init; }

    public string Text => $"Invite waiting for {Handle}: {Until}";

    public override string ToString() => Text;
}

/// <summary>
/// The decisions behind Admin, People (B-121e): the order and words of the list, which person is
/// this App's own, the name rules the bus applies, the invite's lifetimes and instructions, and
/// what a removal says before and after. The bus stays the authority on every rule.
/// </summary>
internal static class PeopleLogic
{
    public const string Active = "active";
    public const int MaxDisplayName = 128;
    public const int MaxName = 64;
    public const int MaxReason = 256;
    public const int MaxWaitingInvites = 3;

    /// <summary>How much of a display name the list shows before it is cut short.</summary>
    public const int ShownDisplayName = 48;

    public static readonly IReadOnlyList<string> ReservedNames = ["root", "system"];

    private static readonly Regex NameShape = new("^[0-9a-z]+(?:-[0-9a-z]+)*$", RegexOptions.CultureInvariant, TimeSpan.FromSeconds(1));

    public static readonly IReadOnlyList<InviteLifetime> Lifetimes =
    [
        new("1 hour", TimeSpan.FromHours(1)),
        new("8 hours", TimeSpan.FromHours(8)),
        new("24 hours", TimeSpan.FromHours(24))
    ];

    public static InviteLifetime DefaultLifetime => Lifetimes[0];

    public static string Handle(string name) => "human:" + name;

    /// <summary>Plain text cut to <paramref name="max"/> characters, with an ellipsis when it was cut.</summary>
    public static string Shorten(string text, int max)
    {
        var info = new StringInfo(text);
        return info.LengthInTextElements > max ? info.SubstringByTextElements(0, max - 1) + "…" : text;
    }

    /// <summary>
    /// The list: active people first, then removed ones, each in the bus's order (oldest first).
    /// "This is you" is the person the bus says this device belongs to (<paramref name="you"/>, an
    /// id); when the bus does not say, nobody is marked. Remove is offered on another active person,
    /// only while more than one person is active, and not at all when <paramref name="removal"/> is
    /// false because the bus is too old to remove anyone.
    /// </summary>
    public static IReadOnlyList<PersonRow> Rows(IReadOnlyList<BusHuman> humans, string? you, IReadOnlyList<BusHumanInvite> invites, bool removal = true)
    {
        var removable = removal && humans.Count(human => human.IsActive) > 1;
        return humans.Where(human => human.IsActive).Concat(humans.Where(human => !human.IsActive))
            .Select(human => Row(human, you is not null && human.Id == you, removable, invites))
            .ToList();
    }

    private static PersonRow Row(BusHuman human, bool isYou, bool removable, IReadOnlyList<BusHumanInvite> invites) => new()
    {
        Human = human,
        DisplayName = Shorten(human.DisplayName, ShownDisplayName),
        Handle = Handle(human.Name),
        StatusLabel = human.IsActive ? "active" : "removed",
        Added = AddedText(human.CreatedAt),
        IsYou = isYou,
        CanRemove = human.IsActive && !isYou && removable,
        Invites = isYou ? InviteRows(invites) : []
    };

    public static IReadOnlyList<InviteRow> InviteRows(IReadOnlyList<BusHumanInvite> invites) =>
        invites.Select(invite => new InviteRow { Invite = invite, Handle = Handle(invite.Name), Until = $"works until {When(invite.ExpiresAt)}" }).ToList();

    public static string AddedText(DateTimeOffset created) =>
        "added " + created.ToLocalTime().ToString("d MMM yyyy", CultureInfo.InvariantCulture);

    /// <summary>A moment in this PC's local time, as a person says it: "14:05 on Tuesday 3 May".</summary>
    public static string When(DateTimeOffset moment) =>
        moment.ToLocalTime().ToString("HH:mm 'on' dddd d MMMM", CultureInfo.InvariantCulture);

    /// <summary>The line above the list.</summary>
    public static string Summary(IReadOnlyList<BusHuman> humans, bool youKnown)
    {
        var active = humans.Count(human => human.IsActive);
        var removed = humans.Count - active;
        var text = $"{active} {(active == 1 ? "person" : "people")} on the site";
        if (removed > 0) text += $", {removed} removed";
        return text + (youKnown ? "." : ". This bus doesn't say which of them is you, so nobody is marked; update the bus to see it.");
    }

    // ---- Names -------------------------------------------------------------------------------

    /// <summary>What is wrong with a new person's name under the bus's rules, or null when nothing is.</summary>
    public static string? NameProblem(string name)
    {
        if (name.Length == 0) return "Type the name they will have on the bus, like sam.";
        if (ReservedNames.Contains(name)) return $"{name} is kept for the bus itself. Choose another name.";
        return name.Length <= MaxName && NameShape.IsMatch(name)
            ? null
            : "A name is 1 to 64 lower-case letters and digits, in words joined by single hyphens, like sam or sam-2.";
    }

    /// <summary>What is wrong with a display name, or null when nothing is: 1 to 128 characters of plain text.</summary>
    public static string? DisplayNameProblem(string text)
    {
        var trimmed = text.Trim();
        if (trimmed.Length == 0) return "Type the name people will see, like Sam Smith.";
        var runes = trimmed.EnumerateRunes().ToList();
        if (runes.Count > MaxDisplayName) return $"A display name is at most {MaxDisplayName} characters.";
        return runes.Any(IsNotPlainText) ? "A display name is plain text: no tabs, line breaks or other control characters." : null;
    }

    /// <summary>What is wrong with a removal's reason, or null when nothing is.</summary>
    public static string? ReasonProblem(string text)
    {
        var trimmed = text.Trim();
        if (trimmed.Length == 0) return "Type why this person is being removed. It goes in the record.";
        if (trimmed.EnumerateRunes().Count() > MaxReason) return $"A reason is at most {MaxReason} characters.";
        return trimmed.EnumerateRunes().Any(IsNotPlainText) ? "A reason is plain text: no tabs, line breaks or other control characters." : null;
    }

    /// <summary>Unicode's "other" categories, which the bus refuses: control, format, surrogate, private use and unassigned.</summary>
    private static bool IsNotPlainText(Rune rune) => Rune.GetUnicodeCategory(rune) is
        UnicodeCategory.Control or UnicodeCategory.Format or UnicodeCategory.Surrogate or UnicodeCategory.PrivateUse or UnicodeCategory.OtherNotAssigned;

    public static string DisplayNameHelloPrompt(string displayName) => $"Change your display name to {Shorten(displayName, ShownDisplayName)}";

    public static string DisplayNameSaved(BusHuman you) => $"Your display name is now {Shorten(you.DisplayName, ShownDisplayName)} ({Handle(you.Name)}).";

    // ---- Invites -----------------------------------------------------------------------------

    public static string InviteHelloPrompt(string name) => $"Invite {Handle(name)} to the bus";

    public static string InviteTitle(string name) => $"Invite for {Handle(name)}";

    /// <summary>What to do with the invite, said plainly beside it.</summary>
    public static string InviteText(string name, DateTimeOffset expiresAt) =>
        $"Give this to {name} yourself, not through the bus or an agent. They open the bus's console at /invite, paste it, and set their own password. It works once, until {When(expiresAt)}.";

    public const string TooManyInvites =
        "You already have 3 invites waiting, the most the bus allows one person. Revoke one, or wait for one to be used or to run out, then invite again.";

    /// <summary>A refused invite: a fourth waiting invite in plain words, anything else as the bus said it.</summary>
    public static string InviteRefused(BusApiException error) =>
        error.StatusCode == 409 && !error.Detail.Contains("taken", StringComparison.OrdinalIgnoreCase) ? TooManyInvites : error.Message;

    public static string RevokeHelloPrompt(string name) => $"Cancel the invite for {Handle(name)}";

    public static string InviteRevoked(string name) => $"The invite for {Handle(name)} is cancelled. It no longer works.";

    public const string InviteNotWaiting = "That invite wasn't waiting any more: it was used, ran out, or was already cancelled. The list has been read again.";

    // ---- Removal -----------------------------------------------------------------------------

    public const string RemovalEffect =
        "Their App and phone stop working, their sessions end, any invites they made are cancelled, and their name can never be used again.";

    public const string LastPerson = "You can't remove the last person on the site.";

    public const string NotFound = "That person wasn't found among the people on the site. They may already have been removed. The list has been read again.";

    public static SignedChange RemovalReview(PersonRow row, string reason) => new(
        "Remove a person", row.Label, $"Remove {row.Label} from the site", RemovalEffect,
        $"Person: {row.Label}\nAdded: {row.Added}\nReason: {reason}\n\n{RemovalEffect}\n\nThis can't be undone. Windows Hello confirms it next.",
        ReviewNext.Hello);

    /// <summary>The second review, when the bus holds a removal soon after another.</summary>
    public static SignedChange ConfirmRemovalReview(PersonRow row, string reason) => new(
        "Confirm a second removal", row.Label, $"Remove {row.Label} from the site: confirm it again", RemovalEffect,
        $"You removed someone else less than 10 minutes ago, so the bus asks you to confirm this one again before it acts. Nothing has changed yet.\n\nPerson: {row.Label}\nReason: {reason}\n\n{RemovalEffect}\n\nWindows Hello confirms it next.",
        ReviewNext.Hello);

    public static string RemoveHelloPrompt(PersonRow row) => $"Remove {row.Label} from the site";

    public const string StillNotConfirmed = "The bus still asks for the removal to be confirmed, so nobody was removed. Read the list again and try once more.";

    public static string ConfirmRemoveHelloPrompt(PersonRow row) => $"Confirm: remove {row.Label} from the site";

    public static string Removed(PersonRow row, int devicesRevoked) =>
        $"{row.Label} was removed. {devicesRevoked} {(devicesRevoked == 1 ? "device was" : "devices were")} revoked, and their sessions have ended.";

    /// <summary>A refused removal in plain words: the last person, not found, or the bus's own words.</summary>
    public static string RemovalRefused(BusApiException error) => error.StatusCode switch
    {
        409 => LastPerson,
        404 => NotFound,
        _ => error.Message
    };
}
