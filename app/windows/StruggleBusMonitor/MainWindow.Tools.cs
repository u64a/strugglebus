using System.Collections.ObjectModel;
using System.Text;
using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor;

/// <summary>One module the Gallery's search found, as the page lists it.</summary>
public sealed class GalleryMatchRow
{
    internal GalleryMatchRow(GalleryModule module) => Module = module;

    internal GalleryModule Module { get; }
    public string Label => $"{Module.Name} {Module.Version}";
    public string Detail => $"by {(Module.Authors.Length > 0 ? Module.Authors : "authors not stated")}, released {Module.Published}";
}

/// <summary>
/// Admin, Worker hosts: Host tools. The owner builds the site's tool list from PowerShell Gallery
/// modules and Python wheels, sees everything about each before signing, signs it with his
/// hardware key in the tool list's own namespace and publishes it to the bus.
/// </summary>
public partial class MainWindow
{
    private readonly ObservableCollection<ToolRow> _toolRows = [];
    private readonly ObservableCollection<GalleryMatchRow> _galleryMatches = [];
    private readonly ObservableCollection<ToolHostChoice> _toolHosts = [];
    private IReadOnlyList<ToolEntry> _toolsCurrent = [];
    private long? _toolsStoredSerial;
    private bool _toolsLoaded;
    private GalleryMatchRow? _galleryChosen;
    private PyPiPackage? _pypiFound;
    private string _pypiSearched = string.Empty;

    /// <summary>Where tools are fetched from. Tests answer with recorded responses.</summary>
    internal IToolSources ToolSources { get; set; } = new HttpToolSources();

    /// <summary>Reads a module file's Authenticode signature. Tests answer for it.</summary>
    internal Func<string, FileSignature> ReadToolSignature { get; set; } = Authenticode.Read;

    /// <summary>Now, for how old a project is. Tests set it.</summary>
    internal Func<DateTimeOffset> ToolsClock { get; set; } = () => DateTimeOffset.UtcNow;

    private IReadOnlyList<GalleryModule> _galleryVersions = [];

    private void InitializeTools()
    {
        ToolsList.ItemsSource = _toolRows;
        ToolsGalleryMatches.ItemsSource = _galleryMatches;
        ToolsHostsList.ItemsSource = _toolHosts;
    }

    internal async void ToolsReload_Click(object sender, RoutedEventArgs e) => await RunBusy(LoadToolsAsync, sender);

    /// <summary>The tool list on the bus, checked as hosts check it, the hosts it can be narrowed to, and the rows to edit.</summary>
    private async Task LoadToolsAsync()
    {
        if (_api.Session is null) return;
        SiteDocument? stored;
        try
        {
            stored = await _api.GetSiteDocumentAsync(ToolsSignLogic.DocumentName, CancellationToken.None);
        }
        catch (BusApiException error) when (ToolsSignLogic.IsBusTooOld(error))
        {
            ToolsCurrentText.Text = ToolsSignLogic.BusTooOld;
            return;
        }

        _toolsStoredSerial = stored?.Serial;
        var (tools, text) = stored is null ? ((IReadOnlyList<ToolEntry>)[], ToolsSignLogic.NothingYet) : await CheckedToolsAsync(stored);
        _toolsCurrent = tools;
        ToolsCurrentText.Text = text;
        Replace(_toolRows, ToolsEditLogic.Rows(_toolsCurrent));
        Replace(_toolHosts, (await ToolMachineNamesAsync()).Select(name => new ToolHostChoice(name)));
        ToolsHostsNone.Visibility = VisibleWhen(_toolHosts.Count == 0);
        ToolsResult.Text = string.Empty;
        _toolsLoaded = true;
        ShowToolsSignState();
    }

