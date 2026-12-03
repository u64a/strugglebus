using System.IO;
using System.Windows;

namespace StruggleBusMonitor;

/// <summary>Admin: the "Set up this site" checklist, and setting up a new hardware key on Security.</summary>
public partial class MainWindow
{
    /// <summary>What the last reading of the fleet on the bus showed. Null until it has been read, or when it could not be read strictly.</summary>
    private (bool Held, int Hosts, int Agents)? _setupFleet;

    /// <summary>Reads the fleet once for the checklist, when Admin opens before any tab has loaded it.</summary>
    private async Task LoadSetupAsync()
    {
        if (_api.Session is null || _setupFleet is not null) return;
        var (held, listed) = await ListedFleetAsync();
        NoteFleetForSetup(held, listed);
    }

    private void NoteFleetForSetup(bool held, IReadOnlyList<FleetAgent> listed)
    {
        var rows = FleetAccessLogic.Rows(listed);
        _setupFleet = _fleetUnreadable ? null : (held, rows.Count(row => row.Kind == "host"), rows.Count(row => row.Kind == "coordinator"));
        ShowSetup();
    }

    /// <summary>Shows the checklist while any step is left, and hides it when the fleet cannot be read or all are done.</summary>
    private void ShowSetup()
    {
        if (_setupFleet is not { } fleet)
        {
            SetupPanel.Visibility = Visibility.Collapsed;
            return;
        }

        var facts = new SetupFacts(
            FleetPublishLogic.Signers(HostSigners.Text).Count, AddHostLogic.Lines(_settings.HostRemotes).Count > 0,
            fleet.Held, fleet.Hosts, fleet.Agents);
        var items = SetupChecklistLogic.Items(facts);
        var done = SetupChecklistLogic.AllDone(items);
        SetupPanel.Visibility = VisibleWhen(!done);
        SetupList.ItemsSource = items;
        SetupText.Text = done ? string.Empty : SetupChecklistLogic.Summary(items);
    }

    internal void SetupGo_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<SetupItem>(sender) is { } item) ShowAdminPlace(AdminNavLogic.ForSetupStep(item.Tab));
    }

    internal async void NewKey_Click(object sender, RoutedEventArgs e) => await RunBusy(SetUpNewKeyAsync, sender);

    /// <summary>
    /// Makes a new key on the security key that is plugged in, then takes it down the same path
    /// as any other key: its fingerprint, the question, Windows Hello. A key the operator then
    /// declines stays on the security key and shows among the keys found on this PC.
    /// </summary>
    private async Task SetUpNewKeyAsync()
    {
        var name = NewKeyName.Text.Trim();
        if (NewKeyLogic.NameProblem(name) is { } problem) throw new InvalidOperationException(problem);
        if (_platform.HardwareSigningTool is not { } tool) throw new InvalidOperationException(NewKeyLogic.NoTool);

        if (!await ReadyToMakeAsync(tool)) return;

        var publicFile = await MakeKeyAsync(tool, name);
        NewKeyName.Clear();
        try
        {
            await AddSignerFromAsync(publicFile, NewKeyLogic.Review);
        }
        finally
        {
            ShowFoundKeys();
        }
    }

    /// <summary>Whether to go on: a security key is plugged in, or the owner carries on anyway, and it holds no key of the app's, or the owner says yes twice.</summary>
    private async Task<bool> ReadyToMakeAsync(string tool)
    {
        NewKeyText.Text = string.Empty;
        if (await _platform.SecurityKeyPluggedInAsync() == false && !_platform.Confirm(this, NewKeyLogic.NoKeyFound, NewKeyLogic.Caption)) return false;
        return await NoKeyThereOrMakeAnywayAsync(tool);
    }

    /// <summary>
    /// Asks the security key first whether it already holds one of this app's keys. When it does,
    /// or when it could not be asked, the page says so and a new key needs a second yes.
    /// </summary>
    private async Task<bool> NoKeyThereOrMakeAnywayAsync(string tool)
    {
        NewKeyText.Text = NewKeyLogic.CheckWaitText;
        string? lead;
        try
        {
            lead = NewKeyLogic.BeforeMaking(await _platform.SecurityKeyHoldsAppKeyAsync(tool));
        }
        catch (InvalidOperationException couldNot)
        {
            lead = NewKeyLogic.CouldNotCheck(couldNot.Message);
        }

        NewKeyText.Text = lead ?? string.Empty;
        return lead is null || _platform.Confirm(this, lead + "\n\n" + NewKeyLogic.MakeAnyway, NewKeyLogic.Caption);
    }

    /// <summary>
    /// Starts the tool in its own console and waits while the page says what it is waiting for,
    /// then writes to Logs how it ended and says so in one sentence. The app only waits: the
    /// owner answers everything the tool asks, in the console.
    /// </summary>
    private async Task<string> MakeKeyAsync(string tool, string name)
    {
        NoteConnection(NewKeyLogic.Started(DateTimeOffset.Now, name, tool, _platform.ToolVersion(tool)));
        NewKeyText.Text = NewKeyLogic.WaitText;
        NewKeyResult result;
        try
        {
            result = await _platform.CreateHardwareKeyAsync(tool, name);
        }
        catch
        {
            NoteConnection(NewKeyLogic.Broke(DateTimeOffset.Now, name));
            throw;
        }
        finally
        {
            NewKeyText.Text = string.Empty;
        }

        NoteConnection(NewKeyLogic.Ended(DateTimeOffset.Now, name, result));
        if (result.Outcome != NewKeyOutcome.Made) throw new InvalidOperationException(NewKeyLogic.Sentence(result));
        NewKeyText.Text = NewKeyLogic.Made(NewKeyLogic.NameOf(result.KeyFile), NewKeyLogic.FingerprintOf(await File.ReadAllTextAsync(result.PublicFile)));
        return result.PublicFile;
    }

    internal async void RestoreKey_Click(object sender, RoutedEventArgs e) => await RunBusy(RestoreKeysAsync, sender);

    /// <summary>
    /// Reads this app's keys back from the security key, for another PC or a lost .ssh folder, and
    /// says what happened, and whether each key now here is one of the site's signers. Restoring
    /// trusts nothing: a key that is not a signer only joins the list of keys found on this PC,
    /// and becomes one the usual way, with Add this key.
    /// </summary>
    private async Task RestoreKeysAsync()
    {
        if (_platform.HardwareSigningTool is not { } tool) throw new InvalidOperationException(RestoreKeyLogic.NoTool);
        RestoreKeyText.Text = RestoreKeyLogic.WaitText;
        try
        {
            var restored = await _platform.RestoreHardwareKeysAsync(tool);
            var trusted = RestoreKeyLogic.Trusted(restored, _platform.PublicKeyFiles(), FleetPublishLogic.Signers(HostSigners.Text));
            RestoreKeyText.Text = string.Join("\n", new[] { RestoreKeyLogic.Summary(restored), trusted }.Where(text => text.Length > 0));
        }
        catch
        {
            RestoreKeyText.Text = string.Empty;
            throw;
        }
        finally
        {
            ShowFoundKeys();
            ShowSigners();
            ShowSigningKey();
        }
    }
}
