using System.Windows;

namespace StruggleBusMonitor;

/// <summary>
/// Admin, People (B-121e): every human on the site, your own display name, invites and removal.
/// Every change goes through Windows Hello first; a removal is reviewed in the review panel too.
/// An invite is a one-time secret, shown and wiped exactly like an onboarding package.
/// </summary>
public partial class MainWindow
{
    private IReadOnlyList<BusHuman> _people = [];

    /// <summary>The id of the person this device belongs to, as the bus says; null when it does not.</summary>
    private string? _you;
    private IReadOnlyList<BusHumanInvite> _peopleInvites = [];
    private bool _peopleLoaded;


    /// <summary>The person whose Remove… was pressed, while the reason is being typed.</summary>
    private PersonRow? _personToRemove;

    private void InitializePeople()
    {
        PeopleInviteLifetime.ItemsSource = PeopleLogic.Lifetimes;
        PeopleInviteLifetime.SelectedItem = PeopleLogic.DefaultLifetime;
    }

    private void LoadPeopleWhenChosen()
    {
        if (_adminPlace == AdminPlace.People) _ = RunBusy(LoadPeopleAsync);
    }


    internal async void PeopleReload_Click(object sender, RoutedEventArgs e) => await RunBusy(LoadPeopleAsync, sender);

    private async Task LoadPeopleAsync()
    {
        if (!_api.HasOperatorGrant())
        {
            PeopleSummary.Text = AdminFlow.GrantNeeded;
            return;
        }
        var bus = ConnectedBusVersion;
        if (BusFeatures.TooOld(bus, BusFeatures.People) is { } tooOld)
        {
            (_people, _you, _peopleInvites) = ([], null, []);
            PeopleList.ItemsSource = Array.Empty<PersonRow>();
            PeopleSummary.Text = tooOld;
            HidePeopleCards();
            return;
        }
        (_people, _you) = await _api.ListHumansAsync(CancellationToken.None);
        // A bus too old for invites is not asked for them, so the people still load.
        _peopleInvites = BusFeatures.Has(bus, BusFeatures.HumanInvites) ? await _api.ListHumanInvitesAsync(CancellationToken.None) : [];
        _peopleLoaded = true;
        ShowPeople();
    }

    private void ShowPeople()
    {
        var bus = ConnectedBusVersion;
        var rows = PeopleLogic.Rows(_people, _you, _peopleInvites, BusFeatures.Has(bus, BusFeatures.HumanRemoval));
        PeopleList.ItemsSource = rows;
        PeopleSummary.Text = PeopleLogic.Summary(_people, _you is not null);
        var you = rows.FirstOrDefault(row => row.IsYou);
        if (you is not null) PeopleDisplayName.Text = you.Human.DisplayName;
        // When the bus doesn't say who you are, your waiting invites are listed here rather than under your name.
        PeopleOwnInvites.ItemsSource = you is null ? PeopleLogic.InviteRows(_peopleInvites) : [];
        PeopleOwnInvitesPanel.Visibility = VisibleWhen(you is null && _peopleInvites.Count > 0);
        ShowPeopleCards(bus);
        ShowAdminFigures();
    }

    /// <summary>
    /// Shows only what this bus can do (B-131): with an older bus the invite card and Remove are
    /// hidden and one line says which bus they need. An unknown version hides nothing.
    /// </summary>
    private void ShowPeopleCards(BusVersion? bus)
    {
        var tooOld = BusFeatures.TooOld(bus, BusFeatures.HumanInvites, BusFeatures.HumanRemoval);
        PeopleNameCard.Visibility = Visibility.Visible;
        PeopleInviteCard.Visibility = VisibleWhen(BusFeatures.Has(bus, BusFeatures.HumanInvites));
        PeopleBusTooOld.Text = tooOld ?? string.Empty;
        PeopleBusTooOld.Visibility = VisibleWhen(tooOld is not null);
        if (!BusFeatures.Has(bus, BusFeatures.HumanRemoval)) HideRemoval();
    }

    /// <summary>A bus too old for People at all: nothing on the page can be used, so only the summary says why.</summary>
    private void HidePeopleCards()
    {
        PeopleNameCard.Visibility = Visibility.Collapsed;
        PeopleInviteCard.Visibility = Visibility.Collapsed;
        PeopleBusTooOld.Visibility = Visibility.Collapsed;
        HideRemoval();
    }

    private int? ActivePeople => _peopleLoaded ? _people.Count(human => human.IsActive) : null;

    // ---- Your name ---------------------------------------------------------------------------

    internal async void PeopleSaveName_Click(object sender, RoutedEventArgs e) => await RunBusy(SaveDisplayNameAsync, sender);

    private async Task SaveDisplayNameAsync()
    {
        var text = PeopleDisplayName.Text.Trim();
        if (PeopleLogic.DisplayNameProblem(text) is { } problem) throw new InvalidOperationException(problem);
        await RequireHelloAsync(PeopleLogic.DisplayNameHelloPrompt(text));
        var you = await _api.SetOwnDisplayNameAsync(text, CancellationToken.None);
        ShowAdminResult(PeopleLogic.DisplayNameSaved(you));
        await LoadPeopleAsync();
    }

    // ---- Invites -----------------------------------------------------------------------------