    /// <summary>The list on the bus once it reads strictly and its signature verifies; otherwise none, with why.</summary>
    private async Task<(IReadOnlyList<ToolEntry>, string)> CheckedToolsAsync(SiteDocument stored)
    {
        try
        {
            var list = ToolsDocument.Read(Encoding.UTF8.GetString(stored.Body));
            if (list.Serial != stored.Serial) throw new InvalidOperationException("its serial line does not match the serial the bus stored it under.");
            var signer = FleetPublishLogic.SignerOf(stored.Signature, ToolSigners(), ToolsSignLogic.Purpose);
            await RequireVerifiedAsync(stored.Body, stored.Signature.Replace("\r\n", "\n"), signer, ToolsSignLogic.Purpose);
            return (list.Tools, ToolsSignLogic.CurrentText(list.Serial, list.Tools.Count, signer.Fingerprint));
        }
        catch (InvalidOperationException error)
        {
            return ([], ToolsSignLogic.UncheckedText(stored.Serial, error.Message));
        }
    }

    private IReadOnlyList<SiteSigner> ToolSigners() => ToolsSignLogic.Signers(FleetPublishLogic.Signers(HostSigners.Text));

    private async Task<IReadOnlyList<string>> ToolMachineNamesAsync()
    {
        var (_, fleet) = await ListedFleetAsync();
        try
        {
            var status = await _api.GetHostsStatusAsync(whole: false, CancellationToken.None);
            return ToolsEditLogic.MachineNames(fleet, status.Hosts);
        }
        catch (BusApiException error) when (AdminFlow.IsLegacyBus(error))
        {
            return [];
        }
    }

    /// <summary>Sign and publish is enabled only when the list may be signed; the reason it may not is shown beside it.</summary>
    private void ShowToolsSignState()
    {
        var problem = _toolsLoaded ? ToolsEditLogic.SignProblem(_toolRows, _toolsCurrent) : "The page has not read the list on the bus yet.";
        ToolsSignButton.IsEnabled = problem is null;
        ToolsSignProblem.Text = problem ?? string.Empty;
    }

    internal void ToolTick_Click(object sender, RoutedEventArgs e) => ShowToolsSignState();

