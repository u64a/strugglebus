using Xunit;

namespace StruggleBusMonitor.Tests;

public class AddHostLogicTests
{
    private static readonly DateTimeOffset Now = new(2026, 11, 24, 4, 2, 0, TimeSpan.Zero);
    private const string Key = "AAAAC3NzaC1lZDI1NTE5AAAAIGtleWtleWtleWtleWtleWtleWtleWtleWtleWtleWtleWtleWtl";
    private const string Namespaces = "namespaces=\"strugglebus-fleet,strugglebus-host-command\"";
    private static readonly string TwoSigners = $"owner {Namespaces} sk-ssh-ed25519@openssh.com {Key} key-a\r\n\r\n  backup {Namespaces} sk-ecdsa-sha2-nistp256@openssh.com {Key} key-b  \n";
    private static readonly Session Bus = new("https://bus.example.lan/", "credential", [1, 2, 3], "device-1", "office-laptop");

    private static AddHostForm Form(string name = "Office1") =>
        new(name, Claude: true, Copilot: true, Dedicated: true, TwoSigners, "https://github.com/acme/\n", "bus", "new worker host");

    [Theory]
    [InlineData("Office1", "host-office1")]
    [InlineData("  Lab PC 2 ", "host-lab-pc-2")]
    [InlineData("host-devbox", "host-devbox")]
    [InlineData("dev_box", "host-dev-box")]
    public void TheHostIsNamedFromThePc(string typed, string prefix) =>
        Assert.Equal(prefix, AddHostLogic.Prefix(typed));

    [Fact]
    public void TheNameBoxSaysWhatTheHostWillBeCalledOrWhatIsWrong()
    {
        Assert.Equal(NameFeedback.None, AddHostLogic.NameFeedback("  "));
        Assert.Equal(new NameFeedback("It will join the bus as host-office1", false), AddHostLogic.NameFeedback("Office1"));
        Assert.True(AddHostLogic.NameFeedback("office.1").IsProblem);
        var tooLong = AddHostLogic.NameFeedback(new string('a', 27));
        Assert.True(tooLong.IsProblem);
        Assert.Contains("32 characters and the limit is 31", tooLong.Text);
        Assert.False(AddHostLogic.NameFeedback(new string('a', 26)).IsProblem);
    }

    private static ManagedAgent Agent(string name, string state = "enabled", DateTimeOffset? retiredAt = null) =>
        new("id-" + name, name, "", "", state, 1, null, [], RetiredAt: retiredAt);

    private static ManagedServicePrincipal Principal(string name, string status = "enabled") =>
        new("spn-" + name, name, name, status, 1, []);

    private static BusNames Names(params ManagedAgent[] agents) => new(agents, []);

    [Fact]
    public void ANameInUseOnTheBusIsSaidAndTheNextFreeOneOffered()
    {
        var check = AddHostLogic.Check("Desk1", Names(Agent("host-desk1-host"), Agent("host-desk1-2-host", "retired")));

        Assert.Equal(new NameFeedback("host-desk1 is already in use on the bus. Names can't be reused, so this host can be host-desk1-3.", true), check.Feedback);
        Assert.Equal("host-desk1-3", check.Offer);
        // The offered name, typed back into the box, is free.
        Assert.Equal(new HostNameCheck(AddHostLogic.NameFeedback("host-desk1-3"), null), AddHostLogic.Check("host-desk1-3", Names(Agent("host-desk1-host"))));
    }

    [Fact]
    public void ARetiredNameIsTakenTooAndSaysWhenItWasRetired()
    {
        var retired = new DateTimeOffset(2026, 12, 2, 12, 0, 0, TimeSpan.Zero);
        var day = retired.ToLocalTime().ToString("d MMM", System.Globalization.CultureInfo.InvariantCulture);

        var check = AddHostLogic.Check("DESK1", Names(Agent("host-desk1-host", "retired", retired), Agent("host-desk10-host")));

        Assert.Equal($"host-desk1 was used before (retired {day}). Names can't be reused, so this host can be host-desk1-2.", check.Feedback.Text);
        Assert.Equal("host-desk1-2", check.Offer);
        Assert.Contains("(retired).", AddHostLogic.Check("desk1", Names(Agent("host-desk1-host", "retired"))).Feedback.Text);
    }

