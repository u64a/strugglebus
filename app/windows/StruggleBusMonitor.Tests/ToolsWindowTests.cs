using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor.Tests;

/// <summary>Admin, Worker hosts, Host tools: the owner builds, checks, signs and publishes the site's tool list.</summary>
[Collection(StaWindowAdminCollection.Name)]
public sealed class ToolsWindowTests(StaWindowAdminFixture sta)
{
    private const string ToolsRoute = "GET /api/mobile/site-documents/tools";
    private const string PublishRoute = "POST /api/mobile/site-documents/tools";
    private const string KeyFile = @"C:\keys\id_ed25519_sk_test";
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly string KeyText = Convert.ToBase64String(Key);
    private static readonly byte[] Module = ToolFiles.Zip(("Pester.psd1", "@{}"), ("Pester.psm1", "# module"));

    private const string Fleet = "serial = 5\nowner = \"Alex\"\n\n[[host]]\nagent_name = \"host-office1-host\"\nagent_id   = \"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa\"\n";

    private const string HostsStatus =
        """{"now":"2026-11-27T04:00:20Z","hosts":[{"agent_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa","agent":"host-office1-host","marked_at":"x","received_at":"2026-11-27T04:00:00Z","snapshot":{"v":2,"host":"OFFICE1"}}]}""";

    private static string Stored(string name, byte[] body, long serial, string? signature = null) => JsonSerializer.Serialize(new
    {
        name, serial, body = Convert.ToBase64String(body), signature = signature ?? SshSignatureMaker.File(Key, purpose: ToolsSignLogic.Namespace), signer_fingerprint = "SHA256:x", stored_at = "2030-01-02T03:04:05Z"
    });

    /// <summary>What the bus holds for the tool list; null for none. Publishing replaces it.</summary>
    private sealed class ToolsBus
    {
        public string? Json { get; set; }
    }

    private static StaWindowAdminScene Open(ToolsBus held, RecordedToolSources? sources = null, bool knowsTools = true)
    {
        var scene = new StaWindowAdminScene().WithSettings(settings => settings.SignerKeyFiles[KeyText] = KeyFile).Enroll();
        try
        {
            var bus = scene.Bus;
            bus.On("GET /api/mobile/site-documents/fleet", _ => StaWindowAdminBus.Ok(Stored("fleet", Encoding.UTF8.GetBytes(Fleet), 5, SshSignatureMaker.File(Key))));
            bus.On("GET /api/mobile/hosts/status", _ => StaWindowAdminBus.Ok(HostsStatus));
            if (knowsTools)
            {
                bus.On(ToolsRoute, _ => held.Json is { } json ? StaWindowAdminBus.Ok(json) : StaWindowAdminBus.Fail(404, "no such site document"));
                bus.On(PublishRoute, request =>
                {
                    var sent = JsonDocument.Parse(request.Body).RootElement;
                    held.Json = Stored("tools", Convert.FromBase64String(sent.GetProperty("body").GetString()!), sent.GetProperty("serial").GetInt64(), sent.GetProperty("signature").GetString());
                    return StaWindowAdminBus.Ok(held.Json);
                });
            }

            scene.Platform.KeyFiles.Add(KeyFile);
            scene.Platform.HardwareKey = _ => SshSignatureMaker.File(Key, purpose: ToolsSignLogic.Namespace);
            scene.Open();
            scene.Window.ToolSources = sources ?? new RecordedToolSources();
            scene.Window.ReadToolSignature = _ => new FileSignature(true, "AB", "Pester Team", "Issuer");
            scene.Window.HostSigners.Text = SshSignatureMaker.SignerLine(Key);
            scene.Window.AdminNav.IsChecked = true;
            scene.Window.ShowAdminPlace(AdminPlace.Tools);
            StaWindowAdminScene.Until(() => scene.Window.ToolsCurrentText.Text == ToolsSignLogic.BusTooOld
                || scene.Window.ToolsSignProblem.Text is { Length: > 0 } problem && !problem.StartsWith("The page has not", StringComparison.Ordinal), "the tool list");
            return scene;
        }
        catch
        {
            scene.Dispose();
            throw;
        }
    }

