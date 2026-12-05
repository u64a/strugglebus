using System.Collections.ObjectModel;
using System.IO;
using System.Text;
using System.Windows;

namespace StruggleBusMonitor;

/// <summary>
/// Admin, Worker hosts: who may task the hosts. The operator picks an agent from the bus's own
/// list and says where it may work; the app composes the fleet change, asks the hardware key to
/// sign it and publishes it. Removing a coordinator or a host goes the same way.
/// </summary>
public partial class MainWindow
{
    private readonly ObservableCollection<FleetEntryRow> _fleetEntries = [];
    private readonly ObservableCollection<AgentChoice> _accessChoices = [];

    /// <summary>Every agent that could be authorised. Only those matching the search box are put on screen.</summary>
    private IReadOnlyList<AgentChoice> _accessAllChoices = [];
    private AgentChoice? _accessAgent;

    private void InitializeFleetAccess()
    {
        FleetEntriesList.ItemsSource = _fleetEntries;
        AccessAgentsList.ItemsSource = _accessChoices;
        ShowFleetAdvanced(false);
    }

    internal async void FleetAccessReload_Click(object sender, RoutedEventArgs e) => await RunBusy(LoadFleetAccessAsync, sender);

    /// <summary>
    /// Shows what the fleet on the bus lists and which agents could be authorised. Nothing is
    /// trusted from this reading: every change reads the fleet again and verifies its signature.
    /// </summary>
    private async Task LoadFleetAccessAsync()
    {
        if (_api.Session is null) return;
        var (held, fleet) = await ListedFleetAsync();
        NoteFleetForSetup(held, fleet);
        var agents = await ManagedAgentsOrNoneAsync();
        FleetStartPanel.Visibility = VisibleWhen(!held);
        Replace(_fleetEntries, FleetAccessLogic.Rows(fleet, FleetAccessLogic.RetiredHosts(fleet, agents)));
        _accessAllChoices = FleetAccessLogic.Choices(agents, fleet, DateTimeOffset.Now);
        ShowAccessMatches();
        ChooseAccessAgent(_accessAllChoices.FirstOrDefault(choice => choice.Id == _accessAgent?.Id));
        FleetAccessSummary.Text = FleetSummary(held, fleet.Count);
        _fleetCoordinators = AdminNavLogic.Coordinators(held, _fleetUnreadable, _fleetEntries);
        ShowAdminFigures();
    }

    private string FleetSummary(bool held, int listed)
    {
        if (!held) return "The bus holds no fleet yet. Start one below.";
        return listed == 0 && _fleetUnreadable
            ? "The bus holds a fleet this app cannot read strictly, so it is not listed and cannot be changed here."
            : $"The fleet on the bus lists {_fleetEntries.Count(row => row.Kind == "coordinator")} agent(s) that may task the hosts and {_fleetEntries.Count(row => row.Kind == "host")} worker host(s)." +
              FleetAccessLogic.RetiredSummary(_fleetEntries.Count(row => row.Retired));
    }

    private bool _fleetUnreadable;

    internal async void FleetStart_Click(object sender, RoutedEventArgs e) => await RunBusy(StartFleetAsync, sender);

    internal async void FleetTakeOver_Click(object sender, RoutedEventArgs e) => await RunBusy(TakeOverFleetAsync, sender);