    internal async void PeopleInvite_Click(object sender, RoutedEventArgs e) => await RunBusy(InviteAsync, sender);

    private async Task InviteAsync()
    {
        var name = PeopleInviteName.Text.Trim();
        if (PeopleLogic.NameProblem(name) is { } problem) throw new InvalidOperationException(problem);
        if (_peopleInvites.Count >= PeopleLogic.MaxWaitingInvites) throw new InvalidOperationException(PeopleLogic.TooManyInvites);
        var lifetime = (PeopleInviteLifetime.SelectedItem as InviteLifetime ?? PeopleLogic.DefaultLifetime).Lifetime;
        await RequireHelloAsync(PeopleLogic.InviteHelloPrompt(name));
        var invite = await RequestInviteAsync(name, lifetime);
        ShowOneTimeSecret(PeopleLogic.InviteTitle(invite.Name), PeopleLogic.InviteText(invite.Name, invite.ExpiresAt), invite.Invite, OneTimeSecretKind.Invite);
        PeopleInviteName.Clear();
        await LoadPeopleAsync();
    }

    private async Task<NewHumanInvite> RequestInviteAsync(string name, TimeSpan lifetime)
    {
        try
        {
            return await _api.InviteHumanAsync(name, lifetime, CancellationToken.None);
        }
        catch (BusApiException error)
        {
            throw new InvalidOperationException(PeopleLogic.InviteRefused(error));
        }
    }

    internal async void InviteRevoke_Click(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.Tag is InviteRow row) await RunBusy(() => RevokeInviteAsync(row), sender);
    }

    private async Task RevokeInviteAsync(InviteRow row)
    {
        await RequireHelloAsync(PeopleLogic.RevokeHelloPrompt(row.Invite.Name));
        try
        {
            await _api.RevokeHumanInviteAsync(row.Invite.Id, CancellationToken.None);
            ShowAdminResult(PeopleLogic.InviteRevoked(row.Invite.Name));
        }
        catch (BusApiException error) when (error.StatusCode == 404)
        {
            ShowAdminResult(PeopleLogic.InviteNotWaiting);
        }
        await LoadPeopleAsync();
    }

    // ---- Removal -----------------------------------------------------------------------------

    internal void PersonRemove_Click(object sender, RoutedEventArgs e)
    {
        if ((sender as FrameworkElement)?.Tag is not PersonRow row) return;
        _personToRemove = row;
        PeopleRemoveTitle.Text = $"Remove {row.Label}";
        PeopleRemoveReason.Clear();
        PeopleRemoveCard.Visibility = Visibility.Visible;
        PeopleRemoveReason.Focus();
    }

    internal void PeopleRemoveCancel_Click(object sender, RoutedEventArgs e) => HideRemoval();

    private void HideRemoval()
    {
        _personToRemove = null;
        PeopleRemoveReason.Clear();
        PeopleRemoveCard.Visibility = Visibility.Collapsed;
    }

    internal async void PeopleRemoveGo_Click(object sender, RoutedEventArgs e)
    {
        if (_personToRemove is { } row) await RunBusy(() => RemovePersonAsync(row), sender);
    }

    /// <summary>
    /// The reason, the review panel, Windows Hello, then the removal. A second removal soon after
    /// another is held by the bus: it is reviewed and confirmed with Windows Hello again, carrying
    /// the bus's confirmation id.
    /// </summary>
    private async Task RemovePersonAsync(PersonRow row)
    {
        var reason = PeopleRemoveReason.Text.Trim();
        if (PeopleLogic.ReasonProblem(reason) is { } problem) throw new InvalidOperationException(problem);
        if (!await ReviewAsync(PeopleLogic.RemovalReview(row, reason))) return;
        await RequireHelloAsync(PeopleLogic.RemoveHelloPrompt(row));
        var removal = await SendRemovalAsync(row, reason, null);
        if (!removal.Removed) removal = await ConfirmRemovalAsync(row, reason, removal.ConfirmationId);
        if (removal is null) return;
        var text = PeopleLogic.Removed(row, removal.DevicesRevoked);
        NoteReviewResult(text);
        ShowAdminResult(text);
        HideRemoval();
        await LoadPeopleAsync();
    }

    /// <summary>The second review and Windows Hello; null when the owner cancels it.</summary>
    private async Task<HumanRemoval?> ConfirmRemovalAsync(PersonRow row, string reason, string? confirmationId)
    {
        if (!await ReviewAsync(PeopleLogic.ConfirmRemovalReview(row, reason))) return null;
        await RequireHelloAsync(PeopleLogic.ConfirmRemoveHelloPrompt(row));
        var removal = await SendRemovalAsync(row, reason, confirmationId);
        return removal.Removed ? removal : throw new InvalidOperationException(PeopleLogic.StillNotConfirmed);
    }

    private async Task<HumanRemoval> SendRemovalAsync(PersonRow row, string reason, string? confirmationId)
    {
        try
        {
            return await _api.RemoveHumanAsync(row.Human.Id, reason, confirmationId, CancellationToken.None);
        }
        catch (BusApiException error) when (error.StatusCode is 404 or 409)
        {
            await LoadPeopleAsync();
            throw new InvalidOperationException(PeopleLogic.RemovalRefused(error));
        }
    }
}
