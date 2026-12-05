using System.Collections.ObjectModel;
using System.Text;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor;

/// <summary>
/// "Remove this host…": the guided removal of one worker host (worker-host/docs/host-offboarding.md).
/// The owner chooses the way, Windows Hello opens the record on the bus, and each step of the
/// checklist is carried out with the App's existing flows (the fleet change, the signed drain,
/// the retire and the revoke) or ticked by the owner with its proof, and recorded as an
/// <c>offboarding-step</c>. What goes to the bus comes from <see cref="HostRemovalLogic"/>.
/// </summary>
public partial class MainWindow
{
    private readonly ObservableCollection<RemovalRow> _removalRows = [];
    private readonly ObservableCollection<RemovalTick> _removalLeft = [];
    private readonly HashSet<string> _removalWaiting = new(StringComparer.Ordinal);
    private RemovalRecord? _removal;
    private string _removalRowsFor = string.Empty;
    private string _removalHost = string.Empty;
    private string _removalAgent = string.Empty;

    /// <summary>The record open on the removal page, or null before one is started or opened.</summary>
    internal RemovalRecord? OpenRemoval => _removal;

    internal IReadOnlyList<RemovalRow> RemovalRows => _removalRows;
    internal IReadOnlyList<RemovalTick> RemovalLeftTicks => _removalLeft;

    private RemovalMode ChosenRemovalMode => RemovalModeLost.IsChecked == true ? RemovalMode.Lost : RemovalMode.Normal;

