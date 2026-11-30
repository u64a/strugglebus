using System.Security.Cryptography;
using System.Windows;

namespace StruggleBusMonitor;

/// <summary>
/// The Hosts page: give one worker host a fine-grained GitHub token, which the host gives to gh,
/// git and Copilot. The same steps as the Claude token (the host's key, the box, the question, the
/// hardware key, the checks, Windows Hello and one post), sealed under the GitHub token's own info
/// text. What is pasted is checked first in the owner's words, and one that does not look like a
/// fine-grained token is warned of before anything else is asked. The box is emptied whatever happens.
/// </summary>
public partial class MainWindow
{
    /// <summary>The host the GitHub token box is open for. Null while it is closed.</summary>
    private HostCard? _gitHubTokenCard;

    internal async void GitHubToken_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<HostCard>(sender) is { } card) await RunBusy(() => OpenGitHubTokenAsync(card), sender);
    }

    internal async void GitHubTokenSend_Click(object sender, RoutedEventArgs e) => await RunBusy(SendGitHubTokenAsync, sender);

    internal void GitHubTokenCancel_Click(object sender, RoutedEventArgs e) => CloseGitHubToken();

    /// <summary>Opens GitHub's page for a new fine-grained token: a constant address, nothing from the bus.</summary>
    internal void GitHubTokenPage_Click(object sender, RoutedEventArgs e)
    {
        try { _platform.OpenLink(GitHubTokenLogic.TokenPage); }
        catch (Exception error) when (error is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            ShowNotice(NoticeKind.Failure, GitHubTokenLogic.OpenPageFailed);
        }
    }

    private async Task OpenGitHubTokenAsync(HostCard card)
    {
        if (!await MayOpenTokenBoxAsync(card, GitHubTokenLogic.Verb)) return;
        _gitHubTokenCard = card;
        GitHubTokenHeading.Text = GitHubTokenLogic.Heading(HostCommandLogic.HostLabel(card.Name, card.Agent));
        GitHubTokenPanel.Visibility = Visibility.Visible;
        GitHubTokenBox.Focus();
    }

    /// <summary>Reads the box as bytes, empties it at once, and wipes the bytes when done, sent or not.</summary>
    private async Task SendGitHubTokenAsync()
    {
        if (_gitHubTokenCard is not { } card) return;
        byte[] token;
        using (var secure = GitHubTokenBox.SecurePassword) token = SealedSignIn.TokenBytes(secure);
        CloseGitHubToken();
        try
        {
            GitHubTokenLogic.RequireToken(token);
            if (!GitHubTokenLogic.LooksFineGrained(token)
                && !_platform.Confirm(this, GitHubTokenLogic.NotFineGrainedQuestion, GitHubTokenLogic.NotFineGrainedCaption)) return;
            await SealAndSendAsync(GitHubTokenLogic.Kind, card, token);
        }
        finally
        {
            CryptographicOperations.ZeroMemory(token);
        }
    }

    /// <summary>Empties the box and puts it away. After sending, after cancelling, and before any token box opens.</summary>
    private void CloseGitHubToken()
    {
        GitHubTokenBox.Clear();
        GitHubTokenPanel.Visibility = Visibility.Collapsed;
        _gitHubTokenCard = null;
    }
}