    internal void ToolSource_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<ToolRow>(sender) is { } row) _platform.OpenLink(row.SourcePage);
    }

    // ---- Add a module -------------------------------------------------------------------------

    internal async void ToolsGallerySearch_Click(object sender, RoutedEventArgs e) => await RunBusy(SearchGalleryAsync, sender);

    private async Task SearchGalleryAsync()
    {
        var text = ToolsModuleName.Text.Trim();
        if (Gallery.SearchProblem(text) is { } problem) throw new InvalidOperationException(problem);
        var found = Gallery.Modules(await ToolSources.GetAsync(Gallery.SearchAddress(text), ToolSourceRules.MostJson, CancellationToken.None));
        Replace(_galleryMatches, found.Select(module => new GalleryMatchRow(module)));
        ToolsGalleryText.Text = found.Count == 0 ? $"The PowerShell Gallery has no module matching \"{text}\"." : "Choose the module you mean.";
        ChooseGalleryModule(null, []);
    }

    internal async void ToolsGalleryMatch_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<GalleryMatchRow>(sender) is { } match) await RunBusy(() => ShowGalleryVersionsAsync(match), sender);
    }

    private async Task ShowGalleryVersionsAsync(GalleryMatchRow match)
    {
        var all = Gallery.Modules(await ToolSources.GetAsync(Gallery.VersionsAddress(match.Module.Name), ToolSourceRules.MostJson, CancellationToken.None));
        var versions = Gallery.Versions(all);
        _galleryVersions = all.Where(module => string.Equals(module.Name, match.Module.Name, StringComparison.OrdinalIgnoreCase)).ToList();
        ChooseGalleryModule(match, versions.Count > 0 ? versions : [match.Module.Version]);
    }

    private void ChooseGalleryModule(GalleryMatchRow? match, IReadOnlyList<string> versions)
    {
        _galleryChosen = match;
        if (match is null) _galleryVersions = [];
        ToolsModuleVersion.ItemsSource = versions;
        ToolsModuleVersion.SelectedIndex = versions.Count > 0 ? 0 : -1;
        ToolsModuleChosen.Text = match is null ? string.Empty : $"{match.Label}, {match.Detail}. Newest stable version first.";
        ToolsModuleAdd.IsEnabled = match is not null;
    }

    internal async void ToolsModuleAdd_Click(object sender, RoutedEventArgs e) => await RunBusy(AddModuleAsync, sender);

    private async Task AddModuleAsync()
    {
        if (_galleryChosen is not { } chosen || ToolsModuleVersion.SelectedItem is not string version) return;
        var found = await GalleryAdder.AddAsync(ToolSources, ReadToolSignature, chosen.Module.Name, version, ToolsModuleName.Text.Trim(), CancellationToken.None, _galleryVersions, ToolsClock());
        AddToolRows([found]);
    }

    // ---- Add a Python package -----------------------------------------------------------------

    internal async void ToolsPyPiLookUp_Click(object sender, RoutedEventArgs e) => await RunBusy(LookUpPyPiAsync, sender);

    private async Task LookUpPyPiAsync()
    {
        var text = ToolsPackageName.Text.Trim();
        if (Gallery.SearchProblem(text) is { } problem) throw new InvalidOperationException(problem);
        _pypiFound = null;
        ToolsPackageAdd.IsEnabled = false;
        PyPiPackage package;
        try
        {
            package = PyPi.Package(await ToolSources.GetAsync(PyPi.PackageAddress(text), ToolSourceRules.MostJson, CancellationToken.None));
        }
        catch (ToolNotFoundException)
        {
            ToolsPackageFound.Text = $"PyPI has no package named \"{text}\".";
            ToolsPackageVersion.ItemsSource = null;
            return;
        }

        ShowPyPiPackage(text, package);
    }

    private void ShowPyPiPackage(string searched, PyPiPackage package)
    {
        _pypiFound = package;
        _pypiSearched = searched;
        var versions = package.Versions.Select(version => version.Text).ToList();
        ToolsPackageVersion.ItemsSource = versions;
        ToolsPackageVersion.SelectedItem = package.Newest?.Text;
        var lookAlike = PyPi.IsLookAlike(searched, package.Name) ? $" This is not the name you typed: check it is the one you mean." : string.Empty;
        var nearMiss = WellKnown.NearMiss(ToolsDocument.Wheel, package.Name) is { } known ? $" Looks like \"{known}\": check the spelling." : string.Empty;
        var history = package.History;
        var young = history.IsNew(ToolsClock()) ? $" {PackageHistory.NewWarning}." : string.Empty;
        ToolsPackageFound.Text = $"{package.Name} on PyPI, kept by {package.Maintainer}; {history.Text}. Newest version chosen; the app adds the one wheel for Python {ToolsDocument.Python} on 64-bit Windows and every package it needs.{lookAlike}{nearMiss}{young}";
        ToolsPackageAdd.IsEnabled = versions.Count > 0;
    }

    internal async void ToolsPackageAdd_Click(object sender, RoutedEventArgs e) => await RunBusy(AddPackageAsync, sender);

    private async Task AddPackageAsync()
    {
        if (_pypiFound is null || ToolsPackageVersion.SelectedItem is not string version) return;
        var resolver = new PyPiResolver(ToolSources, _toolRows.Select(row => row.Entry).ToList(), ToolsClock());
        AddToolRows(await resolver.AddAsync(_pypiSearched, version, CancellationToken.None));
    }

    private void AddToolRows(IReadOnlyList<ToolCandidate> found)
    {
        var hosts = ToolsEditLogic.Narrowed(_toolHosts.Select(choice => (choice.Name, choice.Ticked)));
        Replace(_toolRows, ToolsEditLogic.Add(_toolRows, found, hosts));
        ToolsResult.Text = $"Added {string.Join(", ", found.Select(candidate => candidate.Entry.Label))} for {ToolsDocument.HostsText(hosts)}. Check each below before signing.";
        ShowToolsSignState();
    }

    // ---- Remove -------------------------------------------------------------------------------

    internal void ToolRemove_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<ToolRow>(sender) is not { } row) return;
        if (!_platform.Confirm(this, ToolsEditLogic.RemoveText(row, ToolsEditLogic.StillNeeding(_toolRows, row, [])), "Remove a tool")) return;
        var going = RowsGoingWith(row);
        Replace(_toolRows, _toolRows.Where(kept => !going.Contains(kept)).ToList());
        ShowToolsSignState();
    }

    /// <summary>The row, and what it alone pulled in when the owner agrees to remove that too.</summary>
    private List<ToolRow> RowsGoingWith(ToolRow row)
    {
        var alsoGoing = ToolsEditLogic.NeededOnlyBy(_toolRows, row);
        return alsoGoing.Count > 0 && _platform.Confirm(this, ToolsEditLogic.AlsoRemoveText(row, alsoGoing), "Remove what it pulled in")
            ? [row, .. alsoGoing]
            : [row];
    }

    // ---- Sign and publish ---------------------------------------------------------------------

    internal async void ToolsSign_Click(object sender, RoutedEventArgs e)
    {
        await RunBusy(SignToolsAsync, sender);
        ShowToolsSignState();
    }

    /// <summary>
    /// One journey: the serial above the bus's, the whole new list and what changed, the key's PIN
    /// and touch, every check a signature gets, Windows Hello, published.
    /// </summary>
    private async Task SignToolsAsync()
    {
        var stored = await RequireReadyToSignAsync();
        var tools = _toolRows.Select(row => row.Entry).ToList();
        var serial = ToolsDocument.NextSerial(stored);
        var document = ToolsDocument.Bytes(serial, tools);
        if (ToolsSignLogic.BodyProblem(document) is { } tooBig) throw new InvalidOperationException(tooBig);
        var key = RequireSigningKey();
        var changes = ToolsDocument.Changes(_toolsCurrent, tools);
        if (!_platform.Confirm(this, ToolsSignLogic.ConfirmText(serial, tools, changes, document, key), "Sign and publish the tool list")) return;

        var signature = (await TouchAsync(_platform.HardwareSigningTool!, key, document, ToolsSignLogic.Namespace, ToolsSignLogic.NotSigned, ToolsSignLogic.Changed)).Replace("\r\n", "\n");
        var signer = FleetPublishLogic.SignerOf(signature, ToolSigners(), ToolsSignLogic.Purpose);
        await RequireVerifiedAsync(document, signature, signer, ToolsSignLogic.Purpose);
        await PublishToolsAsync(serial, document, signature, signer, changes);
    }

    /// <summary>The serial on the bus, once the grant, the list and the bus all allow signing.</summary>
    private async Task<long?> RequireReadyToSignAsync()
    {
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(AdminFlow.GrantNeeded);
        if (ToolsEditLogic.SignProblem(_toolRows, _toolsCurrent) is { } problem) throw new InvalidOperationException(problem);
        var stored = (await _api.GetSiteDocumentAsync(ToolsSignLogic.DocumentName, CancellationToken.None))?.Serial;
        return stored == _toolsStoredSerial ? stored : throw new InvalidOperationException(ToolsSignLogic.ChangedOnBus);
    }

    private SigningKey RequireSigningKey() =>
        SigningKeyHere() ?? throw new InvalidOperationException(_platform.HardwareSigningTool is null ? FleetSignLogic.NoTool :         FleetSignLogic.NoSigningKey);

    private async Task PublishToolsAsync(long serial, byte[] document, string signature, SiteSigner signer, IReadOnlyList<string> changes)
    {
        var stored = (await _api.GetSiteDocumentAsync(ToolsSignLogic.DocumentName, CancellationToken.None))?.Serial;
        if (ToolsDocument.SerialProblem(serial, stored) is { } stale) throw new InvalidOperationException(stale);
        await RequireHelloAsync(ToolsSignLogic.HelloPrompt(serial));
        try
        {
            await _api.PublishSiteDocumentAsync(ToolsSignLogic.DocumentName, serial, document, signature, signer.Fingerprint, ToolsSignLogic.Reason(serial, changes), CancellationToken.None);
        }
        catch (BusApiException error) when (ToolsSignLogic.IsBusTooOld(error))
        {
            throw new InvalidOperationException(ToolsSignLogic.BusTooOld);
        }
        await LoadToolsAsync();
        ToolsResult.Text = ToolsSignLogic.PublishedText(serial);
    }
}