    [Fact]
    public void AServicePrincipalHoldsTheNameWhateverItsStatusEvenWithNoAgentListed()
    {
        var names = new BusNames([], [Principal("host-desk1", "revoked"), Principal("host-desk1-2")]);

        var check = AddHostLogic.Check("desk1", names);

        Assert.Equal(new NameFeedback("host-desk1 was used before (revoked). Names can't be reused, so this host can be host-desk1-3.", true), check.Feedback);
        Assert.Equal("host-desk1-3", check.Offer);
        Assert.StartsWith("host-desk1-2 is already in use on the bus.", AddHostLogic.Check("host-desk1-2", names).Feedback.Text);
    }

    [Fact]
    public void TheNextFreeNameKeepsWithinTheLengthLimit()
    {
        var pc = new string('a', 26);
        var check = AddHostLogic.Check(pc, Names(Agent($"host-{pc}-host", "retired")));

        Assert.Equal("host-" + new string('a', 24) + "-2", check.Offer);
        Assert.Equal(AddHostLogic.MaxPrefixLength, check.Offer!.Length);
        // A shortened name never ends the PC part with a hyphen.
        Assert.Equal("host-" + new string('a', 23) + "-2", AddHostLogic.NextFreeName("host-" + new string('a', 23) + "-b-c", Names()));
        var everyNumber = Names([.. Enumerable.Range(2, 998).Select(n => Agent($"host-x-{n}")), Agent("host-x-host")]);
        Assert.Null(AddHostLogic.NextFreeName("host-x", everyNumber));
        Assert.Equal(new HostNameCheck(new NameFeedback("host-x is already in use on the bus. Type another name.", true), null), AddHostLogic.Check("x", everyNumber));
    }

    [Fact]
    public void ABusThatCannotBeReadIsSaidButNeverStopsTheOperator()
    {
        var unread = new BusNames(null, null);
        var check = AddHostLogic.Check("Office1", unread);

        Assert.Equal(new NameFeedback("It will join the bus as host-office1. Couldn't check the name with the bus.", false), check.Feedback);
        Assert.Null(check.Offer);
        Assert.Equal(NameFeedback.None, AddHostLogic.Check(" ", unread).Feedback);
        Assert.True(AddHostLogic.Check("office.1", unread).Feedback.IsProblem);
    }

    [Fact]
    public void ABusReadOnlyInPartNeverCallsTheNameFree()
    {
        Assert.Equal(new HostNameCheck(new NameFeedback("It will join the bus as host-office1. Couldn't fully check the name with the bus.", false), null),
            AddHostLogic.Check("Office1", new BusNames([], null)));
        Assert.Equal("It will join the bus as host-office1. Couldn't fully check the name with the bus.",
            AddHostLogic.Check("Office1", new BusNames(null, [])).Feedback.Text);

        var taken = AddHostLogic.Check("Office1", new BusNames(null, [Principal("host-office1")]));
        Assert.Equal("host-office1 is already in use on the bus. Names can't be reused, so this host can be host-office1-2. Couldn't fully check the name with the bus.", taken.Feedback.Text);
        Assert.Equal("host-office1-2", taken.Offer);
    }

    [Fact]
    public void LinesAndEnginesAreReadFromTheForm()
    {
        Assert.Equal(2, AddHostLogic.Lines(TwoSigners).Count);
        Assert.All(AddHostLogic.Lines(TwoSigners), line => Assert.Equal(line.Trim(), line));
        Assert.Empty(AddHostLogic.Lines(" \r\n \n"));
        Assert.Equal(["claude", "ghcp"], AddHostLogic.Engines(true, true));
        Assert.Equal(["ghcp"], AddHostLogic.Engines(false, true));
        Assert.Equal(["claude"], AddHostLogic.Engines(true, false));
        Assert.Empty(AddHostLogic.Engines(false, false));
    }