    /// <summary>
    /// Publishes the fleet the hosts already run, unchanged, with no file. Each offer the bus
    /// carried is checked like any signed fleet; see <see cref="FleetTakeOverLogic"/> for which
    /// one may be published.
    /// </summary>
    private async Task TakeOverFleetAsync()
    {
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(AdminFlow.GrantNeeded);
        var offers = await HostsOffersAsync();
        var checkedOffers = new List<CheckedOffer>();
        foreach (var offer in offers) checkedOffers.Add(await CheckOfferAsync(offer));

        var chosen = FleetTakeOverLogic.Choose(checkedOffers, ReportedFleetSerials());
        if (!await ReviewAsync(SignReview.TakeOverFleet(chosen, ListedOrNull(chosen.Fleet.Body)))) return;
        await RequireHelloAsync(FleetTakeOverLogic.HelloPrompt(chosen.Fleet.Serial));

        var published = await _api.PublishSiteDocumentAsync(
            FleetPublishLogic.DocumentName, chosen.Fleet.Serial, chosen.Fleet.Body, chosen.Fleet.Signature, chosen.Fleet.Signer.Fingerprint,
            FleetTakeOverLogic.Reason(chosen), CancellationToken.None);
        ShowFleetResult(FleetTakeOverLogic.ResultText(chosen, published.StoredAt));
        await LoadFleetAccessAsync();
    }

    /// <summary>The offers the bus holds, when it can carry them and holds no fleet of its own.</summary>
    private async Task<IReadOnlyList<FleetOffer>> HostsOffersAsync()
    {
        try
        {
            var (held, offers) = await _api.GetFleetOffersAsync(CancellationToken.None);
            return held ? throw new InvalidOperationException(FleetTakeOverLogic.BusHoldsFleet) : offers;
        }
        catch (BusApiException error) when (AdminFlow.IsLegacyBus(error))
        {
            throw new InvalidOperationException(FleetTakeOverLogic.BusTooOld);
        }
    }

    /// <summary>One offer through every check a signed fleet gets. A refusal is kept with its reason, to be shown.</summary>
    private async Task<CheckedOffer> CheckOfferAsync(FleetOffer offer)
    {
        try
        {
            return new CheckedOffer(offer, await VerifiedAsync(offer.Fleet, offer.Signature), null);
        }
        catch (InvalidOperationException refused)
        {
            return new CheckedOffer(offer, null, refused.Message);
        }
    }

    /// <summary>What a fleet lists, or null when it is outside the strict reading.</summary>
    private static IReadOnlyList<FleetAgent>? ListedOrNull(byte[] body)
    {
        try
        {
            return FleetCompose.Agents(Encoding.UTF8.GetString(body));
        }
        catch (FleetRefusedException)
        {
            return null;
        }
    }

    /// <summary>
    /// A site's first fleet, composed here so a new operator needs no file. Only when the bus
    /// holds none and no host reports one; see <see cref="FleetCompose.Start"/>.
    /// </summary>
    private async Task StartFleetAsync()
    {
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(AdminFlow.GrantNeeded);
        var held = await _api.GetSiteDocumentAsync(FleetPublishLogic.DocumentName, CancellationToken.None) is not null;
        var owner = FleetOwner.Text;
        var first = Encoding.UTF8.GetBytes(FleetCompose.Start(owner, held, ReportedFleetSerials()));
        if (!await ReviewAsync(SignReview.ChangeFleet(FleetAccessLogic.StartCaption, 1, FleetAccessLogic.Starts(owner), FleetAccessLogic.StartText))) return;
        await FinishChangeAsync((first, 1, FleetAccessLogic.StartText), FleetAccessLogic.Starts(owner));
    }

    private static void Replace<T>(ObservableCollection<T> list, IEnumerable<T> items)
    {
        list.Clear();
        foreach (var item in items) list.Add(item);
    }

    /// <summary>
    /// Whether the bus holds a fleet, and what it lists, for display. An older bus counts as
    /// holding one, so that no fleet is started against a bus that cannot say; a fleet outside the
    /// strict reading is held but lists nothing.
    /// </summary>
    private async Task<(bool Held, IReadOnlyList<FleetAgent> Listed)> ListedFleetAsync()
    {
        _fleetUnreadable = false;
        try
        {
            var stored = await _api.GetSiteDocumentAsync(FleetPublishLogic.DocumentName, CancellationToken.None);
            return stored is null ? (false, []) : (true, FleetCompose.Agents(Encoding.UTF8.GetString(stored.Body)));
        }
        catch (Exception error) when (error is FleetRefusedException || (error is BusApiException bus && AdminFlow.IsLegacyBus(bus)))
        {
            _fleetUnreadable = true;
            return (true, []);
        }
    }

