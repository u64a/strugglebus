using System.Windows;

namespace StruggleBusMonitor;

/// <summary>
/// The Hosts page: stop one running worker with a signed <c>stop-worker</c> command (B-101c). The
/// journey is every host command's: the question (default Cancel), the hardware key (PIN and
/// touch), the same checks, Windows Hello, then the bus carries it to the host's channel. What the
/// question shows and the key signs is captured once, from the row the owner pressed Stop on, when
/// the question opens. One press is one fresh signature and one send: the app never sends a stop
/// again by itself. What the host then reports is said in the notice bar and written to the app's
/// log. Every decision is <see cref="StopWorkerLogic"/>'s.
/// </summary>
public partial class MainWindow
{
    /// <summary>The stops this app is making or has made, by host and task. In memory only, never written to disk.</summary>
    private readonly Dictionary<string, StopAttempt> _stops = new(StringComparer.Ordinal);

    /// <summary>The clock a stop's wait is judged by. The real time; tests move it on rather than wait five minutes.</summary>
    internal Func<DateTimeOffset> StopClock { get; set; } = () => DateTimeOffset.UtcNow;

    internal async void StopWorker_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<HostWorkerBlock>(sender) is { } block) await RunBusy(() => StopWorkerAsync(block), sender);
    }

    /// <summary>Copies a worker's whole task id, only when the owner presses Copy.</summary>
    internal void WorkerTaskCopy_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<HostWorkerBlock>(sender) is { TaskId.Length: > 0 } block) CopyToClipboard(block.TaskId);
    }

    /// <summary>
    /// Everything that would make the stop impossible is refused before the question. A stop of
    /// this task that is being signed, sent, answered or went unanswered makes a press do nothing.
    /// </summary>
    private async Task StopWorkerAsync(HostWorkerBlock block)
    {
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(HostCommandLogic.NeedsOperator);
        var card = _allHostCards.FirstOrDefault(one => one.AgentId == block.AgentId) ?? throw new InvalidOperationException(StopWorkerLogic.HostGone);
        var request = StopWorkerLogic.Capture(card, block);
        if (StopWorkerLogic.Busy(_stops.GetValueOrDefault(StopWorkerLogic.Key(request.AgentId, request.Target)))) return;
        await SignStopAsync(request);
    }

    /// <summary>The question, the key, the checks and Windows Hello, all about the captured request; the row waits meanwhile. A No anywhere sends nothing.</summary>
    private async Task SignStopAsync(StopRequest request)
    {
        var tool = _platform.HardwareSigningTool ?? throw new InvalidOperationException(HostCommandLogic.NoSigningTool);
        var key = KeyToUseHere() ?? throw new InvalidOperationException(HostCommandLogic.NoSigningKey);
        if (!_platform.ConfirmOrCancel(this, StopWorkerLogic.Question(request, DateTimeOffset.UtcNow, key), StopWorkerLogic.Caption))
        {
            NoteStop(request.Agent, request.Target, "Ok", StopWorkerLogic.LogCancelled);
            return;
        }

        var attempt = new StopAttempt(request.AgentId, request.Agent, request.Target);
        HoldStop(attempt);
        try
        {
            // Composed after the OK, so the five minutes start when the owner has decided.
            var command = HostCommandLogic.ComposeStop(request.AgentId, request.Agent, request.Channel, DateTimeOffset.UtcNow, HostCommandLogic.NewNonce(), request.Target);
            var signature = (await TouchAsync(tool, key, command.Document, HostCommandLogic.Namespace, HostCommandLogic.NotSigned, HostCommandLogic.Changed)).Replace("\r\n", "\n");
            await VerifiedSignerAsync(command.Document, signature, HostCommandLogic.Purpose);
            await RequireHelloAsync(StopWorkerLogic.HelloPrompt(request));
            await PostStopAsync(request, attempt, new SignedHostCommand(command, signature, Posted: true));
        }
        catch (Exception error)
        {
            DropStop(attempt, WindowLogic.FailureText(error));
            throw;
        }
    }

    /// <summary>The row waits, and its Stop cannot be pressed, until this stop has an outcome or is dropped.</summary>
    private void HoldStop(StopAttempt attempt)
    {
        _stops[attempt.Key] = attempt;
        ShowHostCommands();
    }

    /// <summary>A stop that was not sent is forgotten, so the row's Stop comes back; a new press signs a new command.</summary>
    private void DropStop(StopAttempt attempt, string why)
    {
        _stops.Remove(attempt.Key);
        ShowHostCommands();
        NoteStop(attempt.Agent, attempt.Target, "Warn", StopWorkerLogic.LogNotSent(why));
    }

    /// <summary>Posts the bytes and the signature unchanged, once. One the bus did not take is dropped, never sent again.</summary>
    private async Task PostStopAsync(StopRequest request, StopAttempt attempt, SignedHostCommand signed)
    {
        var command = signed.Command;
        try
        {
            await _api.SendHostCommandAsync(command.RequestId, command.Channel, command.Document, signed.Signature, CancellationToken.None);
        }
        catch (Exception error)
        {
            throw new InvalidOperationException(StopWorkerLogic.NotSentText(request), error);
        }

        _stops[attempt.Key] = attempt with { Signed = signed };
        NoteStop(attempt.Agent, attempt.Target, "Ok", StopWorkerLogic.LogSent);
        _ = LookAgainAtAsync(command.ExpiresAt + StopWorkerLogic.AnswerGrace);
        ShowHostCommands();
        await LoadHostsPageAsync();
    }

    /// <summary>Once a stop's wait is over, looks at the hosts again, so a host that never answered is said to have not answered. Nothing is sent.</summary>
    private async Task LookAgainAtAsync(DateTimeOffset at)
    {
        await _platform.Delay(DeviceSignInLogic.Wait(at, DateTimeOffset.UtcNow));
        await RefreshHostsQuietlyAsync();
    }

    /// <summary>
    /// Says what came of each stop the hosts have now answered, or that has waited too long, once
    /// each; offers Stop again on a row whose unanswered stop a later status shows still running;
    /// then puts every worker's Stop and its state on the cards.
    /// </summary>
    private void ShowStops(IReadOnlyList<HostCard> cards)
    {
        foreach (var freed in StopWorkerLogic.Freed(_stops.Values.ToList(), cards))
        {
            _stops.Remove(freed.Key);
            NoteStop(freed.Agent, freed.Target, "Ok", StopWorkerLogic.LogFreed);
        }
        foreach (var (next, outcome) in StopWorkerLogic.Outcomes(_stops.Values.ToList(), cards, StopClock()))
        {
            _stops[next.Key] = next;
            NoteStop(next.Agent, next.Target, outcome.Tone, StopWorkerLogic.LogOutcome(outcome));
            ShowNotice(outcome.Kind, outcome.Text);
        }
        foreach (var card in cards) StopWorkerLogic.Offer(card, _stops.GetValueOrDefault);
    }

    private void NoteStop(string agent, StopTarget target, string tone, string what) =>
        NoteConnection(new ConnectionEvent(DateTimeOffset.Now, tone, StopWorkerLogic.LogLine(agent, target, what)));
}
