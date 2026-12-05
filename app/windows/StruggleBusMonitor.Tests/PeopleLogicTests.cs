using System.IO;
using System.Windows;

namespace StruggleBusMonitor.Tests;

public class PeopleLogicTests
{
    private static readonly DateTimeOffset Added = new(2025, 3, 4, 12, 0, 0, TimeSpan.Zero);

    private static BusHuman Human(string id, string name, string display, string status = "active") => new(id, name, display, status, Added);

    private static readonly BusHumanInvite Waiting = new("i1", "sam", Added, Added.AddHours(1));

    [Fact]
    public void ActivePeopleComeFirstEachWithTheirHandleBesideTheirDisplayName()
    {
        BusHuman[] humans = [Human("h1", "chris", "Chris"), Human("h2", "old", "Old Account", "removed"), Human("h3", "alex", "Alex")];

        var rows = PeopleLogic.Rows(humans, "h1", [Waiting]);

        Assert.Equal(["Chris (human:chris)", "Alex (human:alex)", "Old Account (human:old)"], rows.Select(row => row.Label));
        Assert.Equal(["active", "active", "removed"], rows.Select(row => row.StatusLabel));
        Assert.Equal([true, false, false], rows.Select(row => row.IsYou));
        Assert.Equal([false, true, false], rows.Select(row => row.CanRemove));
        Assert.Equal([false, false, true], rows.Select(row => row.IsRemoved));
        Assert.Equal("Invite waiting for human:sam: works until " + PeopleLogic.When(Waiting.ExpiresAt), rows[0].Invites.Single().ToString());
        Assert.True(rows[0].HasInvites);
        Assert.False(rows[1].HasInvites);
        Assert.Equal("Chris (human:chris)", rows[0].ToString());
        Assert.StartsWith("added ", rows[0].Added);
    }

    [Fact]
    public void TheLastActivePersonCannotBeRemoved()
    {
        BusHuman[] humans = [Human("h1", "chris", "Chris"), Human("h2", "alex", "Alex", "removed")];

        Assert.All(PeopleLogic.Rows(humans, "h1", []), row => Assert.False(row.CanRemove));
        Assert.All(PeopleLogic.Rows(humans, null, []), row => Assert.False(row.CanRemove));
    }

    [Fact]
    public void WhenTheBusDoesNotSayWhoYouAreNobodyIsMarked()
    {
        BusHuman[] humans = [Human("h1", "chris", "Chris"), Human("h3", "sam", "Sam")];

        var rows = PeopleLogic.Rows(humans, null, [Waiting]);

        Assert.All(rows, row => Assert.False(row.IsYou));
        Assert.All(rows, row => Assert.False(row.HasInvites));
        Assert.All(rows, row => Assert.True(row.CanRemove));
        Assert.Equal("human:sam", PeopleLogic.InviteRows([Waiting]).Single().Handle);
    }
    [Fact]
    public void TheSummarySaysWhenTheAppCannotTellWhichIsYou()
    {
        BusHuman[] humans = [Human("h1", "chris", "Chris"), Human("h3", "sam", "Sam"), Human("h2", "old", "Old", "removed")];

        Assert.Equal("2 people on the site, 1 removed.", PeopleLogic.Summary(humans, true));
        Assert.StartsWith("2 people on the site, 1 removed. This bus doesn't say which of them is you", PeopleLogic.Summary(humans, false));
        Assert.Equal("1 person on the site.", PeopleLogic.Summary([humans[0]], true));
    }

    [Fact]
    public void LongDisplayNamesAreCutShort()
    {
        var shown = PeopleLogic.Rows([Human("h1", "chris", new string('x', 200))], null, []).Single().DisplayName;

        Assert.Equal(PeopleLogic.ShownDisplayName, shown.Length);
        Assert.EndsWith("…", shown);
        Assert.Equal("short", PeopleLogic.Shorten("short", 10));
    }

    [Theory]
    [InlineData("sam", null)]
    [InlineData("sam-2", null)]
    [InlineData("", "Type the name")]
    [InlineData("root", "root is kept for the bus itself")]
    [InlineData("system", "system is kept for the bus itself")]
    [InlineData("Sam", "A name is 1 to 64")]
    [InlineData("sam--2", "A name is 1 to 64")]
    [InlineData("-sam", "A name is 1 to 64")]
    [InlineData("sam smith", "A name is 1 to 64")]
    public void ANewNameFollowsTheBussRules(string name, string? problem)
    {
        var found = PeopleLogic.NameProblem(name);

        if (problem is null) Assert.Null(found);
        else Assert.StartsWith(problem, found);
    }

    [Fact]
    public void ANameIsAtMost64Characters()
    {
        Assert.Null(PeopleLogic.NameProblem(new string('a', 64)));
        Assert.NotNull(PeopleLogic.NameProblem(new string('a', 65)));
    }

    [Fact]
    public void ADisplayNameIsOneTo128CharactersOfPlainText()
    {
        Assert.Null(PeopleLogic.DisplayNameProblem("Sam Smith"));
        Assert.Null(PeopleLogic.DisplayNameProblem(new string('é', 128)));
        Assert.Null(PeopleLogic.DisplayNameProblem(string.Concat(Enumerable.Repeat("😀", 128))));
        Assert.Equal("Type the name people will see, like Sam Smith.", PeopleLogic.DisplayNameProblem("   "));
        Assert.Equal("A display name is at most 128 characters.", PeopleLogic.DisplayNameProblem(new string('a', 129)));
        Assert.StartsWith("A display name is plain text", PeopleLogic.DisplayNameProblem("Sam\tSmith"));
        Assert.StartsWith("A display name is plain text", PeopleLogic.DisplayNameProblem("Sam\u200bSmith"));
    }