    internal async void RemoveHost_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<HostRow>(sender) is { } row) await RunBusy(() => OpenHostRemovalAsync(row), sender);
    }

    /// <summary>Opens the removal page for a host: its earlier records, and the start of a new one.</summary>
    private async Task OpenHostRemovalAsync(HostRow row)
    {
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(AdminFlow.GrantNeeded);
        _removalAgent = row.AgentName;
        _removalHost = HostRemovalLogic.HostNameOf(row.AgentName);
        _removal = null;
        _removalWaiting.Clear();
        RemovalSteps.ItemsSource = _removalRows;
        RemovalLeftList.ItemsSource = _removalLeft;
        RemovalHostTitle.Text = _removalHost;
        RemovalLeafSan.Clear();
        RemovalCode.Clear();
        RemovalModeNormal.IsChecked = true;
        ShowAdminPlace(AdminPlace.RemoveHost);
        ShowRemoval();
        await LoadRemovalRecordsAsync();
    }

    internal void RemovalBack_Click(object sender, RoutedEventArgs e) => ShowAdminPlace(AdminPlace.Hosts);

    internal void RemovalMode_Checked(object sender, RoutedEventArgs e)
    {
        if (_ready) RemovalEffects.Text = HostRemovalLogic.Effects(ChosenRemovalMode, _removalHost);
    }

    private async Task LoadRemovalRecordsAsync()
    {
        var records = HostRemovalLogic.Records(await _api.GetOffboardingRecordsAsync(_removalHost, CancellationToken.None));
        RemovalRecordsList.ItemsSource = records;
        RemovalNoRecords.Visibility = VisibleWhen(records.Count == 0);
    }

    internal async void RemovalStart_Click(object sender, RoutedEventArgs e) => await RunBusy(StartRemovalAsync, sender);

    /// <summary>
    /// Fills the record from what the bus knows (the host's name, its service principal and its
    /// agents) and the leaf's name the owner typed, then Windows Hello, then opens it on the bus.
    /// The host reports no SID, so the account and SID are left out, as the bus allows.
    /// </summary>
    private async Task StartRemovalAsync()
    {
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(AdminFlow.GrantNeeded);
        var mode = ChosenRemovalMode;
        var leaf = RemovalLeafSan.Text.Trim();
        var principal = (await _api.GetManagedServicePrincipalsAsync(CancellationToken.None)).FirstOrDefault(found => found.Name == _removalHost);
        if (HostRemovalLogic.StartProblem(_removalHost, principal?.Name, leaf) is { } problem) throw new InvalidOperationException(problem);
        var ids = HostRemovalLogic.HostAgentIds(await _api.GetManagedAgentsAsync(includeRetired: true, CancellationToken.None), principal!.AgentNamePrefix);
        await RequireHelloAsync(HostRemovalLogic.StartHelloPrompt(_removalHost, mode));

        var id = await _api.StartOffboardingAsync(HostRemovalLogic.StartBody(_removalHost, principal.Name, ids, leaf, mode), CancellationToken.None);
        _removal = HostRemovalLogic.Started(id, _removalHost, principal.Name, mode, ids);
        _removalWaiting.Clear();
        ShowRemoval();
        await LoadRemovalRecordsAsync();
    }

    internal async void RemovalOpen_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<RemovalListed>(sender) is { } listed) await RunBusy(() => OpenRemovalRecordAsync(listed.Id), sender);
    }

    /// <summary>Rebuilds a record from its trail: an unfinished one reopens where it stopped, a finished one is read-only.</summary>
    private async Task OpenRemovalRecordAsync(string id)
    {
        var trail = await _api.GetOffboardingTrailAsync(id, CancellationToken.None);
        _removal = HostRemovalLogic.FromTrail(trail);
        _removalWaiting.Clear();
        RemovalTrail.Text = HostRemovalLogic.TrailText(trail);
        ShowRemoval();
    }

    /// <summary>Shows the start, or the record's checklist and its finish, or a finished record's trail.</summary>
    private void ShowRemoval()
    {
        var record = _removal;
        RemovalStartCard.Visibility = VisibleWhen(record is null);
        RemovalChecklistCard.Visibility = VisibleWhen(record is not null);
        RemovalFinishCard.Visibility = VisibleWhen(record is { IsFinished: false });
        RemovalTrailCard.Visibility = VisibleWhen(record is { IsFinished: true });
        RemovalEffects.Text = HostRemovalLogic.Effects(ChosenRemovalMode, _removalHost);
        if (record is null) return;
        RemovalStillOnPc.Visibility = VisibleWhen(record.Finished?.Left.Contains(HostRemovalLogic.LocalNotRemoved) == true);
        RemovalRecordTitle.Text = HostRemovalLogic.ChecklistText(record, _removalWaiting).Split('\n')[0];
        ShowRemovalRows(record);
    }

    private void ShowRemovalRows(RemovalRecord record)
    {
        if (_removalRowsFor != record.Id)
        {
            _removalRows.Clear();
            foreach (var (step, index) in HostRemovalLogic.Steps(record.Mode).Select((step, index) => (step, index)))
                _removalRows.Add(new RemovalRow(step, index + 1) { Note = HostRemovalLogic.NotYet(step) });
            ShowLeftChoices(record.Mode);
            _removalRowsFor = record.Id;
        }
        foreach (var row in _removalRows)
        {
            row.ReadOnly = record.IsFinished;
            row.State = HostRemovalLogic.StateOf(row.Step, record, _removalWaiting.Contains(row.Code));
        }
    }

    /// <summary>What the removal can say it left. In way A, "not removed from the PC" is ticked and locked.</summary>
    private void ShowLeftChoices(RemovalMode mode)
    {
        _removalLeft.Clear();
        foreach (var (code, words) in HostRemovalLogic.LeftOffered(mode))
            _removalLeft.Add(new RemovalTick(code, words, () => { })
            {
                IsLocked = code == HostRemovalLogic.LocalNotRemoved && HostRemovalLogic.MustSayNotRemoved(mode, withReport: false)
            });
        RemovalNothingLeft.Visibility = VisibleWhen(_removalLeft.Count == 0);
    }

    internal void RemovalCopy_Click(object sender, RoutedEventArgs e)
    {
        if (_removal is { } record && TryCopyToClipboard(HostRemovalLogic.ChecklistText(record, _removalWaiting)))
            ShowAdminResult("The checklist is copied.");
    }

    private RemovalRecord RequireOpenRemoval() =>
        _removal is { IsFinished: false } record ? record : throw new InvalidOperationException(HostRemovalLogic.RecordFinished);

    /// <summary>Records one outcome on the bus, then on the checklist.</summary>
    private async Task PostRemovalStepAsync(JsonObject body)
    {
        var record = RequireOpenRemoval();
        await _api.PostOffboardingStepAsync(record.Id, body, CancellationToken.None);
        _removal = HostRemovalLogic.With(record, (string)body["step"]!, (string)body["outcome"]!);
        ShowRemoval();
    }

    // ---- The checklist's actions ------------------------------------------------------------

    internal async void RemovalStep_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<RemovalRow>(sender) is { } row && (sender as Button)?.CommandParameter is string action)
            await RunBusy(() => RemovalActAsync(row, action), sender);
    }

    private Task RemovalActAsync(RemovalRow row, string action)
    {
        RequireOpenRemoval();
        return RemovalActions().GetValueOrDefault(action, failed => TickAsync(failed, HostRemovalLogic.Failed))(row);
    }

    private Dictionary<string, Func<RemovalRow, Task>> RemovalActions() => new(StringComparer.Ordinal)
    {
        ["fleet"] = _ => TakeOutOfFleetAsync(),
        ["drain"] = DrainForRemovalAsync,
        ["drain-check"] = CheckDrainedAsync,
        ["skip"] = RecordNotAvailableAsync,
        ["bus"] = RevokeOnBusAsync,
        ["device"] = _ => RevokeHostDevicesAsync(),
        ["done"] = done => TickAsync(done, HostRemovalLogic.Done)
    };

    /// <summary>
    /// The one-host fleet removal, for a live host: the fleet on the bus is read and verified, the
    /// owner reviews exactly what is removed, and the change is signed in the review panel. The
    /// step is done only once the fleet on the bus no longer lists the host; a change saved for
    /// signing elsewhere leaves it to do until it is published.
    /// </summary>
    private async Task TakeOutOfFleetAsync()
    {
        var said = await StillInFleetAsync() ? await SignFleetRemovalAsync() : string.Empty;
        if (said is null) return;
        if (await StillInFleetAsync())
        {
            ShowAdminResult(said + "\n\n" + HostRemovalLogic.FleetNotPublished);
            return;
        }
        if (said.Length > 0) ShowAdminResult(said);
        await PostRemovalStepAsync(HostRemovalLogic.StepBody("out-of-fleet", HostRemovalLogic.Done));
    }

    /// <summary>The one-host removal, reviewed and signed; what the App said of it, or null when the owner stopped.</summary>
    private async Task<string?> SignFleetRemovalAsync()
    {
        var entry = new FleetEntryRow { Kind = "host", Name = _removalAgent };
        var change = await ComposeChangeAsync(current =>
            (FleetAllowList.Remove(current.Text, "host", _removalAgent, current.BusSerial, ReportedFleetSerials()), FleetAccessLogic.RemoveText(entry)));
        if (!await ReviewAsync(SignReview.ChangeFleet(FleetAccessLogic.RemoveCaption, change.Serial, FleetAccessLogic.Removes(entry), change.Question))) return null;
        return await SignOrHandOverAsync(change, FleetAccessLogic.Removes(entry));
    }

    private async Task<bool> StillInFleetAsync()
    {
        var current = await ReadCurrentFleetAsync();
        return FleetCompose.Agents(Encoding.UTF8.GetString(current.Fleet.Body)).Any(listed => listed.Kind == "host" && listed.Name == _removalAgent);
    }

    /// <summary>The signed drain, as the Hosts page sends it. Done once the host says it is draining with no worker busy.</summary>
    private async Task DrainForRemovalAsync(RemovalRow row)
    {
        var report = await HostReportForRemovalAsync() ?? throw new InvalidOperationException(HostRemovalLogic.NoStatus(_removalAgent));
        var status = HostRemovalLogic.StatusOf(report);
        if (HostRemovalLogic.Drained(status)) await DrainedAsync(row);
        else if (await SendDrainAsync(report)) WaitForDrain(row, status);
    }

    /// <summary>The signed drain; true once the bus has taken it.</summary>
    private async Task<bool> SendDrainAsync(HostReport report)
    {
        var card = HostRemovalLogic.DrainCard(report, _removalHost);
        await CommandHostAsync(card, "drain");
        return _hostCommands.GetValueOrDefault(card.AgentId) is { Posted: true, Command.Verb: "drain" };
    }

    private void WaitForDrain(RemovalRow row, HostStatus? status)
    {
        _removalWaiting.Add(row.Code);
        row.Note = HostRemovalLogic.DrainWaiting(status);
        ShowRemoval();
    }

    private async Task CheckDrainedAsync(RemovalRow row)
    {
        var status = HostRemovalLogic.StatusOf(await HostReportForRemovalAsync());
        if (HostRemovalLogic.Drained(status)) await DrainedAsync(row);
        else row.Note = HostRemovalLogic.DrainWaiting(status);
    }

    private async Task DrainedAsync(RemovalRow row)
    {
        _removalWaiting.Remove(row.Code);
        row.Note = string.Empty;
        await PostRemovalStepAsync(HostRemovalLogic.StepBody(row.Code, HostRemovalLogic.Done));
    }

    private async Task<HostReport?> HostReportForRemovalAsync() =>
        (await _api.GetHostsStatusAsync(whole: true, CancellationToken.None)).Hosts.FirstOrDefault(report => report.Agent == _removalAgent);

    /// <summary>
    /// Retires the host's agents still active and revokes its service principal, with the same
    /// calls Admin's retire and revoke send, after one review and Windows Hello. Each is read back:
    /// the step is done only when every agent it retired reads retired and the principal reads revoked.
    /// </summary>
    private async Task RevokeOnBusAsync(RemovalRow row)
    {
        var spn = _removal!.Spn;
        var principal = await PrincipalNamedAsync(spn)
            ?? throw new InvalidOperationException($"The bus no longer lists the service principal {spn}. Reload and try again.");
        var toRetire = HostRemovalLogic.ToRetire(await _api.GetManagedAgentsAsync(includeRetired: true, CancellationToken.None), principal.AgentNamePrefix);
        if (!_platform.Confirm(this, HostRemovalLogic.BusRevokeReview(_removalHost, toRetire, principal), "Review operator action")) return;
        await RequireHelloAsync($"Retire {_removalHost}'s agents and revoke its service principal");
        await RetireAndRevokeAsync(toRetire, principal);
        await ReadBackBusAsync(row, spn, toRetire);
        _adminLoadedAt = null;
    }

    private async Task<ManagedServicePrincipal?> PrincipalNamedAsync(string spn) =>
        (await _api.GetManagedServicePrincipalsAsync(CancellationToken.None)).FirstOrDefault(found => found.Name == spn);

    private async Task RetireAndRevokeAsync(IReadOnlyList<ManagedAgent> toRetire, ManagedServicePrincipal principal)
    {
        var reason = HostRemovalLogic.Reason(_removalHost);
        foreach (var agent in toRetire)
            await _api.ControlAgentAsync(agent.Id, agent.Name, agent.CredentialEpoch, "retire", reason, CancellationToken.None);
        if (principal.Status != "revoked")
            await _api.ControlServicePrincipalAsync(principal.Id, principal.Name, principal.Version, "revoke", reason, CancellationToken.None);
    }

    /// <summary>Done only when every agent the step retired reads retired and the principal reads revoked.</summary>
    private async Task ReadBackBusAsync(RemovalRow row, string spn, IReadOnlyList<ManagedAgent> retired)
    {
        var problems = HostRemovalLogic.NotReadBack(
            await _api.GetManagedAgentsAsync(includeRetired: true, CancellationToken.None), retired.Select(agent => agent.Id).ToList(),
            await PrincipalNamedAsync(spn), spn);
        row.Note = problems.Count == 0 ? string.Empty : "Didn't read back: " + string.Join("; ", problems) + ".";
        await PostRemovalStepAsync(HostRemovalLogic.StepBody(row.Code, problems.Count == 0 ? HostRemovalLogic.Done : HostRemovalLogic.Failed));
    }

    /// <summary>Revokes the App or phone devices the bus lists for the host, read back; skipped when it lists none.</summary>
    private async Task RevokeHostDevicesAsync()
    {
        var devices = HostRemovalLogic.HostDevices(await _api.GetManagedDevicesAsync(CancellationToken.None), _removalHost);
        if (devices.Count == 0)
        {
            await PostRemovalStepAsync(HostRemovalLogic.StepBody("device-revoked", HostRemovalLogic.Skipped));
            return;
        }
        if (!_platform.Confirm(this, HostRemovalLogic.DeviceReview(_removalHost, devices), "Review operator action")) return;
        await RequireHelloAsync($"Revoke {_removalHost}'s devices");
        foreach (var device in devices)
        {
            var confirmation = await _api.RequestConfirmationAsync(OperatorAction.RevokeDevice, device.Id, CancellationToken.None);
            await _api.PerformActionAsync(confirmation, HostRemovalLogic.Reason(_removalHost), CancellationToken.None);
        }
        var revoked = (await _api.GetManagedDevicesAsync(CancellationToken.None)).Where(device => device.Status == "revoked").Select(device => device.Id).ToHashSet();
        await PostRemovalStepAsync(HostRemovalLogic.StepBody("device-revoked",
            devices.All(device => revoked.Contains(device.Id)) ? HostRemovalLogic.Done : HostRemovalLogic.Failed));
    }

    /// <summary>An owner's tick: the work is someone else's, and the tick carries the bus post that reported it.</summary>
    private Task TickAsync(RemovalRow row, string outcome) => PostRemovalStepAsync(row.Step.Work switch
    {
        RemovalWork.CaTick => HostRemovalLogic.CaBody(row.CaReport, outcome, row.ProofText),
        RemovalWork.OutsideTick when outcome == HostRemovalLogic.Done => HostRemovalLogic.OutsideBody(row.Outside.Select(tick => tick.IsChecked).ToList()),
        RemovalWork.OutsideTick => HostRemovalLogic.StepBody(row.Code, outcome),
        _ => HostRemovalLogic.TickBody(row.Code, outcome, row.ProofText)
    });

    // ---- The seams for the host-side removal -----------------------------------------------

    private Task RecordNotAvailableAsync(RemovalRow row) => row.Code switch
    {
        "unsaved-work" => RecordUnsavedWorkAsync(),
        "host-tidy" => RecordHostTidyAsync(),
        "local-removal" => RecordLocalRemovalAsync(),
        _ => RecordLeftoversCheckAsync()
    };

    /// <summary>Seam: once the signed <c>offboard</c> command exists, the host's report of work it would lose is recorded here.</summary>
    private Task RecordUnsavedWorkAsync() => RecordSkippedAsync("unsaved-work");

    /// <summary>Seam: once the signed <c>offboard</c> command exists, it is sent here and the host's tidy-up recorded.</summary>
    private Task RecordHostTidyAsync() => RecordSkippedAsync("host-tidy");

    /// <summary>Seam: once <c>bootstrap.ps1 -Offboard</c> exists, its report's eight sub-steps are recorded here.</summary>
    private Task RecordLocalRemovalAsync() => RecordSkippedAsync("local-removal");

    /// <summary>Seam: once <c>bootstrap.ps1 -Offboard</c> exists, its leftovers check is recorded here.</summary>
    private Task RecordLeftoversCheckAsync() => RecordSkippedAsync("leftovers-check");

    private async Task RecordSkippedAsync(string code)
    {
        foreach (var body in HostRemovalLogic.NotAvailableBodies(code)) await PostRemovalStepAsync(body);
    }

    internal async void RemovalImport_Click(object sender, RoutedEventArgs e) => await RunBusy(ImportHostReportAsync);

    /// <summary>
    /// Seam: importing the host's report, which comes with the host-side removal
    /// (sbworkerhost-project's part 2, <c>offboard-report-&lt;account&gt;-&lt;UTC stamp&gt;.json</c>).
    /// When it lands, this will:
    /// 1. read the file;
    /// 2. check it strictly: v, account, sid, home, mode, steps [{code, outcome, detail}], unsaved
    ///    (each labelled host-reported or admin-checked), left, leftovers and written_at, with the
    ///    step and detail codes exactly B-30a's, and nothing else;
    /// 3. recompute its confirmation code: the first 8 hex digits of the SHA-256 of the file's exact bytes;
    /// 4. show that code for the owner to compare with the one the script printed, behind Windows Hello;
    /// 5. post the four host steps from it (unsaved-work, host-tidy, local-removal, leftovers-check);
    /// 6. finish the record with that code, upper-cased.
    /// Until then the button is disabled and this says so.
    /// </summary>
    private static Task ImportHostReportAsync() => throw new InvalidOperationException(HostRemovalLogic.ImportNotYet + ".");

    // ---- The finish -------------------------------------------------------------------------

    internal async void RemovalFinish_Click(object sender, RoutedEventArgs e) => await RunBusy(() => FinishRemovalAsync(withReport: true), sender);

    internal async void RemovalFinishNoReport_Click(object sender, RoutedEventArgs e) => await RunBusy(() => FinishRemovalAsync(withReport: false), sender);

    /// <summary>
    /// Closes the record with the report's code, or with NONE and a second Windows Hello when there
    /// is no report. In way A without the report, "not removed from the PC" is always among what
    /// was left, so it can't read as a clean removal. The record is read-only afterwards.
    /// </summary>
    private async Task FinishRemovalAsync(bool withReport)
    {
        var record = RequireOpenRemoval();
        var code = withReport
            ? HostRemovalLogic.ConfirmationOf(RemovalCode.Text) ?? throw new InvalidOperationException(HostRemovalLogic.CodeNeeded)
            : HostRemovalLogic.NoReportCode;
        var left = HostRemovalLogic.LeftFor(record.Mode, withReport, _removalLeft.Where(tick => tick.IsChecked).Select(tick => tick.Code));
        if (!_platform.Confirm(this, HostRemovalLogic.FinishReview(record, code, left), HostRemovalLogic.FinishCaption)) return;
        if (!withReport) await RequireHelloAsync(HostRemovalLogic.NoReportHelloPrompt(record.HostName));

        await _api.FinishOffboardingAsync(record.Id, HostRemovalLogic.FinishBody(code, left), CancellationToken.None);
        await OpenRemovalRecordAsync(record.Id);
        await LoadRemovalRecordsAsync();
    }
}