    private static IReadOnlyList<ToolRow> Rows(StaWindowAdminScene scene) => ((IEnumerable<ToolRow>)scene.Window.ToolsList.ItemsSource).ToList();

    private static RecordedPyPi PyPi() => new RecordedPyPi()
        .Release("requests", "2.32.3", ["idna<4,>=2.5"])
        .Release("idna", "3.10");

    private static void AddPackage(StaWindowAdminScene scene, string name)
    {
        var window = scene.Window;
        window.ToolsPackageName.Text = name;
        StaWindowAdminScene.ClickAndWait(window.ToolsPyPiLookUp);
        StaWindowAdminScene.ClickAndWait(window.ToolsPackageAdd);
    }

    [Fact]
    public void WithNoListYetThePageSaysSoAndOffersTheFleetsHosts() => sta.Run(() =>
    {
        using var scene = Open(new ToolsBus());
        var window = scene.Window;

        Assert.Equal(ToolsSignLogic.NothingYet, window.ToolsCurrentText.Text);
        Assert.Empty(Rows(scene));
        Assert.Equal(["office1"], ((IEnumerable<ToolHostChoice>)window.ToolsHostsList.ItemsSource).Select(choice => choice.Name));
        Assert.Equal(Visibility.Collapsed, window.ToolsHostsNone.Visibility);
        Assert.False(window.ToolsSignButton.IsEnabled);
        Assert.Equal("Nothing has changed from the list on the bus.", window.ToolsSignProblem.Text);
        Assert.Equal(Visibility.Visible, window.AdminToolsPanel.Visibility);
    });

    [Fact]
    public void ABusWithoutToolListsSaysItIsTooOld() => sta.Run(() =>
    {
        using var scene = Open(new ToolsBus(), knowsTools: false);

        Assert.Equal(ToolsSignLogic.BusTooOld, scene.Window.ToolsCurrentText.Text);
    });

    [Fact]
    public void AVerifiedListIsShownAndAnUntrustedOneIsNot() => sta.Run(() =>
    {
        var body = ToolsDocument.Bytes(4, [ToolsDocumentTests.Pester()]);
        using (var scene = Open(new ToolsBus { Json = Stored("tools", body, 4) }))
        {
            Assert.StartsWith("The bus holds tool list serial 4: 1 tool, signed by SHA256:", scene.Window.ToolsCurrentText.Text);
            var row = Assert.Single(Rows(scene));
            Assert.Equal("PowerShell module Pester 5.7.1", row.Title);
            scene.Window.ToolSource_Click(new Button { Tag = row }, new RoutedEventArgs());
            Assert.Equal(["https://www.powershellgallery.com/packages/Pester/5.7.1"], scene.Platform.OpenedLinks);
        }

        using (var fleetSigned = Open(new ToolsBus { Json = Stored("tools", body, 4, SshSignatureMaker.File(Key)) }))
        {
            Assert.StartsWith("The bus holds tool list serial 4, but this app does not trust it: The signature was not made for a tool list", fleetSigned.Window.ToolsCurrentText.Text);
            Assert.Empty(Rows(fleetSigned));
        }

        using var wrongSerial = Open(new ToolsBus { Json = Stored("tools", body, 5) });
        Assert.Contains("its serial line does not match", wrongSerial.Window.ToolsCurrentText.Text);
    });

