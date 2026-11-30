using System.Security.Cryptography;
using System.Windows;

namespace StruggleBusMonitor;

/// <summary>
/// The Hosts page: give one worker host a Claude token. First the host's sign-in key, checked
/// against the pin or confirmed against the installer's printout; then the token, in a password
/// box; then the question, the hardware key, the same checks as any command, Windows Hello and one
/// post. The token is sealed to the host's key before it leaves the box's own memory as anything
/// but ciphertext, and the box is emptied whatever happens.
/// </summary>
public partial class MainWindow
{
    /// <summary>The host the token box is open for. Null while it is closed.</summary>
    private HostCard? _tokenCard;

    internal async void ClaudeToken_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<HostCard>(sender) is { } card) await RunBusy(() => OpenClaudeTokenAsync(card), sender);
    }

    internal async void ClaudeTokenSend_Click(object sender, RoutedEventArgs e) => await RunBusy(SendClaudeTokenAsync, sender);

    internal void ClaudeTokenCancel_Click(object sender, RoutedEventArgs e) => CloseClaudeToken();

    /// <summary>
    /// Everything that would make sending impossible is refused before anything is asked, then the
    /// host's key is checked. The box opens only for a key the operator has confirmed.
    /// </summary>
    private async Task OpenClaudeTokenAsync(HostCard card)
    {
        CloseClaudeToken();
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(HostCommandLogic.NeedsOperator);
        HostCommandLogic.RequireSealedSendable(card.Agent, ClaudeTokenLogic.Verb, card.Channel);
        if (!await ConfirmHostKeyAsync(card)) return;
        _tokenCard = card;
        ClaudeTokenHeading.Text = ClaudeTokenLogic.Heading(HostCommandLogic.HostLabel(card.Name, card.Agent));
        ClaudeTokenPanel.Visibility = Visibility.Visible;
        ClaudeTokenBox.Focus();
    }

    /// <summary>
    /// The pinned key, or the operator's confirmation of a new or changed one, with Windows Hello.
    /// A host with no key, or whose fingerprint is not its key's, is refused in words. False when
    /// the operator says No: nothing is pinned and nothing is sent.
    /// </summary>
    private async Task<bool> ConfirmHostKeyAsync(HostCard card)
    {
        var pins = HostKeyPinStore.Load();
        var check = HostKeyPins.Check(card.AgentId, card.SignInKey, pins);
        var label = HostCommandLogic.HostLabel(card.Name, card.Agent);
        switch (check.State)
        {
            case HostKeyState.Pinned:
                return true;
            case HostKeyState.NoKey:
                throw new InvalidOperationException(HostKeyPins.NoKeyText(label));
            case HostKeyState.NotItsKey:
                throw new InvalidOperationException(HostKeyPins.NotItsKeyText(label));
        }
        if (!_platform.Confirm(this, HostKeyPins.Question(label, check), HostKeyPins.Caption)) return false;
        await RequireHelloAsync(HostKeyPins.HelloPrompt(card.Agent));
        HostKeyPinStore.Save(HostKeyPins.Pin(pins, card.AgentId, check.Fingerprint, DateTimeOffset.UtcNow));
        return true;
    }

    /// <summary>
    /// Reads the box as bytes, empties it at once, and wipes the bytes when done, sent or not. A
    /// No anywhere sends nothing.
    /// </summary>
    private async Task SendClaudeTokenAsync()
    {
        if (_tokenCard is not { } card) return;
        byte[] token;
        using (var secure = ClaudeTokenBox.SecurePassword) token = ClaudeTokenLogic.TokenBytes(secure);
        CloseClaudeToken();
        try
        {
            await SealAndSendAsync(card, token);
        }
        finally
        {
            CryptographicOperations.ZeroMemory(token);
        }
    }

    /// <summary>
    /// The token's form, the pin again, the key and tool, then the question. Only after the Yes is
    /// a nonce made and the token sealed under it; the bytes are wiped as soon as they are sealed.
    /// </summary>
    private async Task SealAndSendAsync(HostCard card, byte[] token)
    {
        SealedToken.RequireToken(token);
        var check = HostKeyPins.Check(card.AgentId, card.SignInKey, HostKeyPinStore.Load());
        if (check.State != HostKeyState.Pinned) throw new InvalidOperationException(HostKeyPins.NotConfirmed);
        var tool = _platform.HardwareSigningTool ?? throw new InvalidOperationException(HostCommandLogic.NoSigningTool);
        var key = KeyToUseHere() ?? throw new InvalidOperationException(HostCommandLogic.NoSigningKey);
        if (!_platform.Confirm(this, ClaudeTokenLogic.Question(card.Name, card.Agent, card.Channel, key), ClaudeTokenLogic.Caption)) return;

        var nonce = HostCommandLogic.NewNonce();
        var sealedSecret = SealedToken.Seal(token, check.Key, card.Agent, nonce, SealedToken.ClaudeInfo);
        CryptographicOperations.ZeroMemory(token);
        var command = ClaudeTokenLogic.Compose(card, nonce, sealedSecret, DateTimeOffset.UtcNow);
        var signature = (await TouchAsync(tool, key, command.Document, HostCommandLogic.Namespace, HostCommandLogic.NotSigned, HostCommandLogic.Changed)).Replace("\r\n", "\n");
        await VerifiedSignerAsync(command.Document, signature, HostCommandLogic.Purpose);
        await RequireHelloAsync(ClaudeTokenLogic.HelloPrompt(command));
        await PostHostCommandAsync(new SignedHostCommand(command, signature, Posted: false), ClaudeTokenLogic.NotSentText);
    }

    /// <summary>Empties the box and puts it away. After sending, after cancelling, and before it opens for another host.</summary>
    private void CloseClaudeToken()
    {
        ClaudeTokenBox.Clear();
        ClaudeTokenPanel.Visibility = Visibility.Collapsed;
        _tokenCard = null;
    }
}