    /// <summary>Every managed agent, retired ones too: a retired host in the fleet is marked for removal.</summary>
    private async Task<List<ManagedAgent>> ManagedAgentsOrNoneAsync()
    {
        try
        {
            return await _api.GetManagedAgentsAsync(includeRetired: true, CancellationToken.None);
        }
        catch (BusApiException error) when (AdminFlow.IsLegacyBus(error))
        {
            return [];
        }
    }

    internal void AccessAgent_Click(object sender, RoutedEventArgs e)
    {
        EndAccessChange();
        ChooseAccessAgent(TagOf<AgentChoice>(sender));
    }

    internal void AccessAgentSearch_TextChanged(object sender, System.Windows.Controls.TextChangedEventArgs e) => ShowAccessMatches();

    /// <summary>Puts the few agents that match the search on screen, and says how many more there are.</summary>
    private void ShowAccessMatches()
    {
        Replace(_accessChoices, FleetAccessLogic.Matching(_accessAllChoices, AccessAgentSearch.Text));
        AccessAgentSearchText.Text = FleetAccessLogic.SearchText(_accessAllChoices, AccessAgentSearch.Text);
    }

    /// <summary>
    /// Keeps the site's repository locations as soon as the operator leaves the box, so they are
    /// there after a restart without a host having to be created first.
    /// </summary>
    internal void HostRemotes_LostFocus(object sender, RoutedEventArgs e) => KeepRemotes();

    private void KeepRemotes()
    {
        // What is typed is shown as it will be written: in lower case.
        if (AddHostLogic.AddressText(HostRemotes.Text) is var written && written != HostRemotes.Text) HostRemotes.Text = written;
        if (_settings.HostRemotes == HostRemotes.Text) return;
        _settings.HostRemotes = HostRemotes.Text;
        ShowSetup();
        _settings.Save();
    }

    private void ChooseAccessAgent(AgentChoice? agent)
    {
        _accessAgent = agent;
        AccessAgentText.Text = AccessAgentWords(agent);
    }

    /// <summary>While a change is being made the form is about that coordinator, whichever agent was chosen before.</summary>
    private string AccessAgentWords(AgentChoice? agent)
    {
        if (_accessChanging is { } row) return FleetAccessLogic.Changing(row.Name);
        return agent is null ? "No agent chosen yet." : "Chosen:  " + agent.Identity;
    }

    private AccessForm ReadAccessForm() => new(
        _accessAgent, AccessProject.Text, AccessNotesRepo.Text, AccessNotesChannel.Text, AccessRepos.Text);

    private void ShowAccessForm(AccessForm form)
    {
        AccessProject.Text = form.Project;
        AccessNotesRepo.Text = form.NotesRepo;
        AccessNotesChannel.Text = form.NotesChannel;
        AccessRepos.Text = form.Repos;
        ChooseAccessAgent(form.Agent);
    }

    /// <summary>The coordinator whose values the form is changing, or null while it authorises a new one.</summary>
    private FleetEntryRow? _accessChanging;

    /// <summary>What the form held before Change filled it, put back when the change ends.</summary>
    private AccessForm? _accessBeforeChange;

