namespace StruggleBusMonitor.Tests;

/// <summary>What every signed change's Cancel leaves: the panel closed, and nothing more signed.</summary>
internal static class SignReviewAssert
{
    public static void CancelSignedNothing(StaWindowAdminScene scene, string caption, int signedBefore = 0)
    {
        Assert.Equal(caption, scene.Platform.Reviews[^1].Caption);
        Assert.Equal(ReviewView.Closed, scene.Window.Review.View);
        Assert.Equal(System.Windows.Visibility.Collapsed, scene.Window.SignReviewPanel.Visibility);
        Assert.Equal(signedBefore, scene.Platform.Signed.Count);
    }
}

/// <summary>The review panel's states and words, for every kind of signed change.</summary>
public sealed class SignReviewLogicTests
{
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly SiteSigner Signer = FleetPublishLogic.Signers(SshSignatureMaker.SignerLine(Key))[0];
    private static readonly SigningKey Signing = new(Signer, @"C:\keys\id_ed25519_sk_test");
    private static readonly byte[] Document = "made-up fleet bytes"u8.ToArray();
    private static readonly DateTimeOffset Now = DateTimeOffset.Parse("2026-11-27T04:00:20Z");

    private static SignedChange Touch() => SignReview.SignFleet(6, "adds worker host host-box2-host", Document, Signing);

    [Fact]
    public void ItAsksWithNothingWaitingAndCancelClosesIt()
    {
        var review = new SignReview();
        Assert.Equal(ReviewView.Closed, review.View);
        Assert.False(review.View.IsOpen);

        var asking = review.Ask(Touch());
        Assert.Equal((ReviewStage.Asking, true, false, string.Empty), (asking.Stage, asking.Asks, asking.Ended, asking.Status));
        Assert.True(asking.IsOpen);
        Assert.False(review.EscapeAnswer());

        Assert.Equal(ReviewView.Closed, review.Answer(false));
        Assert.Null(review.EscapeAnswer());
    }

    [Fact]
    public void ContinueWaitsForTheKeyThenHelloThenSaysWhatWasDone()
    {
        var review = new SignReview();
        review.Ask(Touch());

        var waiting = review.Answer(true);
        Assert.Equal((ReviewStage.Waiting, SignReview.TouchText), (waiting.Stage, waiting.Status));
        Assert.Equal("Touch your security key (and enter its PIN if asked). If you can't see Windows' prompt, look behind this window.", waiting.Status);
        Assert.False(waiting.Asks || waiting.Ended);
        Assert.Null(review.EscapeAnswer());

        Assert.Equal(SignReview.HelloText, review.Hello().Status);
        var done = review.Finish("Published fleet serial 6.");
        Assert.Equal((ReviewStage.Done, "Published fleet serial 6.", true), (done.Stage, done.Status, done.Ended));
        Assert.Same(waiting.Change, done.Change);
        Assert.True(review.EscapeAnswer());

        Assert.Equal(ReviewView.Closed, review.Close());
    }

    [Fact]
    public void WithNoWordsOfItsOwnItSaysDone()
    {
        var review = new SignReview();
        review.Ask(Touch());
        review.Answer(true);

        Assert.Equal(SignReview.DoneText, review.Finish(null).Status);
    }

    [Fact]
    public void ContinueWaitsForWindowsHelloAloneOrClosesForTheNextStepsOwnQuestion()
    {
        var hello = new SignReview();
        hello.Ask(SignReview.ResendHostCommand(HostCommandLogic.Compose("a-1", "host-box1-host", "pause", "worker-hosts", Now, "5f0c2b8e9d4a4e17b3c1a6f2e8d90b44")));
        Assert.Equal((ReviewStage.Waiting, SignReview.HelloText), (hello.Answer(true).Stage, hello.View.Status));

        var next = new SignReview();
        next.Ask(SignReview.ChangeFleet(FleetAccessLogic.RemoveCaption, 8, "removes worker host host-box2-host", "Remove it?"));
        Assert.Equal(ReviewView.Closed, next.Answer(true));
    }

    [Fact]
    public void ACancelledOrTimedOutPromptIsSaidApartFromAnyOtherFailure()
    {
        var stopped = new SignReview();
        stopped.Ask(Touch());
        stopped.Answer(true);
        var cancelled = stopped.Fail(new StepCancelledException(AdminFlow.HelloNotCompleted));
        Assert.Equal(ReviewStage.Stopped, cancelled.Stage);
        Assert.Equal("Cancelled or timed out. Nothing more was published or sent.\n\n" + AdminFlow.HelloNotCompleted, cancelled.Status);
        Assert.True(cancelled.Ended);

        var failed = new SignReview();
        failed.Ask(Touch());
        failed.Answer(true);
        var other = failed.Fail(new InvalidOperationException("The bus did not take it."));
        Assert.Equal((ReviewStage.Failed, "It did not finish.\n\nThe bus did not take it."), (other.Stage, other.Status));
        Assert.DoesNotContain("Cancelled", other.Status);
    }

