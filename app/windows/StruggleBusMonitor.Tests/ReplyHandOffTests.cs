namespace StruggleBusMonitor.Tests;

/// <summary>The draft Humans opens with when a Monitor message is replied to or quoted.</summary>
public sealed class ReplyHandOffTests
{
    private static BusMessage Message(string channel = "ops", string agent = "agent-one", string body = "hello") =>
        new(42, channel, agent, body, "chat", DateTimeOffset.Parse("2030-01-01T00:00:00Z"));

    [Fact]
    public void OnlyAMessageInHumansCanBeLinked()
    {
        Assert.True(ReplyHandOff.CanLink(Message("humans")));
        Assert.False(ReplyHandOff.CanLink(Message("ops")));
    }

    [Theory]
    [InlineData("agent-one", "@agent-one ")]
    [InlineData("human:operator", "")]
    [InlineData("nohyphen", "")]
    [InlineData("", "")]
    public void TheAuthorIsMentionedOnlyWhenTheBusWouldAcceptTheName(string agent, string expected)
    {
        Assert.Equal(expected, ReplyHandOff.Address(Message(agent: agent)));
    }

    [Fact]
    public void AReplyNamesTheMessageWhenItCannotBeLinked()
    {
        Assert.Equal("@agent-one ", ReplyHandOff.ReplyDraft(Message("humans")));
        Assert.Equal("@agent-one about message 42 in #ops: ", ReplyHandOff.ReplyDraft(Message("ops")));
        Assert.Equal("about message 42 in #ops: ", ReplyHandOff.ReplyDraft(Message("ops", "human:operator")));
    }

    [Fact]
    public void AQuoteMarksEveryLineAndSaysWhoseItIs()
    {
        var draft = ReplyHandOff.QuoteDraft(Message(body: "  first line\r\nsecond line\n\nfourth  "));

        Assert.Equal("@agent-one wrote in #ops (message 42):\n> first line\n> second line\n> \n> fourth\n\n", draft);
    }

    [Fact]
    public void ALongMessageIsQuotedInPartAndTheDraftStaysWellInsideTheLimit()
    {
        var draft = ReplyHandOff.QuoteDraft(Message(body: new string('x', 5000)));

        Assert.Contains("> " + new string('x', ReplyHandOff.MaxQuote) + " […]", draft);
        Assert.True(draft.Length < HumansLogic.MaxBodyChars / 2);
    }

    private const char Z = FeedLogic.ZeroWidthSpace;

    [Fact]
    public void AShortMessageIsQuotedWhole()
    {
        var body = new string('x', ReplyHandOff.MaxQuote);

        Assert.Equal($"@agent-one wrote in #ops (message 42):\n> {body}\n\n", ReplyHandOff.QuoteDraft(Message(body: body)));
    }

    [Fact]
    public void AQuoteJustOverTheLimitIsCutAtTheLimit()
    {
        var draft = ReplyHandOff.QuoteDraft(Message(body: new string('x', ReplyHandOff.MaxQuote) + "yz"));

        Assert.Equal($"@agent-one wrote in #ops (message 42):\n> {new string('x', ReplyHandOff.MaxQuote)} […]\n\n", draft);
    }

    [Fact]
    public void AnEmojiAtTheCutIsLeftWholeOrNotAtAll()
    {
        var draft = ReplyHandOff.QuoteDraft(Message(body: new string('x', ReplyHandOff.MaxQuote - 1) + "🚌 and more"));

        Assert.Contains("> " + new string('x', ReplyHandOff.MaxQuote - 1) + " […]", draft);
        Assert.DoesNotContain(draft, char.IsSurrogate);
    }

    [Fact]
    public void AnEmojiJustBeforeTheCutIsKeptWhole()
    {
        var draft = ReplyHandOff.QuoteDraft(Message(body: new string('x', ReplyHandOff.MaxQuote - 2) + "🚌 and more"));

        Assert.Contains("> " + new string('x', ReplyHandOff.MaxQuote - 2) + "🚌 […]", draft);
    }

    [Fact]
    public void AMentionInsideAQuoteIsDefusedButTheAuthorIsStillAddressed()
    {
        var draft = ReplyHandOff.QuoteDraft(Message(body: "ask @agent-two\n@everyone look"));

        Assert.Equal($"@agent-one wrote in #ops (message 42):\n> ask @{Z}agent-two\n> @{Z}everyone look\n\n", draft);
        Assert.Equal(["agent-one"], MentionsTheBusWouldRead(draft));
        var now = DateTimeOffset.Parse("2030-01-01T00:01:00Z");
        var agents = new[] { new BusAgent("id-3", "agent-three", "", "host-1", "seen", now.AddMinutes(-1)) };
        Assert.Equal(draft, FeedLogic.ExpandEveryone(draft, agents, now));
    }

    [Fact]
    public void WhatTheOperatorTypesAfterAQuoteIsStillTheirs()
    {
        var draft = ReplyHandOff.QuoteDraft(Message(body: "@agent-two said so")) + "@agent-three please check";

        Assert.Equal(["agent-one", "agent-three"], MentionsTheBusWouldRead(draft));
    }

    [Theory]
    [InlineData("@agent-two", "@\u200Bagent-two")]
    [InlineData("@everyone", "@\u200Beveryone")]
    [InlineData("@agent-two and @agent-three, @build-bot", "@\u200Bagent-two and @\u200Bagent-three, @\u200Bbuild-bot")]
    [InlineData("ends with @", "ends with @\u200B")]
    [InlineData("mail a@b.example", "mail a@\u200Bb.example")]
    [InlineData("nothing to change here", "nothing to change here")]
    public void DefusingPutsAZeroWidthSpaceAfterEveryAt(string text, string expected)
    {
        Assert.Equal(expected, ReplyHandOff.DefuseMentions(text));
    }

    [Fact]
    public void TheLimitIsCountedBeforeDefusing()
    {
        var draft = ReplyHandOff.QuoteDraft(Message(body: new string('@', ReplyHandOff.MaxQuote) + "more"));

        Assert.Equal(
            $"@agent-one wrote in #ops (message 42):\n> {string.Concat(Enumerable.Repeat($"@{Z}", ReplyHandOff.MaxQuote))} […]\n\n",
            draft);
    }

    [Fact]
    public void ADraftFitsOnlyWhenItCanBeSentAsOneMessage()
    {
        Assert.True(ReplyHandOff.Fits(new string('x', HumansLogic.MaxBodyChars)));
        Assert.False(ReplyHandOff.Fits(new string('x', HumansLogic.MaxBodyChars + 1)));
    }

    /// <summary>The names the bus would take as mentions, by the server's pattern (strugglebus service.py).</summary>
    private static List<string> MentionsTheBusWouldRead(string body) =>
        System.Text.RegularExpressions.Regex.Matches(
                body,
                @"(?<![A-Za-z0-9._%+-])@([a-z0-9]+(?:-[a-z0-9]+)+)(?![A-Za-z0-9-]|\.[A-Za-z0-9])",
                System.Text.RegularExpressions.RegexOptions.IgnoreCase)
            .Select(match => match.Groups[1].Value)
            .ToList();

    [Fact]
    public void WhatWasBeingWrittenIsKept()
    {
        Assert.Equal("draft", ReplyHandOff.Merge("", "draft"));
        Assert.Equal("draft", ReplyHandOff.Merge("   ", "draft"));
        Assert.Equal("already here\ndraft", ReplyHandOff.Merge("already here  \n", "draft"));
    }
}