    [Fact]
    public void TheDataComesFromTheFormAndThisPcsEnrollment()
    {
        var data = AddHostLogic.Data(Form(), Bus, "CODE", Now);

        Assert.Equal(("office-laptop", "https://bus.example.lan", "host-office1", "CODE", true, "bus"),
            (data.Device, data.BusUrl, data.HostPrefix, data.EnrolCode, data.Dedicated, data.FleetSource));
        Assert.Equal(Bus.CaDer, data.CaDer);
        Assert.Equal(["https://github.com/acme/"], data.Remotes);
        Assert.Equal(2, data.Signers.Count);
        Assert.Equal(Now, data.WrittenAt);
    }

    [Fact]
    public void ACompleteFormHasNoProblem()
    {
        Assert.Null(AddHostLogic.Problem(Form(), Bus, hasGrant: true, Now));
        Assert.Null(HostEnrolFile.Problem(AddHostLogic.Data(Form(), Bus, AddHostLogic.PlaceholderCode, Now)));
    }

    /// <summary>A plain key in the site's list is never given to a host: it would stop the host starting.</summary>
    [Fact]
    public void APlainKeyInTheSiteListIsLeftOutOfTheFileAndTheResultSaysSo()
    {
        var plain = $"old {Namespaces} ssh-ed25519 {Key} key-old";
        var hardware = $"owner {Namespaces} sk-ssh-ed25519@openssh.com {Key} key-a";
        var form = Form() with { Signers = plain + "\n" + hardware + "\n" };

        var data = AddHostLogic.Data(form, Bus, AddHostLogic.PlaceholderCode, Now);
        var file = System.Text.Encoding.ASCII.GetString(HostEnrolFile.Render(data));

        Assert.Equal([hardware], data.Signers);
        Assert.Null(AddHostLogic.Problem(form, Bus, hasGrant: true, Now));
        Assert.Contains("sk-ssh-ed25519@openssh.com", file);
        Assert.DoesNotContain("key-old", file);

        var leftOut = SiteSignersLogic.LeftOut(form.Signers);
        Assert.NotNull(leftOut);
        Assert.Contains("1 plain key", leftOut);
        Assert.Contains(HostEnrolFile.SignerFingerprint(plain), leftOut);
        Assert.Contains("Only hardware security keys can sign for a host", leftOut);
        Assert.Null(SiteSignersLogic.LeftOut(TwoSigners));
        var text = AddHostLogic.ResultText("sbhost-enrol.json", data, HostEnrolFile.Render(data), new HostInstaller(AddHostLogic.Bootstrap()), Now.AddMinutes(15), Now, leftOut);
        Assert.Contains(leftOut, text);
        Assert.Equal(1, text.Split("Signer:            SHA256:").Length - 1);
    }

    [Fact]
    public void ASiteListOfOnlyPlainKeysCannotAddAHost()
    {
        var form = Form() with { Signers = $"old {Namespaces} ssh-rsa {Key} key-old" };

        Assert.Contains("needs a hardware key registered", AddHostLogic.Problem(form, Bus, hasGrant: true, Now));
    }

    public static TheoryData<string, AddHostForm, bool> Refused() => new()
    {
        { "Enter the PC's name.", Form("  "), true },
        { "lowercase letters, digits and hyphens", Form("office.1"), true },
        { "too long", Form(new string('a', 30)), true },
        { "Choose GitHub Copilot, Claude Code or both.", Form() with { Claude = false, Copilot = false }, true },
        { "needs a hardware key registered", Form() with { Signers = "" }, true },
        { "signer line", Form() with { Signers = "not a signer\nalso not" }, true },
        { "repository location", Form() with { Remotes = "" }, true },
        { "repository location", Form() with { Remotes = "https://github.com/acme" }, true },
        { "fleet source", Form() with { FleetSource = "ftp" }, true },
        { "Enter an audit reason.", Form() with { Reason = " " }, true },
        { "Save operator access", Form(), false }
    };