    [Fact]
    public void AStepOutOfTurnChangesNothing()
    {
        var review = new SignReview();
        Assert.Equal(ReviewView.Closed, review.Answer(true));
        Assert.Equal(ReviewView.Closed, review.Hello());
        Assert.Equal(ReviewView.Closed, review.Finish("x"));
        Assert.Equal(ReviewView.Closed, review.Fail(new InvalidOperationException("x")));

        var asking = review.Ask(Touch());
        Assert.Same(asking, review.Hello());
        Assert.Same(asking, review.Finish("x"));
        Assert.Same(asking, review.Fail(new InvalidOperationException("x")));

        review.Answer(true);
        var done = review.Finish(null);
        Assert.Same(done, review.Answer(true));
        Assert.Same(done, review.Fail(new InvalidOperationException("x")));
    }

    [Theory]
    [InlineData("The operation was canceled by the user.", true)]
    [InlineData("Signing failed: 0x800704C7", true)]
    [InlineData("The operation timed out", true)]
    [InlineData("error 0x800705b4", true)]
    [InlineData("It waited too long for the key and was stopped.", true)]
    [InlineData("The request is not allowed.", true)]
    [InlineData("device not found", false)]
    [InlineData("", false)]
    public void WhatSshKeygenSaysTellsACancelOrTimeoutFromOtherFailures(string said, bool cancelled) =>
        Assert.Equal(cancelled, SignReview.IsCancelOrTimeout(said));

    [Fact]
    public void AFleetSignedHereShowsTheFleetAsTargetAndWaitsForTheTouch()
    {
        var change = Touch();

        Assert.Equal("Sign the fleet", change.Caption);
        Assert.Equal(SignReview.FleetTarget, change.Target);
        Assert.Equal("Sign fleet serial 6 with your hardware key, then publish it", change.Action);
        Assert.Equal("Adds worker host host-box2-host. Every worker host that reads its fleet from the bus takes up the new fleet.", change.Effect);
        Assert.Equal(FleetSignLogic.TouchText(6, "adds worker host host-box2-host", Document, Signing), change.Details);
        Assert.Equal(ReviewNext.Touch, change.Next);
    }

    [Fact]
    public void AFleetSignedElsewhereOrTakenOverWaitsForWindowsHello()
    {
        var fleet = new SignedFleet(Document, "made-up signature", 6, Signer);

        var publish = SignReview.PublishFleet(fleet, 5, "\n\nComposed here.");
        Assert.Equal(("Publish the fleet", SignReview.FleetTarget, ReviewNext.Hello), (publish.Caption, publish.Target, publish.Next));
        Assert.Equal($"Publish fleet serial 6, signed elsewhere by {Signer.Principal}", publish.Action);
        Assert.StartsWith("It replaces serial 5.", publish.Effect);
        Assert.Equal(FleetPublishLogic.ConfirmText(fleet, 5) + "\n\nComposed here.", publish.Details);
        Assert.StartsWith("The bus's first fleet.", SignReview.PublishFleet(fleet, null, string.Empty).Effect);

        var chosen = new TakeOver(fleet, ["host-box1-host"], []);
        var takeOver = SignReview.TakeOverFleet(chosen, null);
        Assert.Equal((FleetTakeOverLogic.Caption, ReviewNext.Hello), (takeOver.Caption, takeOver.Next));
        Assert.Equal(FleetTakeOverLogic.ReviewText(chosen, null), takeOver.Details);
        Assert.Contains("unchanged", takeOver.Action);
    }

    [Fact]
    public void AFleetChangeComposedHereGoesOnToItsOwnSigningQuestion()
    {
        var change = SignReview.ChangeFleet(FleetAccessLogic.AuthoriseCaption, 8, "authorises coord-main", "The whole question.");

        Assert.Equal((FleetAccessLogic.AuthoriseCaption, SignReview.FleetTarget, "The whole question.", ReviewNext.NextStep),
            (change.Caption, change.Target, change.Details, change.Next));
        Assert.Equal("Make fleet serial 8, for a site signer's hardware key to sign", change.Action);
        Assert.StartsWith("Authorises coord-main. ", change.Effect);
    }