    [Fact]
    public void AModuleFromTheGalleryAndAPackageFromPyPiAreSignedAndPublished() => sta.Run(() =>
    {
        var pypi = PyPi();
        pypi.Sources
            .Answer(Gallery.SearchAddress("Pester"), GalleryFeed.Feed(GalleryFeed.Entry("Pester", "5.7.1", Module)))
            .Answer(Gallery.VersionsAddress("Pester"), GalleryFeed.Feed(GalleryFeed.Entry("Pester", "5.7.1", Module), GalleryFeed.Entry("Pester", "5.6.0", Module)))
            .Answer(Gallery.ModuleAddress("Pester", "5.7.1"), GalleryFeed.Entry("Pester", "5.7.1", Module))
            .Answer(Gallery.DownloadAddress("Pester", "5.7.1"), Module);
        var held = new ToolsBus();
        using var scene = Open(held, pypi.Sources);
        var window = scene.Window;

        window.ToolsModuleName.Text = "Pester";
        StaWindowAdminScene.ClickAndWait(window.ToolsGallerySearch);
        Assert.Equal("Choose the module you mean.", window.ToolsGalleryText.Text);
        var match = Assert.Single((IEnumerable<GalleryMatchRow>)window.ToolsGalleryMatches.ItemsSource);
        Assert.Equal(("Pester 5.7.1", "by Pester Team, released 2025-01-08"), (match.Label, match.Detail));
        var pick = new Button { Tag = match };
        window.ToolsGalleryMatch_Click(pick, new RoutedEventArgs());
        StaWindowAdminScene.WaitFor(pick);
        Assert.Equal(["5.7.1", "5.6.0"], (IEnumerable<string>)window.ToolsModuleVersion.ItemsSource);
        Assert.Equal("5.7.1", window.ToolsModuleVersion.SelectedItem);
        StaWindowAdminScene.ClickAndWait(window.ToolsModuleAdd);

        ((IEnumerable<ToolHostChoice>)window.ToolsHostsList.ItemsSource).Single().Ticked = true;
        AddPackage(scene, "requests");

        Assert.Equal(["PowerShell module Pester 5.7.1", "Python package requests 2.32.3", "Python package idna 3.10"], Rows(scene).Select(row => row.Title));
        Assert.Equal(["every host", "office1", "office1"], Rows(scene).Select(row => row.Hosts));
        Assert.Equal("needed by requests", Rows(scene)[2].PulledInBy);
        Assert.StartsWith("Added wheel requests 2.32.3, wheel idna 3.10 for office1.", window.ToolsResult.Text);
        Assert.True(window.ToolsSignButton.IsEnabled);

        StaWindowAdminScene.Click(window.ToolsSignButton);
        StaWindowAdminScene.Until(() => window.ToolsResult.Text.StartsWith("Published", StringComparison.Ordinal) || scene.Notice.Length > 0, "the outcome");

        Assert.Equal(string.Empty, scene.Notice);
        Assert.Equal("Published tool list serial 1. Hosts install it within the hour while idle.", window.ToolsResult.Text);
        var confirm = scene.Platform.Confirmations.Single(asked => asked.Item2 == "Sign and publish the tool list").Item1;
        Assert.Contains("Sign and publish tool list serial 1?", confirm);
        Assert.Contains("  adds wheel idna 3.10\n", confirm);
        var signed = Assert.Single(scene.Platform.Signed);
        Assert.Equal((KeyFile, "strugglebus-tools"), (signed.KeyFile, signed.Purpose));
        var sent = JsonDocument.Parse(Assert.Single(scene.Bus.RequestsTo(PublishRoute)).Body).RootElement;
        Assert.Equal(1, sent.GetProperty("serial").GetInt64());
        Assert.Equal(signed.Document, Convert.FromBase64String(sent.GetProperty("body").GetString()!));
        var text = Encoding.UTF8.GetString(signed.Document);
        Assert.StartsWith("serial = 1\n\n[[tool]]\nkind = \"psgallery\"\nname = \"Pester\"\nversion = \"5.7.1\"\n", text);
        Assert.Contains("hosts = [\"office1\"]", text);
        Assert.Contains(ToolsSignLogic.HelloPrompt(1), scene.Platform.HelloPrompts);
        Assert.StartsWith("The bus holds tool list serial 1: 3 tools", window.ToolsCurrentText.Text);
        Assert.False(window.ToolsSignButton.IsEnabled);
    });

