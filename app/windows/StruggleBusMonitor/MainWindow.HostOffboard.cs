using System.Windows;

namespace StruggleBusMonitor;

/// <summary>
/// The removal's host side (worker-host/docs/host-offboarding.md §2b and "The report"): the signed
/// <c>offboard</c> command that has a drained host tidy itself away, followed through its
/// <c>host-offboarded</c> event; and "Import the host's report…", which checks the removal
/// script's file, shows its confirmation code behind Windows Hello, posts what it reports and
/// finishes the record with that code.
/// </summary>
public partial class MainWindow
{
    private readonly Dictionary<string, HostCommand> _offboardSent = new(StringComparer.Ordinal);
    private readonly Dictionary<string, HostRemovalReport> _removalReports = new(StringComparer.Ordinal);

    /// <summary>The time a report's age is judged by; tests set it.</summary>
    internal Func<DateTimeOffset> ReportClock { get; set; } = () => DateTimeOffset.UtcNow;

    // ---- host-tidy: the signed offboard command ----------------------------------------------

    /// <summary>
    /// Sends the signed offboard command, once the host is drained. If the host has already said
    /// it tidied itself for this record, that is recorded instead and nothing is sent.
    /// </summary>
    private async Task OffboardForRemovalAsync(RemovalRow row)
    {
        var record = RequireOpenRemoval();
        if (!HostOffboardLogic.Offered(record)) throw new InvalidOperationException(HostOffboardLogic.DrainFirst);
        if (await HostTidiedAsync(record) is { } tidy)
        {
            await TidiedAsync(row, tidy);
            return;
        }
        var report = await HostReportForRemovalAsync() ?? throw new InvalidOperationException(HostRemovalLogic.NoStatus(_removalAgent));
        if (await SignOffboardAsync(record, report) is not { } sent) return;
        _offboardSent[record.Id] = sent;
        _removalWaiting.Add(row.Code);
        row.Note = HostOffboardLogic.Waiting;
        ShowRemoval();
    }

    /// <summary>The question, the key, the checks, Windows Hello, then the post; null when the owner said no.</summary>
    private async Task<HostCommand?> SignOffboardAsync(RemovalRecord record, HostReport report)
    {
        var tool = _platform.HardwareSigningTool ?? throw new InvalidOperationException(HostCommandLogic.NoSigningTool);
        var key = KeyToUseHere() ?? throw new InvalidOperationException(HostCommandLogic.NoSigningKey);
        var channel = ChannelOf(report);
        if (!await ReviewAsync(SignReview.Offboard(_removalAgent, channel, record.Id, key))) return null;

        // Composed after the Yes, so the five minutes start when the owner has decided.
        var command = HostCommandLogic.ComposeOffboard(report.AgentId, _removalAgent, channel, DateTimeOffset.UtcNow, HostCommandLogic.NewNonce(), record.Id);
        var signature = (await TouchAsync(tool, key, command.Document, HostCommandLogic.Namespace, HostCommandLogic.NotSigned, HostCommandLogic.Changed)).Replace("\r\n", "\n");
        await VerifiedSignerAsync(command.Document, signature, HostCommandLogic.Purpose);
        await RequireHelloAsync(HostOffboardLogic.HelloPrompt(_removalAgent));
        await SendOffboardAsync(command, signature);
        return command;
    }

    private static string ChannelOf(HostReport report) => report.Snapshot?.Channel ?? string.Empty;

    private async Task SendOffboardAsync(HostCommand command, string signature)
    {
        try
        {
            await _api.SendHostCommandAsync(command.RequestId, command.Channel, command.Document, signature, CancellationToken.None);
        }
        catch (Exception error)
        {
            throw new InvalidOperationException(HostOffboardLogic.NotSent, error);
        }
    }

    /// <summary>
    /// Looks for the host's event first; without one, reads its answer to the command. A refusal
    /// (not drained, say) offers the command again and says why; anything else keeps waiting.
    /// </summary>
    private async Task CheckOffboardedAsync(RemovalRow row)
    {
        var record = RequireOpenRemoval();
        if (await HostTidiedAsync(record) is { } tidy)
        {
            await TidiedAsync(row, tidy);
            return;
        }
        var sent = _offboardSent.GetValueOrDefault(record.Id);
        var last = (await HostReportForRemovalAsync())?.Snapshot?.LastCommand;
        if (HostOffboardLogic.Refused(sent, last))
        {
            _removalWaiting.Remove(row.Code);
            ShowRemoval();
        }
        row.Note = HostOffboardLogic.CheckNote(sent, last);
    }

    private async Task<HostOffboarded?> HostTidiedAsync(RemovalRecord record) =>
        HostOffboardLogic.Find(await _api.GetFullBusLogAsync(BusLogLimit, CancellationToken.None), _removalAgent, record.Id);

