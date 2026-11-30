using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor;

/// <summary>
/// The Hosts page: sign one worker host in to Copilot or to GitHub (gh and git) with a device
/// code. The command is signed and sent as Pause is, with no field; the host's status then
/// carries the code, which <see cref="DeviceSignInLogic"/> lets the details show only for the
/// command this app sent. The code is never logged, saved or copied unless the owner presses Copy.
/// </summary>
public partial class MainWindow
{
    /// <summary>
    /// The device sign-in this app last sent each host, by the host's agent id. In memory only, and
    /// its nonce counts for fifteen minutes: after that, or a restart, no code is shown for it.
    /// </summary>
    private readonly Dictionary<string, SignedHostCommand> _deviceSignIns = new(StringComparer.Ordinal);

    /// <summary>The dropped codes already written to the log, so each is written once. Holds no code.</summary>
    private readonly HashSet<string> _droppedSignIns = new(StringComparer.Ordinal);

    /// <summary>When the details are next looked at again to take a code away. Null while none is waiting.</summary>
    private DateTimeOffset? _signInClearAt;

    internal async void DeviceSignIn_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<HostCard>(sender) is { } card && (sender as Button)?.CommandParameter is string verb)
            await RunBusy(() => SignInHostAsync(card, verb), sender);
    }

    /// <summary>The same refusals, in the same words, as any host command, before the question; then the question, the key, the checks, Windows Hello and one post.</summary>
    private async Task SignInHostAsync(HostCard card, string verb)
    {
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(HostCommandLogic.NeedsOperator);
        HostCommandLogic.RequireSignInSendable(card.Agent, verb, card.Channel);
        var signIn = DeviceSignInLogic.Require(verb);
        var tool = _platform.HardwareSigningTool ?? throw new InvalidOperationException(HostCommandLogic.NoSigningTool);
        var key = KeyToUseHere() ?? throw new InvalidOperationException(HostCommandLogic.NoSigningKey);
        if (!_platform.Confirm(this, DeviceSignInLogic.Question(signIn, card.Name, card.Agent, card.Channel, key), DeviceSignInLogic.Caption(signIn))) return;

        var command = HostCommandLogic.Compose(card.AgentId, card.Agent, verb, card.Channel, DateTimeOffset.UtcNow, HostCommandLogic.NewNonce());
        var signature = (await TouchAsync(tool, key, command.Document, HostCommandLogic.Namespace, HostCommandLogic.NotSigned, HostCommandLogic.Changed)).Replace("\r\n", "\n");
        await VerifiedSignerAsync(command.Document, signature, HostCommandLogic.Purpose);
        await RequireHelloAsync(DeviceSignInLogic.HelloPrompt(signIn, command));
        await PostDeviceSignInAsync(new SignedHostCommand(command, signature, Posted: false));
    }

    /// <summary>The nonce is held before the post, so a code that comes back is recognised; one the bus did not take is said so.</summary>
    private async Task PostDeviceSignInAsync(SignedHostCommand signed)
    {
        var command = signed.Command;
        _deviceSignIns[command.AgentId] = signed;
        try
        {
            await _api.SendHostCommandAsync(command.RequestId, command.Channel, command.Document, signed.Signature, CancellationToken.None);
        }
        catch (Exception error)
        {
            ShowHostCommands();
            throw new InvalidOperationException(DeviceSignInLogic.NotSentText(command), error);
        }

        _deviceSignIns[command.AgentId] = signed with { Posted = true };
        ShowHostCommands();
        await LoadHostsPageAsync();
    }

    /// <summary>
    /// Puts each host's sign-in on its card, writes any code that was not shown to the log (without
    /// the code), and takes a shown code away when it runs out.
    /// </summary>
    private void ShowDeviceSignIns(IEnumerable<HostCard> cards)
    {
        var views = cards.Select(card => (card.AgentId, View: DeviceSignInLogic.Offer(card, _deviceSignIns.GetValueOrDefault(card.AgentId), DateTimeOffset.UtcNow))).ToList();
        foreach (var (agentId, view) in views.Where(one => one.View.Dropped.Length > 0)) NoteDroppedCode(agentId, view.Dropped);
        var clearAt = views.Select(one => one.View.ClearAt).Where(at => at is not null).Min();
        if (clearAt is { } at && at != _signInClearAt) _ = ClearSignInCodeAsync(at);
    }

    private void NoteDroppedCode(string agentId, string line)
    {
        if (_droppedSignIns.Add(agentId + "\n" + line)) NoteConnection(new ConnectionEvent(DateTimeOffset.Now, "Warn", line));
    }

    /// <summary>Waits until a shown code runs out, then looks at every card again, which takes it away.</summary>
    private async Task ClearSignInCodeAsync(DateTimeOffset at)
    {
        _signInClearAt = at;
        await _platform.Delay(DeviceSignInLogic.Wait(at, DateTimeOffset.UtcNow));
        ShowHostCommands();
    }

    /// <summary>Copies the shown code, only when the owner presses Copy.</summary>
    internal void DeviceSignInCopy_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<HostCard>(sender) is { HasSignInCode: true } card) CopyToClipboard(card.SignInCode);
    }

    /// <summary>Opens GitHub's page for a device code: this app's constant, never an address from the host.</summary>
    internal void DeviceSignInPage_Click(object sender, RoutedEventArgs e)
    {
        try { _platform.OpenLink(DeviceSignInLogic.DevicePage); }
        catch (Exception error) when (error is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            ShowNotice(NoticeKind.Failure, DeviceSignInLogic.OpenPageFailed);
        }
    }
}
