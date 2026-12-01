using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor;

/// <summary>
/// The Hosts page: pause, resume, drain or update one worker host with a signed command. The
/// journey is the fleet's: the question, the hardware key (PIN and touch), the same checks a
/// fleet signature gets for this purpose, Windows Hello, then the bus carries it to the host's
/// channel and the host's own status says what it did.
/// </summary>
public partial class MainWindow
{
    /// <summary>
    /// The command this app last signed for each host, by the host's agent id. In memory only:
    /// nothing is written to disk, so after a restart the operator sends again. Only a host's
    /// report naming one of these nonces is ever shown as an answer.
    /// </summary>
    private readonly Dictionary<string, SignedHostCommand> _hostCommands = new(StringComparer.Ordinal);

    internal async void HostCommand_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<HostCard>(sender) is { } card && (sender as Button)?.CommandParameter is string verb)
            await RunBusy(() => CommandHostAsync(card, verb), sender);
    }

    /// <summary>
    /// Everything that would make a command impossible is refused before the question, so the key
    /// is never asked to sign one that cannot go. A command signed earlier that the bus did not
    /// take is sent again unchanged, with its request id, rather than signed anew.
    /// </summary>
    private async Task CommandHostAsync(HostCard card, string verb)
    {
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(HostCommandLogic.NeedsOperator);
        HostCommandLogic.RequireSendable(card.Agent, verb, card.Channel);
        var earlier = _hostCommands.GetValueOrDefault(card.AgentId);
        await (HostCommandLogic.CanResend(earlier, verb, DateTimeOffset.UtcNow)
            ? ResendHostCommandAsync(earlier!)
            : SignHostCommandAsync(card, verb));
    }

    /// <summary>
    /// The question, the key, the checks, Windows Hello, then the post. A No anywhere sends
    /// nothing. With no key file on this PC the app says so: a command lives five minutes, so it is
    /// never saved for signing elsewhere.
    /// </summary>
    private async Task SignHostCommandAsync(HostCard card, string verb)
    {
        var tool = _platform.HardwareSigningTool ?? throw new InvalidOperationException(HostCommandLogic.NoSigningTool);
        var key = KeyToUseHere() ?? throw new InvalidOperationException(HostCommandLogic.NoSigningKey);
        if (!_platform.Confirm(this, HostCommandLogic.Question(verb, card.Name, card.Agent, card.Channel, key), HostCommandLogic.Caption(verb))) return;

        // Composed after the Yes, so the five minutes start when the operator has decided.
        var command = HostCommandLogic.Compose(card.AgentId, card.Agent, verb, card.Channel, DateTimeOffset.UtcNow, HostCommandLogic.NewNonce());
        var signature = (await TouchAsync(tool, key, command.Document, HostCommandLogic.Namespace, HostCommandLogic.NotSigned, HostCommandLogic.Changed)).Replace("\r\n", "\n");
        await VerifiedSignerAsync(command.Document, signature, HostCommandLogic.Purpose);
        await RequireHelloAsync(HostCommandLogic.HelloPrompt(command));
        await PostHostCommandAsync(new SignedHostCommand(command, signature, Posted: false));
    }

    private async Task ResendHostCommandAsync(SignedHostCommand signed)
    {
        if (!_platform.Confirm(this, HostCommandLogic.ResendQuestion(signed.Command), HostCommandLogic.Caption(signed.Command.Verb))) return;
        await RequireHelloAsync(HostCommandLogic.HelloPrompt(signed.Command));
        await PostHostCommandAsync(signed);
    }

    /// <summary>
    /// Posts the bytes and the signature unchanged. The command is held before the post, so one
    /// the bus did not take can be sent again with the same request id and is carried once.
    /// A command with its own words for not being sent passes them in <paramref name="notSent"/>.
    /// </summary>
    private async Task PostHostCommandAsync(SignedHostCommand signed, Func<HostCommand, string>? notSent = null)
    {
        var command = signed.Command;
        _hostCommands[command.AgentId] = signed;
        try
        {
            await _api.SendHostCommandAsync(command.RequestId, command.Channel, command.Document, signed.Signature, CancellationToken.None);
        }
        catch (Exception error)
        {
            ShowHostCommands();
            throw new InvalidOperationException((notSent ?? HostCommandLogic.NotSentText)(command), error);
        }

        _hostCommands[command.AgentId] = signed with { Posted = true };
        ShowHostCommands();
        await LoadHostsPageAsync();
    }

    /// <summary>Puts the buttons, and what became of this app's last command, on every host's card, listed or not.</summary>
    private void ShowHostCommands()
    {
        var operatorAccess = _api.HasOperatorGrant();
        foreach (var card in _allHostCards)
            HostCommandLogic.Offer(card, operatorAccess, _hostCommands.GetValueOrDefault(card.AgentId), DateTimeOffset.UtcNow);
        ShowDeviceSignIns(_allHostCards);
        ShowStops(_allHostCards);
        ArrangeHosts();
    }
}