    /// <summary>Done with every agent confirmed retired and all four sign-outs; failed otherwise, with what didn't take.</summary>
    private async Task TidiedAsync(RemovalRow row, HostOffboarded tidy)
    {
        _removalWaiting.Remove(row.Code);
        row.Note = HostOffboardLogic.Note(tidy);
        await PostRemovalStepAsync(HostRemovalLogic.StepBody(row.Code, HostOffboardLogic.Outcome(tidy)));
    }

    // ---- The host's report ------------------------------------------------------------------

    internal async void RemovalImport_Click(object sender, RoutedEventArgs e) => await RunBusy(ImportHostReportAsync, sender);

    /// <summary>
    /// Reads the chosen file as data and checks all of it, and binds it to this removal, before
    /// anything is posted: a bad file posts nothing. The owner compares the code worked out from
    /// the file's exact bytes with the one the script printed, then Windows Hello, then the posts,
    /// then the finish with that code.
    /// </summary>
    private async Task ImportHostReportAsync()
    {
        var open = RequireOpenRemoval();
        if (_removalReports.TryGetValue(open.Id, out var imported)) throw new InvalidOperationException(HostReportLogic.AlreadyImportedWith(imported.Code));
        if (_platform.PickOffboardReport(this) is not { } path) return;
        var (report, record) = await CheckedReportAsync(open.Id, path);
        if (!_platform.Confirm(this, HostReportLogic.Review(report, record), HostReportLogic.CaptionImport)) return;
        await RequireHelloAsync(HostReportLogic.HelloPrompt(record.HostName));
        await PostReportAsync(report, record);
    }

    /// <summary>The file read and checked whole, then bound to the record as the bus has it now, and its code to any code typed in.</summary>
    private async Task<(HostRemovalReport Report, RemovalRecord Record)> CheckedReportAsync(string id, string path)
    {
        var report = HostReportLogic.Read(HostReportLogic.ReadFile(path));
        var record = HostRemovalLogic.FromTrail(await _api.GetOffboardingTrailAsync(id, CancellationToken.None));
        var problem = HostReportLogic.BindProblem(report, record, ReportClock()) ?? HostReportLogic.CodeProblem(report.Code, RemovalCode.Text);
        return problem is null ? (report, record) : throw new InvalidOperationException(problem);
    }

    private async Task PostReportAsync(HostRemovalReport report, RemovalRecord record)
    {
        _removal = record;
        _removalReports[record.Id] = report;
        foreach (var body in HostReportLogic.Bodies(report)) await PostRemovalStepAsync(body);
        NoteReport(report);
        await FinishWithReportAsync(report);
    }

    /// <summary>The rows say what the report said: the unsaved work's source, and the leftovers it found.</summary>
    private void NoteReport(HostRemovalReport report)
    {
        foreach (var row in _removalRows)
        {
            if (row.Code == "unsaved-work") row.Note = HostReportLogic.UnsavedNote(report);
            else if (row.Code == "leftovers-check") row.Note = HostReportLogic.LeftoversNote(report);
        }
    }

    /// <summary>
    /// Finishes with the report's code and what it left. If the owner stops here, the finish card
    /// holds the same code and ticks, so "Finish with this code" does the same later.
    /// </summary>
    private async Task FinishWithReportAsync(HostRemovalReport report)
    {
        var record = RequireOpenRemoval();
        var left = HostReportLogic.LeftFor(report);
        RemovalCode.Text = report.Code;
        foreach (var tick in _removalLeft)
        {
            tick.IsLocked = false;
            tick.IsChecked = left.Contains(tick.Code);
        }
        if (!_platform.Confirm(this, HostRemovalLogic.FinishReview(record, report.Code, left), HostRemovalLogic.FinishCaption)) return;
        await _api.FinishOffboardingAsync(record.Id, HostRemovalLogic.FinishBody(report.Code, left), CancellationToken.None);
        await OpenRemovalRecordAsync(record.Id);
        await LoadRemovalRecordsAsync();
    }

    /// <summary>Once a report is imported, the record finishes with its code and no other.</summary>
    private string? ImportedCodeProblem(RemovalRecord record, string code) =>
        _removalReports.TryGetValue(record.Id, out var report) && report.Code != code
            ? HostReportLogic.OtherCode(report.Code)
            : null;

    /// <summary>The import, offered for an open way-A record until a report is in; then the report's information, never posted.</summary>
    private void ShowReportImport(RemovalRecord record)
    {
        var imported = HostRemovalLogic.ReportImported(record);
        var offered = record is { IsFinished: false, Mode: RemovalMode.Normal } && !imported;
        RemovalImportButton.Visibility = VisibleWhen(offered);
        RemovalImportHint.Visibility = VisibleWhen(offered);
        RemovalFinishNoReportButton.Visibility = VisibleWhen(!imported);
        RemovalReportInfo.Text = ReportInfo(record, imported);
        RemovalReportInfo.Visibility = VisibleWhen(RemovalReportInfo.Text.Length > 0);
    }

    private string ReportInfo(RemovalRecord record, bool imported) =>
        _removalReports.TryGetValue(record.Id, out var report)
            ? HostReportLogic.Info(report)
            : imported ? HostReportLogic.ImportedEarlier : string.Empty;
}