    [Fact]
    public void AHostCommandNamesTheHostAndItsChannel()
    {
        var change = SignReview.HostCommand("drain", "box1", "host-box1-host", "worker-hosts", Signing);

        Assert.Equal(("Drain a host", "Worker host box1 (host-box1-host), through its channel #worker-hosts"), (change.Caption, change.Target));
        Assert.Equal("Drain: one command, signed by your hardware key", change.Action);
        Assert.Equal(HostCommandLogic.Effect("drain"), change.Effect);
        Assert.Equal(HostCommandLogic.Question("drain", "box1", "host-box1-host", "worker-hosts", Signing), change.Details);
        Assert.Equal(ReviewNext.Touch, change.Next);

        var command = HostCommandLogic.Compose("a-1", "host-box1-host", "pause", "worker-hosts", Now, "5f0c2b8e9d4a4e17b3c1a6f2e8d90b44");
        var resend = SignReview.ResendHostCommand(command);
        Assert.Equal(("Pause a host", "Worker host host-box1-host, through its channel #worker-hosts"), (resend.Caption, resend.Target));
        Assert.Equal(HostCommandLogic.ResendQuestion(command), resend.Details);
    }

    [Fact]
    public void StoppingAWorkerNamesTheWorkerAndTheTask()
    {
        var request = new StopRequest("a-1", "host-box1-host", "box1", "worker-hosts", new StopTarget("00000000-0000-4000-8000-00000000a001", "w01", 1795749480));
        var change = SignReview.StopWorker(request, Now, Signing);

        Assert.Equal((StopWorkerLogic.Caption, "Worker host host-box1-host, through its channel #worker-hosts"), (change.Caption, change.Target));
        Assert.Equal("Stop worker w01, task 00000000-0000-4000-8000-00000000a001: one command, signed by your hardware key", change.Action);
        Assert.Contains("Its folder is kept.", change.Effect);
        Assert.Equal(StopWorkerLogic.Question(request, Now, Signing), change.Details);
        Assert.Equal(ReviewNext.Touch, change.Next);
    }

    [Fact]
    public void ATokenOrASignInSaysWhatTheHostGets()
    {
        var claude = SignReview.SealToken(ClaudeTokenLogic.Kind, "box1", "host-box1-host", "worker-hosts", Signing);
        Assert.Equal((SealedSignIn.Caption(ClaudeTokenLogic.Kind), ClaudeTokenLogic.Kind.Uses, ReviewNext.Touch), (claude.Caption, claude.Effect, claude.Next));
        Assert.Equal("Send a Claude token, sealed so only that host can open it, in one command signed by your hardware key", claude.Action);
        Assert.Equal(SealedSignIn.Question(ClaudeTokenLogic.Kind, "box1", "host-box1-host", "worker-hosts", Signing), claude.Details);

        var github = SignReview.SealToken(GitHubTokenLogic.Kind, "box1", "host-box1-host", "worker-hosts", Signing);
        Assert.Equal(SealedSignIn.Caption(GitHubTokenLogic.Kind), github.Caption);

        var signIn = SignReview.DeviceSignIn(DeviceSignInLogic.Copilot, "box1", "host-box1-host", "worker-hosts", Signing);
        Assert.Equal((DeviceSignInLogic.Caption(DeviceSignInLogic.Copilot), DeviceSignInLogic.Copilot.Grants, ReviewNext.Touch), (signIn.Caption, signIn.Effect, signIn.Next));
        Assert.Equal("Sign it in to Copilot: one command, signed by your hardware key", signIn.Action);
        Assert.Equal(DeviceSignInLogic.Question(DeviceSignInLogic.Copilot, "box1", "host-box1-host", "worker-hosts", Signing), signIn.Details);
    }

    [Fact]
    public void TheToolListListsItsChangesAsTheEffect()
    {
        var changes = new[] { "adds node 22", "removes go" };
        var change = SignReview.SignTools(4, [], changes, Document, Signing);

        Assert.Equal(("Sign and publish the tool list", SignReview.ToolsTarget, ReviewNext.Touch), (change.Caption, change.Target, change.Next));
        Assert.Equal("Sign tool list serial 4 with your hardware key, then publish it", change.Action);
        Assert.Equal("adds node 22\nremoves go", change.Effect);
        Assert.Equal(ToolsSignLogic.ConfirmText(4, [], changes, Document, Signing), change.Details);
        Assert.Equal("No change from the list on the bus.", SignReview.SignTools(4, [], [], Document, Signing).Effect);
    }
}