    [Fact]
    public void AReasonIsOneTo256CharactersOfPlainText()
    {
        Assert.Null(PeopleLogic.ReasonProblem("left the household"));
        Assert.StartsWith("Type why", PeopleLogic.ReasonProblem(" "));
        Assert.Equal("A reason is at most 256 characters.", PeopleLogic.ReasonProblem(new string('a', 257)));
        Assert.StartsWith("A reason is plain text", PeopleLogic.ReasonProblem("one\ntwo"));
    }

    [Fact]
    public void AnInviteWorksFor1Or8Or24HoursAnd1HourUnlessChosen()
    {
        Assert.Equal(["1 hour", "8 hours", "24 hours"], PeopleLogic.Lifetimes.Select(choice => choice.ToString()));
        Assert.Equal([1d, 8d, 24d], PeopleLogic.Lifetimes.Select(choice => choice.Lifetime.TotalHours));
        Assert.Same(PeopleLogic.Lifetimes[0], PeopleLogic.DefaultLifetime);
    }

    [Fact]
    public void TheInviteSaysPlainlyWhatToDoWithItInLocalTime()
    {
        var expires = new DateTimeOffset(2025, 5, 6, 13, 5, 0, TimeSpan.Zero);
        var local = expires.ToLocalTime();

        Assert.Equal(
            $"Give this to sam yourself, not through the bus or an agent. They open the bus's console at /invite, paste it, and set their own password. It works once, until {local:HH:mm} on {local:dddd d MMMM}.",
            PeopleLogic.InviteText("sam", expires));
        Assert.Equal("Invite for human:sam", PeopleLogic.InviteTitle("sam"));
    }

    [Fact]
    public void AFourthWaitingInviteIsExplainedAndATakenNameIsAsTheBusSaid()
    {
        var limit = new BusApiException(409, "The target changed or a limit was reached. Reload the list before trying again.", "limit");
        var taken = new BusApiException(409, "that name is taken", "That name is taken.");
        var other = new BusApiException(400, "bad", "Bad request.");

        Assert.Equal(PeopleLogic.TooManyInvites, PeopleLogic.InviteRefused(limit));
        Assert.Equal("That name is taken.", PeopleLogic.InviteRefused(taken));
        Assert.Equal("Bad request.", PeopleLogic.InviteRefused(other));
    }

    [Fact]
    public void ARemovalIsReviewedWithWhatHappensAndARefusalIsInPlainWords()
    {
        var row = PeopleLogic.Rows([Human("h1", "chris", "Chris"), Human("h3", "sam", "Sam")], "h1", [])[1];

        var review = PeopleLogic.RemovalReview(row, "left");
        var confirm = PeopleLogic.ConfirmRemovalReview(row, "left");

        Assert.Contains("Their App and phone stop working, their sessions end, any invites they made are cancelled, and their name can never be used again.", review.Details);
        Assert.Contains("Person: Sam (human:sam)\n", review.Details);
        Assert.Contains("Reason: left", review.Details);
        Assert.Equal(ReviewNext.Hello, review.Next);
        Assert.Contains("less than 10 minutes ago", confirm.Details);
        Assert.Equal(ReviewNext.Hello, confirm.Next);
        Assert.Equal("Sam (human:sam) was removed. 1 device was revoked, and their sessions have ended.", PeopleLogic.Removed(row, 1));
        Assert.Equal("Sam (human:sam) was removed. 2 devices were revoked, and their sessions have ended.", PeopleLogic.Removed(row, 2));
        Assert.Equal("You can't remove the last person on the site.", PeopleLogic.RemovalRefused(new BusApiException(409, "the last active person cannot be removed", "x")));
        Assert.Equal(PeopleLogic.NotFound, PeopleLogic.RemovalRefused(new BusApiException(404, "no such active person", "x")));
        Assert.Equal("Bus said no.", PeopleLogic.RemovalRefused(new BusApiException(400, "no", "Bus said no.")));
    }

    [Fact]
    public void ASecretOnTheClipboardIsKeptOutOfHistoryCloudSyncAndMonitors()
    {
        var data = SecretClipboard.Data("MADE-UP-TEXT");

        Assert.Equal("MADE-UP-TEXT", data.GetText());
        foreach (var format in new[] { "ExcludeClipboardContentFromMonitorProcessing", "CanIncludeInClipboardHistory", "CanUploadToCloudClipboard" })
        {
            Assert.True(data.GetDataPresent(format), format);
            Assert.Equal(new byte[4], ((MemoryStream)data.GetData(format)).ToArray());
        }
        Assert.Equal(TimeSpan.FromSeconds(60), SecretClipboard.ClearAfter);
    }

    [Fact]
    public void TheClipboardIsClearedOnlyWhileItStillHoldsTheSecretAndCaptureIsExcludedWhileShown()
    {
        Assert.True(SecretClipboard.Holds("MADE-UP-TEXT", "MADE-UP-TEXT"));
        Assert.False(SecretClipboard.Holds("something else", "MADE-UP-TEXT"));
        Assert.False(SecretClipboard.Holds(null, "MADE-UP-TEXT"));
        Assert.False(SecretClipboard.Holds("", ""));
        Assert.Equal(0x11u, SecretClipboard.Affinity(true));
        Assert.Equal(0u, SecretClipboard.Affinity(false));
    }

    [Fact]
    public void LeavingAnUncopiedInviteAsksAboutTheInvite() =>
        Assert.Equal("This invite hasn't been copied. Leave anyway? It can't be shown again.", AdminFlow.LeaveUncopied(OneTimeSecretKind.Invite));
}