    [Fact]
    public void ALookAlikeNeedsItsTickAndSayingNoPublishesNothing() => sta.Run(() =>
    {
        var pypi = new RecordedPyPi().Release("requestz", "1.0");
        pypi.Sources.Answer(StruggleBusMonitor.PyPi.PackageAddress("requests"), pypi.Sources.Answers[StruggleBusMonitor.PyPi.PackageAddress("requestz").AbsoluteUri]);
        using var scene = Open(new ToolsBus(), pypi.Sources);
        var window = scene.Window;

        AddPackage(scene, "requests");

        Assert.Contains("This is not the name you typed", window.ToolsPackageFound.Text);
        Assert.False(window.ToolsSignButton.IsEnabled);
        Assert.Equal("Tick requestz to say you mean it: its name is not what you searched for.", window.ToolsSignProblem.Text);
        Rows(scene)[0].Ticked = true;
        window.ToolTick_Click(window, new RoutedEventArgs());
        Assert.True(window.ToolsSignButton.IsEnabled);

        scene.Platform.ConfirmAnswers.Enqueue(false);
        StaWindowAdminScene.Click(window.ToolsSignButton);
        StaWindowAdminScene.Until(() => scene.Platform.Confirmations.Count > 0, "the question");
        StaWindowAdminScene.Until(() => window.ToolsSignButton.IsEnabled, "the page to settle");
        Assert.Empty(scene.Platform.Signed);
        SignReviewAssert.CancelSignedNothing(scene, "Sign and publish the tool list");
        Assert.Empty(scene.Bus.RequestsTo(PublishRoute));
    });

    [Fact]
    public void RemovingAToolOffersToRemoveWhatItPulledIn() => sta.Run(() =>
    {
        using var scene = Open(new ToolsBus(), PyPi().Sources);
        AddPackage(scene, "requests");
        var requests = Rows(scene)[0];

        scene.Platform.ConfirmAnswers.Enqueue(false);
        scene.Window.ToolRemove_Click(new Button { Tag = requests }, new RoutedEventArgs());
        Assert.Equal(2, Rows(scene).Count);

        scene.Window.ToolRemove_Click(new Button { Tag = Rows(scene)[1] }, new RoutedEventArgs());
        Assert.Contains("requests still needs it", scene.Platform.Confirmations.Last().Item1);
        Assert.Equal(["requests"], Rows(scene).Select(row => row.Entry.Name));

        scene.Window.ToolRemove_Click(new Button { Tag = Rows(scene)[0] }, new RoutedEventArgs());
        Assert.Empty(Rows(scene));
    });

    [Fact]
    public void RemovingAToolAndWhatItPulledInTogether() => sta.Run(() =>
    {
        using var scene = Open(new ToolsBus(), PyPi().Sources);
        AddPackage(scene, "requests");

        scene.Window.ToolRemove_Click(new Button { Tag = Rows(scene)[0] }, new RoutedEventArgs());

        Assert.Equal("Remove what it pulled in", scene.Platform.Confirmations.Last().Item2);
        Assert.Empty(Rows(scene));
    });

    [Fact]
    public void APackagePyPiDoesNotKnowIsSaidSo() => sta.Run(() =>
    {
        using var scene = Open(new ToolsBus());
        scene.Window.ToolsPackageName.Text = "no-such-package";

        StaWindowAdminScene.ClickAndWait(scene.Window.ToolsPyPiLookUp);

        Assert.Equal("PyPI has no package named \"no-such-package\".", scene.Window.ToolsPackageFound.Text);
        Assert.False(scene.Window.ToolsPackageAdd.IsEnabled);
    });

    [Fact]
    public void AListChangedOnTheBusMeanwhileIsNotOverwritten() => sta.Run(() =>
    {
        var held = new ToolsBus();
        using var scene = Open(held, PyPi().Sources);
        AddPackage(scene, "idna");
        held.Json = Stored("tools", ToolsDocument.Bytes(1, [ToolsDocumentTests.Pester()]), 1);

        StaWindowAdminScene.Click(scene.Window.ToolsSignButton);
        StaWindowAdminScene.Until(() => scene.Notice.Length > 0, "the refusal");

        Assert.Contains(ToolsSignLogic.ChangedOnBus, scene.Notice);
        Assert.Empty(scene.Platform.Signed);
    });
}