    internal void FleetEntryChange_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<FleetEntryRow>(sender) is { CanChange: true } row) StartAccessChange(row);
    }

    /// <summary>Fills the form with the coordinator's values from the fleet last read, and makes its button sign a change.</summary>
    private void StartAccessChange(FleetEntryRow row)
    {
        _accessBeforeChange ??= ReadAccessForm();
        _accessChanging = row;
        ShowAccessForm(FleetAccessLogic.FormFor(row));
        AccessAuthoriseButton.Content = FleetAccessLogic.ChangeButton;
        AccessChangeCancelButton.Visibility = Visibility.Visible;
    }

    internal void AccessChangeCancel_Click(object sender, RoutedEventArgs e) => EndAccessChange();

    /// <summary>Puts the form back as it was before Change, ready to authorise an agent again.</summary>
    private void EndAccessChange()
    {
        if (_accessBeforeChange is not { } before) return;
        _accessChanging = null;
        _accessBeforeChange = null;
        ShowAccessForm(before);
        AccessAuthoriseButton.Content = FleetAccessLogic.AuthoriseButton;
        AccessChangeCancelButton.Visibility = Visibility.Collapsed;
    }

    internal async void AccessAuthorise_Click(object sender, RoutedEventArgs e) => await RunBusy(AuthoriseOrChangeAsync, sender);

    private Task AuthoriseOrChangeAsync() => _accessChanging is { } row ? ChangeAgentAsync(row) : AuthoriseAgentAsync();

    /// <summary>The site's repository locations, kept; refused in words when there is no operator access or no location.</summary>
    private IReadOnlyList<string> RemotesForAccess()
    {
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(AdminFlow.GrantNeeded);
        var remotes = AddHostLogic.Addresses(HostRemotes.Text);
        if (remotes.Count == 0) throw new InvalidOperationException(FleetAccessLogic.NoRemotes);
        KeepRemotes();
        return remotes;
    }

    /// <summary>
    /// Changes a coordinator in one signed fleet change, the same way as authorising one: the
    /// values are checked, the fleet on the bus is read and verified, the old values are taken
    /// from that fleet, not from the screen, and the operator is told what changes before
    /// anything is signed.
    /// </summary>
    private async Task ChangeAgentAsync(FleetEntryRow row)
    {
        var remotes = RemotesForAccess();
        var values = FleetAccessLogic.Values(ReadAccessForm());
        var change = await ComposeChangeAsync(current =>
        {
            var (next, old, broad) = FleetAllowList.Change(current.Text, row.Name, values, current.BusSerial, ReportedFleetSerials(), remotes);
            var hosts = FleetCompose.Agents(current.Text).Count(listed => listed.Kind == "host");
            return (next, FleetAccessLogic.ChangeText(row.Name, old, values, hosts, broad));
        });
        if (!await ReviewAsync(SignReview.ChangeFleet(FleetAccessLogic.ChangeCaption, change.Serial, FleetAccessLogic.Changes(row.Name), change.Question))) return;
        await FinishChangeAsync(change, FleetAccessLogic.Changes(row.Name));
        EndAccessChange();
    }

    /// <summary>
    /// Every check on the values comes first, then the fleet on the bus is read and verified, then
    /// the operator is told in full what the agent will be able to do, and only then is anything
    /// signed.
    /// </summary>
    private async Task AuthoriseAgentAsync()
    {
        var remotes = RemotesForAccess();
        var entry = FleetAccessLogic.Entry(ReadAccessForm());
        var agent = _accessAgent!;

        var change = await ComposeChangeAsync(current =>
        {
            var (next, broad) = FleetAllowList.Add(current.Text, entry, current.BusSerial, ReportedFleetSerials(), remotes);
            var hosts = FleetCompose.Agents(current.Text).Count(listed => listed.Kind == "host");
            return (next, FleetAccessLogic.AuthoriseText(entry, agent, hosts, broad));
        });
        if (!await ReviewAsync(SignReview.ChangeFleet(FleetAccessLogic.AuthoriseCaption, change.Serial, FleetAccessLogic.Authorises(entry.AgentName), change.Question))) return;
        await FinishChangeAsync(change, FleetAccessLogic.Authorises(entry.AgentName));
    }

    internal async void FleetEntryRemove_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<FleetEntryRow>(sender) is { } row) await RunBusy(() => RemoveFleetEntryAsync(row), sender);
    }

    private async Task RemoveFleetEntryAsync(FleetEntryRow row)
    {
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(AdminFlow.GrantNeeded);
        if (row.Retired)
        {
            ShowFleetResult(await RemoveRetiredHostAsync(row.Name) ?? FleetAccessLogic.RetiredStays(row.Name));
            await LoadFleetAccessAsync();
            return;
        }

        var change = await ComposeChangeAsync(current =>
            (FleetAllowList.Remove(current.Text, row.Kind, row.Name, current.BusSerial, ReportedFleetSerials()), FleetAccessLogic.RemoveText(row)));
        if (!await ReviewAsync(SignReview.ChangeFleet(FleetAccessLogic.RemoveCaption, change.Serial, FleetAccessLogic.Removes(row), change.Question))) return;
        await FinishChangeAsync(change, FleetAccessLogic.Removes(row));
    }

    /// <summary>
    /// The one-host removal for a retired host, from the fleet's list or straight after retiring
    /// it: the fleet on the bus is read and verified, the operator is shown exactly the lines
    /// removed, and the change is signed the usual way. Null when the operator stops before it is
    /// signed or saved; a refusal or failure throws in words.
    /// </summary>
    private async Task<string?> RemoveRetiredHostAsync(string agentName)
    {
        var change = await ComposeChangeAsync(current =>
            (FleetAllowList.Remove(current.Text, "host", agentName, current.BusSerial, ReportedFleetSerials()),
             FleetAccessLogic.RetiredHostText(agentName, FleetAllowList.TableText(current.Text, "host", agentName))));
        if (!await ReviewAsync(SignReview.ChangeFleet(FleetAccessLogic.RemoveCaption, change.Serial, FleetAccessLogic.RemovesRetired(agentName), change.Question))) return null;
        return await SignOrHandOverAsync(change, FleetAccessLogic.RemovesRetired(agentName));
    }

    /// <summary>Reads and verifies the fleet on the bus, then composes the next one. A refusal comes back in words with a way forward.</summary>
    private async Task<(byte[] Next, long Serial, string Question)> ComposeChangeAsync(Func<(string Text, long BusSerial), (string Next, string Question)> compose)
    {
        var current = await ReadCurrentFleetAsync();
        try
        {
            var (next, question) = compose((Encoding.UTF8.GetString(current.Fleet.Body), current.BusSerial));
            return (new UTF8Encoding(encoderShouldEmitUTF8Identifier: false).GetBytes(next), current.BusSerial + 1, question);
        }
        catch (FleetRefusedException refusal)
        {
            throw new InvalidOperationException(FleetAccessLogic.RefusalText(refusal));
        }
    }

    /// <summary>Signs and publishes when a hardware key can be asked on this PC; otherwise saves the document for signing elsewhere.</summary>
    private async Task FinishChangeAsync((byte[] Next, long Serial, string Question) change, string words)
    {
        ShowFleetResult(await SignOrHandOverAsync(change, words) ?? FleetJoinLogic.NothingChanged);
        await LoadFleetAccessAsync();
    }

    /// <summary>What came of signing and publishing, or of saving for signing elsewhere; null when the operator stopped first.</summary>
    private async Task<string?> SignOrHandOverAsync((byte[] Next, long Serial, string Question) change, string words) =>
        SigningKeyHere() is { } key
            ? await SignAndPublishAsync(change.Next, words, key)
            : await HandOverForSigningAsync(change.Next, change.Serial, words);

    private async Task<string?> HandOverForSigningAsync(byte[] next, long serial, string words)
    {
        if (_platform.PickFleetSavePath(this) is not { } path) return null;
        await File.WriteAllBytesAsync(path, next);
        await File.WriteAllTextAsync(FleetJoinLogic.SignersPath(path), FleetJoinLogic.SignersFile(FleetPublishLogic.Signers(HostSigners.Text)));
        _composedFleet = next;
        _composedFor = words;
        return FleetAccessLogic.SavedText(path, serial, words);
    }
}