    [Theory]
    [MemberData(nameof(Refused))]
    public void WhatIsWrongIsSaidBeforeACodeIsAskedFor(string mentions, AddHostForm form, bool hasGrant) =>
        Assert.Contains(mentions, AddHostLogic.Problem(form, Bus, hasGrant, Now));

    [Fact]
    public void TheInstallerInTheAppIsTheWorkerHostsOwnFileByteForByte()
    {
        var source = File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "WorkerHost", "bootstrap.ps1"));

        var shipped = AddHostLogic.Bootstrap();

        Assert.Equal(source, shipped);
        Assert.NotEmpty(shipped);
        // It is stored with line feeds only; a checkout that changed that would change its hash.
        Assert.DoesNotContain((byte)'\r', shipped);
        Assert.Contains("-DataFile", System.Text.Encoding.ASCII.GetString(shipped));
    }

    [Fact]
    public void TheResultSaysWhatToCompareAndWhatToDoNext()
    {
        var data = AddHostLogic.Data(Form(), Bus, AddHostLogic.PlaceholderCode, Now);
        var file = HostEnrolFile.Render(data);

        var bootstrap = AddHostLogic.Bootstrap();
        var text = AddHostLogic.ResultText("sbhost-enrol.json", data, file, new HostInstaller(bootstrap), Now.AddMinutes(15), Now);

        Assert.StartsWith("Saved sbhost-enrol.json and bootstrap.ps1 for host-office1. Move both to the new PC.", text);
        Assert.Contains(@"Get-FileHash -Algorithm SHA256 .\bootstrap.ps1", text);
        Assert.Contains($"It must print:   {HostEnrolFile.Sha256(bootstrap)}", text);
        Assert.True(text.IndexOf("Get-FileHash", StringComparison.Ordinal) < text.IndexOf("powershell -ExecutionPolicy", StringComparison.Ordinal));
        Assert.Contains($"Data file digest:  {HostEnrolFile.Digest(file)}", text);
        Assert.Equal(2, text.Split("Signer:            SHA256:").Length - 1);
        Assert.Contains(@"powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1 -DataFile .\sbhost-enrol.json", text);
        Assert.Contains("works once", text);
        Assert.DoesNotContain(AddHostLogic.PlaceholderCode, text);
        Assert.Equal("Create a one-time code for worker host host-office1", AddHostLogic.HelloPrompt("host-office1"));
    }

    [Fact]
    public void AFailedInstallerCheckIsTheFirstThingTheResultSays()
    {
        var data = AddHostLogic.Data(Form(), Bus, AddHostLogic.PlaceholderCode, Now);
        var file = HostEnrolFile.Render(data);
        var installer = new HostInstaller(AddHostLogic.Bootstrap(), Warning: HostInstallerLogic.FailedCheck);

        var text = AddHostLogic.ResultText("sbhost-enrol.json", data, file, installer, Now.AddMinutes(15), Now);

        Assert.StartsWith(HostInstallerLogic.FailedCheck, text);
        Assert.Contains("Saved sbhost-enrol.json and bootstrap.ps1", text);
        // The unsigned installer was saved, so its hash is what to check.
        Assert.Contains(HostEnrolFile.Sha256(installer.Bytes), text);
    }

    [Fact]
    public void ASignedInstallerIsCheckedByItsSignatureNotItsHash()
    {
        var data = AddHostLogic.Data(Form(), Bus, AddHostLogic.PlaceholderCode, Now);
        var installer = new HostInstaller(AddHostLogic.Bootstrap(), "3FF059FA28ED74ACB229CBA2E670CEA565015238");

        var text = AddHostLogic.ResultText("sbhost-enrol.json", data, HostEnrolFile.Render(data), installer, Now.AddMinutes(15), Now);

        Assert.StartsWith("Saved sbhost-enrol.json and bootstrap.ps1", text);
        Assert.Contains("Get-AuthenticodeSignature", text);
        Assert.Contains("3FF059FA28ED74ACB229CBA2E670CEA565015238", text);
        Assert.DoesNotContain("Get-FileHash", text);
    }
}
