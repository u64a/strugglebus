using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace StruggleBusMonitor.Tests;

/// <summary>Setting up a new key on a security key: what the tool is asked, and what is refused before it is asked anything.</summary>
public sealed class NewKeyTests
{
    [Theory]
    [InlineData("A")]
    [InlineData("spare")]
    [InlineData("desk-2")]
    [InlineData("abcdefghijklmnopqrstuvwx")]
    public void AShortPlainNameIsAccepted(string name) => Assert.Null(NewKeyLogic.NameProblem(name));

    [Theory]
    [InlineData("")]
    [InlineData("-a")]
    [InlineData("two words")]
    [InlineData("a/b")]
    [InlineData(@"..\x")]
    [InlineData("a.pub")]
    [InlineData("abcdefghijklmnopqrstuvwxy")]
    [InlineData("a\n")]
    public void ANameThatCouldBeAPathOrAnOptionIsRefused(string name) => Assert.Equal(NewKeyLogic.NameNeeded, NewKeyLogic.NameProblem(name));

    /// <summary>The exact command agreed with security: on the key, resident, PIN every time, the project's application, no passphrase.</summary>
    [Fact]
    public void TheToolIsAskedForAResidentKeyThatNeedsItsPinEveryTime()
    {
        Assert.Equal(
            ["-t", "ed25519-sk", "-O", "resident", "-O", "verify-required", "-O", "application=ssh:strugglebus-signing", "-O", "user=spare-3f9a1c", "-N", "", "-C", "strugglebus-spare-3f9a1c", "-f", @"C:\u\.ssh\id_ed25519_sk_strugglebus_spare-3f9a1c"],
            NewKeyLogic.Arguments("spare-3f9a1c", @"C:\u\.ssh\id_ed25519_sk_strugglebus_spare-3f9a1c"));
    }

    /// <summary>
    /// Never overwrite, by construction: a resident key is found by its application and user id,
    /// so every new key gets an id no earlier key has. The application is the one every key has
    /// had, so Restore finds old and new keys alike.
    /// </summary>
    [Theory]
    [InlineData("A")]
    [InlineData("spare")]
    [InlineData("abcdefghijklmnopqrstuvwx")]
    public void EveryNewKeyGetsAUserIdOfItsOwn(string name)
    {
        var ids = Enumerable.Range(0, 200).Select(_ => NewKeyLogic.UserId(name)).ToList();

        Assert.Equal(ids.Count, ids.Distinct().Count());
        Assert.All(ids, id =>
        {
            Assert.Matches("^" + name + "-[0-9a-f]{6}$", id);
            Assert.True(NewKeyLogic.IsUserId(id));
            Assert.InRange(id.Length, 1, 31);
            Assert.Equal(new ToolName(id, OwnName: true), RestoreKeyLogic.NameFrom(id));
        });
        Assert.Equal("ssh:strugglebus-signing", NewKeyLogic.Application);
        Assert.Contains("application=ssh:strugglebus-signing", NewKeyLogic.Arguments(ids[0], "k"));
    }

    [Fact]
    public void AUserIdIsNeverMadeFromABadName() =>
        Assert.Equal(NewKeyLogic.NameNeeded, Assert.Throws<InvalidOperationException>(() => NewKeyLogic.UserId(@"..\x")).Message);

    [Fact]
    public async Task TwoKeysMadeWithTheSameNameAreAskedForUnderDifferentUserIds()
    {
        var asked = new List<string[]>();
        var folder = Directory.CreateTempSubdirectory("new-key-test-").FullName;
        try
        {
            await SshKeygen.CreateKeyAsync(folder, "spare", Writes(255, null, null, asked));
            await SshKeygen.CreateKeyAsync(folder, "spare", Writes(255, null, null, asked));

            var users = asked.Select(arguments => arguments.Single(argument => argument.StartsWith("user=", StringComparison.Ordinal))).ToList();
            Assert.All(users, user => Assert.Matches("^user=spare-[0-9a-f]{6}$", user));
            Assert.NotEqual(users[0], users[1]);
            Assert.All(users.Zip(asked), pair => Assert.EndsWith(NewKeyLogic.FileName(pair.First["user=".Length..]), pair.Second[^1]));
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    private static byte[] Field(byte[] value)
    {
        var field = new byte[4 + value.Length];
        System.Buffers.Binary.BinaryPrimitives.WriteUInt32BigEndian(field, (uint)value.Length);
        value.CopyTo(field, 4);
        return field;
    }

    /// <summary>A hardware key's public file as ssh-keygen writes it, with made-up key bytes.</summary>
    private static string HardwarePublic(string application = NewKeyLogic.Application) =>
        "sk-ssh-ed25519@openssh.com " + Convert.ToBase64String(
            [.. Field("sk-ssh-ed25519@openssh.com"u8.ToArray()), .. Field(Enumerable.Repeat((byte)7, 32).ToArray()), .. Field(Encoding.ASCII.GetBytes(application))]) + " strugglebus-spare\n";

    /// <summary>A tool that writes these of the two files and exits with this code.</summary>
    private static Func<string[], Task<int?>> Writes(int? exit, string? keyText, string? publicText, List<string[]>? asked = null) => arguments =>
    {
        asked?.Add(arguments);
        if (keyText is not null) File.WriteAllText(arguments[^1], keyText);
        if (publicText is not null) File.WriteAllText(arguments[^1] + ".pub", publicText);
        return Task.FromResult(exit);
    };

    private static async Task<NewKeyResult> Run(Func<string[], Task<int?>> tool)
    {
        var folder = Directory.CreateTempSubdirectory("new-key-test-").FullName;
        try
        {
            return await SshKeygen.CreateKeyAsync(Path.Combine(folder, ".ssh"), "spare", tool, _ => "spare-3f9a1c");
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    [Fact]
    public async Task AKeyIsMadeInTheFolderUnderTheAppsOwnNameWithTheSameArguments()
    {
        var asked = new List<string[]>();
        var folder = Directory.CreateTempSubdirectory("new-key-test-").FullName;
        try
        {
            var ssh = Path.Combine(folder, ".ssh");
            var made = await SshKeygen.CreateKeyAsync(ssh, "spare", Writes(0, "a key handle", HardwarePublic(), asked), _ => "spare-3f9a1c");

            var keyFile = Path.Combine(ssh, "id_ed25519_sk_strugglebus_spare-3f9a1c");
            Assert.Equal(new NewKeyResult(NewKeyOutcome.Made, 0, keyFile), made);
            Assert.Equal(keyFile + ".pub", made.PublicFile);
            Assert.Equal("spare-3f9a1c", NewKeyLogic.NameOf(made.KeyFile));
            Assert.Equal(NewKeyLogic.Arguments("spare-3f9a1c", keyFile), Assert.Single(asked));
            Assert.Equal(FleetPublishLogic.Signers(SiteSignersLogic.LineFor(HardwarePublic()))[0].Fingerprint, NewKeyLogic.FingerprintOf(File.ReadAllText(made.PublicFile)));
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    [Theory]
    [InlineData("id_ed25519_sk_strugglebus_spare-3f9a1c")]
    [InlineData("id_ed25519_sk_strugglebus_spare-3f9a1c.pub")]
    public async Task AnExistingKeyFileIsNeverOverwrittenAndTheToolIsNotStarted(string existing)
    {
        var folder = Directory.CreateTempSubdirectory("new-key-test-").FullName;
        try
        {
            File.WriteAllText(Path.Combine(folder, existing), "mine");
            var asked = new List<string[]>();

            var result = await SshKeygen.CreateKeyAsync(folder, "spare", Writes(0, "x", "y", asked), _ => "spare-3f9a1c");

            Assert.Equal(NewKeyOutcome.NameTaken, result.Outcome);
            Assert.Null(result.ExitCode);
            Assert.Equal(NewKeyLogic.Exists("id_ed25519_sk_strugglebus_spare-3f9a1c"), NewKeyLogic.Sentence(result));
            Assert.Empty(asked);
            Assert.Equal("mine", File.ReadAllText(Path.Combine(folder, existing)));
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    [Fact]
    public async Task ABadNameNeverReachesTheTool()
    {
        var error = await Assert.ThrowsAsync<InvalidOperationException>(
            () => SshKeygen.CreateKeyAsync(Path.GetTempPath(), @"..\x", _ => throw new InvalidOperationException("started")));

        Assert.Equal(NewKeyLogic.NameNeeded, error.Message);
    }

    /// <summary>Each outcome, decided from the exit code and what is on disk; the console's text is never read.</summary>
    [Fact]
    public async Task WhatTheToolLeftDecidesTheOutcome()
    {
        Assert.Equal(NewKeyOutcome.Failed, (await Run(Writes(255, null, null))).Outcome);
        Assert.Equal(NewKeyOutcome.Failed, (await Run(Writes(0, null, HardwarePublic()))).Outcome);
        Assert.Equal(NewKeyOutcome.Failed, (await Run(Writes(0, "a key handle", null))).Outcome);
        Assert.Equal(NewKeyOutcome.Failed, (await Run(Writes(1, "a key handle", HardwarePublic()))).Outcome);
        Assert.Equal(NewKeyOutcome.Closed, (await Run(Writes(NewKeyLogic.ConsoleClosed, null, null))).Outcome);
        Assert.Equal(NewKeyOutcome.NotStarted, (await Run(Writes(null, null, null))).Outcome);
        Assert.Equal(NewKeyOutcome.WrongKind, (await Run(Writes(0, "a key handle", "ssh-ed25519 AAAA spare\n"))).Outcome);
        Assert.Equal(NewKeyOutcome.WrongKind, (await Run(Writes(0, "a key handle", HardwarePublic("ssh:")))).Outcome);
    }

    [Theory]
    [InlineData(0, true, true, nameof(NewKeyOutcome.Made))]
    [InlineData(0, true, false, nameof(NewKeyOutcome.WrongKind))]
    [InlineData(0, false, false, nameof(NewKeyOutcome.Failed))]
    [InlineData(255, true, true, nameof(NewKeyOutcome.Failed))]
    [InlineData(1, false, false, nameof(NewKeyOutcome.Failed))]
    [InlineData(unchecked((int)0xC000013A), false, false, nameof(NewKeyOutcome.Closed))]
    [InlineData(null, false, false, nameof(NewKeyOutcome.NotStarted))]
    public void TheOutcomeComesFromTheExitCodeAndTheFiles(int? exit, bool bothFiles, bool expectedKind, string outcome) =>
        Assert.Equal(Enum.Parse<NewKeyOutcome>(outcome), NewKeyLogic.OutcomeOf(exit, bothFiles, expectedKind));

    [Fact]
    public void EachOutcomeIsOneSentence()
    {
        static NewKeyResult Result(NewKeyOutcome outcome, int? exit) => new(outcome, exit, @"C:\u\.ssh\id_ed25519_sk_strugglebus_spare");

        Assert.Equal("The key spare was made. Fingerprint: SHA256:abc", NewKeyLogic.Made("spare", "SHA256:abc"));
        Assert.Equal("No key was made: the console was closed or the answer was no.", NewKeyLogic.Sentence(Result(NewKeyOutcome.Closed, NewKeyLogic.ConsoleClosed)));
        Assert.Equal(NewKeyLogic.NotStarted, NewKeyLogic.Sentence(Result(NewKeyOutcome.NotStarted, null)));
        Assert.Equal(NewKeyLogic.Exists("id_ed25519_sk_strugglebus_spare"), NewKeyLogic.Sentence(Result(NewKeyOutcome.NameTaken, null)));
        Assert.Contains("id_ed25519_sk_strugglebus_spare.pub", NewKeyLogic.Sentence(Result(NewKeyOutcome.WrongKind, 0)));

        var failed = NewKeyLogic.Sentence(Result(NewKeyOutcome.Failed, 255));
        Assert.StartsWith("No key was made. The console showed why (ssh-keygen stopped with code 255); the usual causes are:", failed);
        Assert.Contains("cancelled or timed out", failed);
        Assert.Contains("has no PIN yet", failed);
        Assert.Contains("\"Overwrite key in token (y/n)?\" and the answer was n", failed);
    }

    /// <summary>The Logs say what was tried and how it ended: the name, the tool, its version and exit code, never the console's text.</summary>
    [Fact]
    public void EachOutcomeHasItsLogLine()
    {
        var at = new DateTimeOffset(2030, 1, 2, 3, 4, 5, TimeSpan.Zero);
        static string Line(NewKeyOutcome outcome, int? exit) =>
            NewKeyLogic.Ended(DateTimeOffset.UnixEpoch, "spare", new(outcome, exit, @"C:\u\.ssh\id_ed25519_sk_strugglebus_spare")).Text;

        Assert.Equal(new ConnectionEvent(at, "Ok", "Key setup started for \"spare\": C:\\Windows\\System32\\OpenSSH\\ssh-keygen.exe, version OpenSSH_9.5p2 for Windows (9.5.6.4)."),
            NewKeyLogic.Started(at, "spare", @"C:\Windows\System32\OpenSSH\ssh-keygen.exe", "OpenSSH_9.5p2 for Windows (9.5.6.4)"));
        Assert.Equal("Key setup for \"spare\" ended, exit code 0: the key was made.", Line(NewKeyOutcome.Made, 0));
        Assert.Equal("Key setup for \"spare\" ended, exit code none: refused before ssh-keygen was started, a key file of that name is already in .ssh.", Line(NewKeyOutcome.NameTaken, null));
        Assert.Equal("Key setup for \"spare\" ended, exit code none: ssh-keygen could not be started.", Line(NewKeyOutcome.NotStarted, null));
        Assert.Equal("Key setup for \"spare\" ended, exit code 0xC000013A: the console was closed or the answer was no.", Line(NewKeyOutcome.Closed, NewKeyLogic.ConsoleClosed));
        Assert.Equal("Key setup for \"spare\" ended, exit code 255: ssh-keygen ended with an error.", Line(NewKeyOutcome.Failed, 255));
        Assert.Equal("Key setup for \"spare\" ended, exit code 0: ssh-keygen finished, but its file is not a hardware key made for this app.", Line(NewKeyOutcome.WrongKind, 0));

        Assert.Equal(["Ok", "Warn", "Bad", "Warn", "Bad", "Bad"],
            Enum.GetValues<NewKeyOutcome>().Select(outcome => NewKeyLogic.Ended(at, "A", new(outcome, 0, "k")).Tone));
        Assert.Equal(new ConnectionEvent(at, "Bad", "Key setup for \"A\" stopped with an error in the app; the notice said why."), NewKeyLogic.Broke(at, "A"));
    }

    [Theory]
    [InlineData("OpenSSH_9.5p2 for Windows", "9.5.6.4", "OpenSSH_9.5p2 for Windows (9.5.6.4)")]
    [InlineData("OpenSSH_9.5p2 for Windows", null, "OpenSSH_9.5p2 for Windows")]
    [InlineData(" ", "9.5.6.4", "9.5.6.4")]
    [InlineData(null, "", "unknown")]
    public void TheVersionIsWhatTheFileSays(string? product, string? file, string expected) => Assert.Equal(expected, NewKeyLogic.VersionText(product, file));

    [Fact]
    public void TheVersionIsReadFromTheFileWithoutRunningIt()
    {
        Assert.Equal("unknown", SshKeygen.VersionOf(@"C:\no\such\ssh-keygen.exe"));
        var where = Path.Combine(Environment.SystemDirectory, "where.exe");
        var info = FileVersionInfo.GetVersionInfo(where);
        Assert.Equal(NewKeyLogic.VersionText(info.ProductVersion, info.FileVersion), SshKeygen.VersionOf(where));
    }

    [Theory]
    [InlineData(0, "0")]
    [InlineData(255, "255")]
    [InlineData(null, "none")]
    [InlineData(unchecked((int)0xC000013A), "0xC000013A")]
    public void AnExitCodeIsShownAsWindowsShowsIt(int? exit, string shown) => Assert.Equal(shown, NewKeyLogic.Code(exit));

    /// <summary>
    /// The owner answers the tool, never the app: it is started through the shell, in a console of
    /// its own, not elevated, with its input, output and errors left to that console.
    /// </summary>
    [Fact]
    public void TheToolIsStartedInAVisibleConsoleThatOnlyTheOwnerCanAnswer()
    {
        var arguments = NewKeyLogic.Arguments("spare", @"C:\Users\Alex Smith\.ssh\id_ed25519_sk_strugglebus_spare");
        var start = SshKeygen.ConsoleStart(@"C:\Windows\System32\OpenSSH\ssh-keygen.exe", arguments);

        Assert.Equal(@"C:\Windows\System32\OpenSSH\ssh-keygen.exe", start.FileName);
        Assert.Equal(arguments, start.ArgumentList);
        Assert.Empty(start.Arguments);
        Assert.True(start.UseShellExecute);
        Assert.Equal(string.Empty, start.Verb);
        Assert.Equal(ProcessWindowStyle.Normal, start.WindowStyle);
        Assert.False(start.CreateNoWindow);
        Assert.False(start.RedirectStandardInput);
        Assert.False(start.RedirectStandardOutput);
        Assert.False(start.RedirectStandardError);
    }

    [Fact]
    public async Task AProcessStartedThatWayHasNoInputTheAppCouldWriteTo()
    {
        var start = SshKeygen.ConsoleStart(Path.Combine(Environment.SystemDirectory, "where.exe"), ["/q", "no-such-program-strugglebus"]);
        start.WindowStyle = ProcessWindowStyle.Hidden;
        using var process = Process.Start(start)!;

        Assert.Throws<InvalidOperationException>(() => process.StandardInput);
        await process.WaitForExitAsync();
    }

    [Fact]
    public async Task WaitingForTheConsoleGivesItsExitCodeOrNullWhenItCannotStart()
    {
        // where.exe, asked quietly for a program no PC has, says no with exit code 1.
        var start = SshKeygen.ConsoleStart(Path.Combine(Environment.SystemDirectory, "where.exe"), ["/q", "no-such-program-strugglebus"]);
        start.WindowStyle = ProcessWindowStyle.Hidden;

        Assert.Equal(1, await SshKeygen.RunInConsoleAsync(start));
        Assert.Null(await SshKeygen.RunInConsoleAsync(SshKeygen.ConsoleStart(@"C:\no\such\ssh-keygen.exe", [])));
    }

    /// <summary>
    /// Keys are made only by Windows' own ssh-keygen, which pads the user id with random bytes;
    /// Git for Windows' does not, so there y could really overwrite. The tool the app starts is the
    /// one it was given, in a console of its own, and the app never writes to its input.
    /// </summary>
    [Fact]
    public async Task OnlyWindowsOwnToolMakesAKeyAndNothingIsEverTypedIntoIt()
    {
        Assert.Equal(
            [Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "OpenSSH", "ssh-keygen.exe"), Path.Combine(Environment.SystemDirectory, "OpenSSH", "ssh-keygen.exe")],
            SshKeygen.WindowsOwnTools);
        var folder = Directory.CreateTempSubdirectory("new-key-test-").FullName;
        try
        {
            var started = new List<ProcessStartInfo>();
            Task<int?> Start(ProcessStartInfo start)
            {
                started.Add(start);
                return Task.FromResult<int?>(1);
            }

            foreach (var tool in SshKeygen.WindowsOwnTools)
            {
                await SshKeygen.CreateKeyAsync(tool.ToUpperInvariant(), folder, "spare", SshKeygen.WindowsOwnTools, Start);
            }

            Assert.Equal(SshKeygen.WindowsOwnTools.Select(tool => tool.ToUpperInvariant()), started.Select(start => start.FileName));
            Assert.All(started, start =>
            {
                Assert.True(start.UseShellExecute);
                Assert.False(start.RedirectStandardInput);
                Assert.Equal(string.Empty, start.Verb);
            });

            foreach (var other in new[] { @"C:\Program Files\Git\usr\bin\ssh-keygen.exe", "ssh-keygen.exe", "ssh-keygen", @"C:\Windows\System32\OpenSSH\ssh-keygen.exe.bak" })
            {
                var refused = await Assert.ThrowsAsync<InvalidOperationException>(() => SshKeygen.CreateKeyAsync(other, folder, "spare", SshKeygen.WindowsOwnTools, Start));
                Assert.Equal(NewKeyLogic.NotWindowsOwn, refused.Message);
            }

            Assert.Equal(2, started.Count);
            await Assert.ThrowsAsync<InvalidOperationException>(() => SshKeygen.CreateKeyAsync(@"C:\Program Files\Git\usr\bin\ssh-keygen.exe", folder, "spare"));
            Assert.Empty(Directory.EnumerateFileSystemEntries(folder));
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    [Fact]
    public async Task TheRealToolIsNeverStartedForANameAlreadyTaken()
    {
        var folder = Directory.CreateTempSubdirectory("new-key-test-").FullName;
        try
        {
            File.WriteAllText(Path.Combine(folder, "id_ed25519_sk_strugglebus_A-000000"), "mine");

            var result = await SshKeygen.CreateKeyAsync(folder, "A", _ => throw new InvalidOperationException("started"), _ => "A-000000");

            Assert.Equal(NewKeyOutcome.NameTaken, result.Outcome);
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    [Fact]
    public async Task AToolThatCannotBeStartedMakesNoKey()
    {
        var folder = Directory.CreateTempSubdirectory("new-key-test-").FullName;
        try
        {
            var result = await SshKeygen.CreateKeyAsync(@"C:\no\such\ssh-keygen.exe", folder, "A", [@"C:\no\such\ssh-keygen.exe"], SshKeygen.RunInConsoleAsync);

            Assert.Equal(NewKeyOutcome.NotStarted, result.Outcome);
            Assert.Null(result.ExitCode);
            Assert.Equal(folder, Path.GetDirectoryName(result.KeyFile));
            Assert.Matches("^id_ed25519_sk_strugglebus_A-[0-9a-f]{6}$", result.FileName);
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    [Fact]
    public async Task APluggedInKeyIsLookedForAmongWindowsOwnDevicesOnly()
    {
        string? asked = null;
        Assert.True(await SecurityKeyPresence.PluggedInAsync(selector =>
        {
            asked = selector;
            return Task.FromResult(1);
        }));
        Assert.Equal(Windows.Devices.HumanInterfaceDevice.HidDevice.GetDeviceSelector(0xF1D0, 0x0001), asked);
        Assert.False(await SecurityKeyPresence.PluggedInAsync(_ => Task.FromResult(0)));
        Assert.Null(await SecurityKeyPresence.PluggedInAsync(_ => throw new System.Runtime.InteropServices.COMException("no")));

        // On this PC, whatever is plugged in, asking Windows never fails the setup.
        _ = await SecurityKeyPresence.PluggedInAsync();
    }

    [Fact]
    public void ThePageSaysWhatHappensAndWhatTheOverwriteQuestionMeans()
    {
        Assert.Contains("console window", NewKeyLogic.Steps);
        Assert.Contains("PIN", NewKeyLogic.Steps);
        Assert.Contains("Touch the key when it flashes", NewKeyLogic.Steps);
        Assert.Contains(
            "5. Windows' own OpenSSH asks 'Overwrite key in token?' every time, even when there's nothing to overwrite. " +
            "This app gives every key its own id, so answering y here makes a new key and cannot replace one. " +
            "But if this security key already holds your StruggleBus key, don't make a new one: use Restore.\n", NewKeyLogic.Steps);
        Assert.Contains("1. First the app asks the security key whether it already holds a StruggleBus key.", NewKeyLogic.Steps);
        Assert.DoesNotContain("answer y only", NewKeyLogic.Steps, StringComparison.OrdinalIgnoreCase);
        Assert.StartsWith("Waiting for the console window: enter the PIN there and touch the key. If you cannot see it, look behind this window.", NewKeyLogic.WaitText);
        Assert.Contains("Windows gives up after a short while", NewKeyLogic.WaitText);
    }
}

/// <summary>The checklist: each step done or not from what the app already knows.</summary>
public sealed class SetupChecklistTests
{
    private static IReadOnlyList<SetupItem> Items(int signers = 0, bool remotes = false, bool fleet = false, int hosts = 0, int agents = 0) =>
        SetupChecklistLogic.Items(new SetupFacts(signers, remotes, fleet, hosts, agents));

    [Fact]
    public void ANewlyEnrolledPcHasOneStepDoneAndIsPointedAtItsKeys()
    {
        var items = Items();

        Assert.Equal([true, false, false, false, false, false], items.Select(item => item.Done));
        Assert.Equal(["", "security", "addhost", "fleet", "addhost", "fleet"], items.Select(item => item.Tab));
        Assert.Equal("1 of 6 done. Next: register a hardware key. This card goes away when every step is done.", SetupChecklistLogic.Summary(items));
        Assert.False(SetupChecklistLogic.AllDone(items));
        Assert.Equal(Visibility.Collapsed, items[0].ActionVisibility);
        Assert.Equal(Visibility.Visible, items[1].ActionVisibility);
        Assert.Equal("✓", items[0].Mark);
        Assert.Equal("○", items[1].Mark);
        Assert.Equal("Go there", items[1].Action);
    }

    [Fact]
    public void OneKeyIsEnoughAndASecondIsSuggested()
    {
        Assert.False(Items(signers: 0)[1].Done);
        Assert.Contains("One is enough", Items(signers: 0)[1].Detail);
        Assert.True(Items(signers: 1)[1].Done);
        Assert.StartsWith("One is registered, which is enough. A second", Items(signers: 1)[1].Detail);
        Assert.True(Items(signers: 2)[1].Done);
        Assert.Equal("3 are registered.", Items(signers: 3)[1].Detail);
    }

    [Fact]
    public void EachStepIsDoneFromItsOwnFact()
    {
        var items = Items(signers: 2, remotes: true, fleet: true, hosts: 1, agents: 2);

        Assert.True(SetupChecklistLogic.AllDone(items));
        Assert.All(items, item => Assert.Equal(Visibility.Collapsed, item.ActionVisibility));
        Assert.Equal("The fleet lists 1 worker host.", items[4].Detail);
        Assert.Equal("2 agents may task the hosts.", items[5].Detail);
        Assert.Equal("The fleet lists 2 worker hosts.", Items(hosts: 2)[4].Detail);
        Assert.Equal("1 agent may task the hosts.", Items(agents: 1)[5].Detail);
        Assert.Equal("2 of 6 done. Next: say where the site's repositories are. This card goes away when every step is done.", SetupChecklistLogic.Summary(Items(signers: 2)));
    }
}

[Collection(StaWindowAdminCollection.Name)]
public sealed class NewKeyAndSetupWindowTests(StaWindowAdminFixture sta)
{
    private const string FleetRoute = "GET /api/mobile/site-documents/fleet";
    private static readonly byte[] Key = SshSignatureMaker.Key();
    private static readonly string KeyA = Convert.ToBase64String(Key);
    private static readonly string LineA = SiteSignersLogic.LineFor("sk-ssh-ed25519@openssh.com " + Convert.ToBase64String(Key));
    private static readonly string Vectors = Path.Combine(AppContext.BaseDirectory, "Contracts", "fleet", "compose");

    private static List<SetupItem> Checklist(MainWindow window) => ((IEnumerable<SetupItem>)window.SetupList.ItemsSource).ToList();

    private static StaWindowAdminScene Open(byte[]? fleet, Action<StaWindowAdminScene>? before = null)
    {
        var scene = new StaWindowAdminScene().Enroll();
        try
        {
            scene.Bus.On(FleetRoute, _ => fleet is null
                ? StaWindowAdminBus.Fail(404, "Not found.")
                : StaWindowAdminBus.Ok(JsonSerializer.Serialize(new
                {
                    name = "fleet", serial = 7, body = Convert.ToBase64String(fleet), signature = SshSignatureMaker.File(Key), signer_fingerprint = "SHA256:x", stored_at = "2030-01-02T03:04:05Z"
                })));
            before?.Invoke(scene);
            scene.Open();
            scene.Window.AdminNav.IsChecked = true;
            return scene;
        }
        catch
        {
            scene.Dispose();
            throw;
        }
    }

    [Fact]
    public void ANewSiteSeesTheChecklistAndEachButtonOpensItsTab() => sta.Run(() =>
    {
        using var scene = Open(fleet: null);
        var window = scene.Window;
        StaWindowAdminScene.Until(() => window.SetupPanel.Visibility == Visibility.Visible, "the checklist");

        var items = Checklist(window);
        Assert.Equal([true, false, false, false, false, false], items.Select(item => item.Done));
        Assert.StartsWith("1 of 6 done. Next: register a hardware key.", window.SetupText.Text);

        window.SetupGo_Click(new Button { Tag = "not a step" }, new RoutedEventArgs());
        Assert.Equal(AdminPlace.Agents, window.ChosenAdminPlace);
        window.SetupGo_Click(new Button { Tag = items[1] }, new RoutedEventArgs());
        Assert.Equal(AdminPlace.SigningKeys, window.ChosenAdminPlace);
        window.SetupGo_Click(new Button { Tag = items[2] }, new RoutedEventArgs());
        Assert.Equal(AdminPlace.AddHost, window.ChosenAdminPlace);
        window.SetupGo_Click(new Button { Tag = items[3] }, new RoutedEventArgs());
        Assert.Equal(AdminPlace.WhoMayTask, window.ChosenAdminPlace);

        // Entering the repository locations ticks that step at once, with nothing fetched.
        window.HostRemotes.Text = "https://github.com/acme/";
        window.HostRemotes_LostFocus(window.HostRemotes, new RoutedEventArgs());
        Assert.True(Checklist(window)[2].Done);
    });

    [Fact]
    public void ASiteThatIsSetUpNeverSeesTheChecklist() => sta.Run(() =>
    {
        var fleet = File.ReadAllBytes(Path.Combine(Vectors, "before.toml"));
        var rows = FleetAccessLogic.Rows(FleetCompose.Agents(Encoding.UTF8.GetString(fleet)));
        Assert.Contains(rows, row => row.Kind == "host");
        Assert.Contains(rows, row => row.Kind == "coordinator");

        using var scene = Open(fleet, scene => scene.WithSettings(settings => settings.HostRemotes = "https://github.com/acme/"));
        var window = scene.Window;
        StaWindowAdminScene.Until(() => scene.Bus.RequestsTo(FleetRoute).Count > 0 && window.SetupList.ItemsSource is not null, "the fleet to be read");

        // With no key registered, that one step is all that is left.
        window.HostSigners.Text = string.Empty;
        Assert.Equal(Visibility.Visible, window.SetupPanel.Visibility);
        Assert.StartsWith("5 of 6 done. Next: register a hardware key.", window.SetupText.Text);

        // One key is enough.
        window.HostSigners.Text = LineA;

        Assert.Equal(Visibility.Collapsed, window.SetupPanel.Visibility);
        Assert.Equal(string.Empty, window.SetupText.Text);
    });

    [Fact]
    public void AFleetTheAppCannotReadShowsNoChecklist() => sta.Run(() =>
    {
        using var scene = Open("not a fleet\n"u8.ToArray());
        var window = scene.Window;
        StaWindowAdminScene.Until(() => scene.Bus.RequestsTo(FleetRoute).Count > 0, "the fleet to be asked for");
        window.ShowAdminPlace(AdminPlace.WhoMayTask);
        StaWindowAdminScene.Until(() => window.FleetAccessSummary.Text.Length > 0, "the fleet card");

        Assert.Equal(Visibility.Collapsed, window.SetupPanel.Visibility);
    });

    [Fact]
    public void ANewKeyIsMadeThenAddedWithItsFingerprintAndWindowsHello() => sta.Run(() =>
    {
        var folder = Directory.CreateTempSubdirectory("new-key-window-").FullName;
        try
        {
            using var scene = Open(fleet: null);
            var window = scene.Window;
            window.ShowAdminPlace(AdminPlace.SigningKeys);
            scene.Platform.NewKey = name =>
            {
                Assert.Equal(NewKeyLogic.WaitText, window.NewKeyText.Text);
                Assert.StartsWith("Key setup started for \"spare\": " + scene.Platform.HardwareSigningTool + ", version OpenSSH_9.5p2", LogLines(window)[0]);
                File.WriteAllText(Path.Combine(folder, NewKeyLogic.FileName(name)), "a key handle");
                var publicFile = Path.Combine(folder, NewKeyLogic.FileName(name) + ".pub");
                File.WriteAllText(publicFile, $"sk-ssh-ed25519@openssh.com {KeyA} strugglebus-{name}\n");
                return publicFile;
            };

            window.NewKeyName.Text = " spare ";
            StaWindowAdminScene.ClickAndWait(window.NewKeyButton);

            Assert.Equal(LineA, window.HostSigners.Text);
            Assert.Equal((scene.Platform.HardwareSigningTool!, "spare"), Assert.Single(scene.Platform.KeysAsked));
            Assert.Equal(scene.Platform.HardwareSigningTool, Assert.Single(scene.Platform.ChecksAsked));
            var asked = Assert.Single(scene.Platform.Confirmations).Item1;
            Assert.StartsWith("A new key was made on your security key.", asked);
            Assert.Contains($"Fingerprint:  {FleetPublishLogic.Signers(LineA)[0].Fingerprint}", asked);
            Assert.Contains("File:         id_ed25519_sk_strugglebus_spare.pub", asked);
            Assert.Contains("Write the fingerprint down or photograph it now.", asked);
            Assert.Contains(SiteSignersLogic.AddHelloPrompt(FleetPublishLogic.Signers(LineA)[0]), scene.Platform.HelloPrompts);
            Assert.Equal(Path.Combine(folder, "id_ed25519_sk_strugglebus_spare"), AppSettings.Load().SignerKeyFiles[KeyA]);
            Assert.Equal(string.Empty, window.NewKeyName.Text);
            Assert.Equal(NewKeyLogic.Made("spare", FleetPublishLogic.Signers(LineA)[0].Fingerprint), window.NewKeyText.Text);
            Assert.Equal("Key setup for \"spare\" ended, exit code 0: the key was made.", LogLines(window)[0]);
            Assert.Equal(NewKeyLogic.Steps, window.NewKeySteps.Text);
            Assert.Equal(string.Empty, scene.Notice);
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    });

    /// <summary>
    /// A security key that already holds a StruggleBus key: the page leads with restoring it, and
    /// a new key needs a second yes. No, the safe answer, starts nothing.
    /// </summary>
    [Fact]
    public void ASecurityKeyThatAlreadyHoldsOneOfTheAppsKeysLeadsWithRestoreAndNeedsASecondYes() => sta.Run(() =>
    {
        using var scene = Open(fleet: null);
        var window = scene.Window;
        scene.Platform.Holds = () =>
        {
            Assert.Equal(NewKeyLogic.CheckWaitText, window.NewKeyText.Text);
            return true;
        };
        scene.Platform.ConfirmAnswer = false;

        window.NewKeyName.Text = "spare";
        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);

        Assert.Equal("This security key already has a StruggleBus key: restore it. Press Restore your signing key from your security key instead of making a new one.", window.NewKeyText.Text);
        Assert.Equal((NewKeyLogic.AlreadyHasKey + "\n\n" + NewKeyLogic.MakeAnyway, NewKeyLogic.Caption), Assert.Single(scene.Platform.Confirmations));
        Assert.StartsWith("Make a new key anyway?", NewKeyLogic.MakeAnyway);
        Assert.Empty(scene.Platform.KeysAsked);
        Assert.Equal("spare", window.NewKeyName.Text);
        Assert.Equal(string.Empty, scene.Notice);

        scene.Platform.ConfirmAnswer = true;
        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);

        Assert.Single(scene.Platform.KeysAsked);
    });

    /// <summary>Without administrator rights the key cannot be asked: the page says so, and a new key needs the same second yes.</summary>
    [Fact]
    public void ASecurityKeyThatCouldNotBeAskedIsSaidAndANewKeyNeedsTheSameSecondYes() => sta.Run(() =>
    {
        using var scene = Open(fleet: null);
        var window = scene.Window;
        scene.Platform.Holds = null;
        scene.Platform.ConfirmAnswers.Enqueue(false);

        window.NewKeyName.Text = "spare";
        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);

        var said = NewKeyLogic.CouldNotCheck(NewKeyLogic.CheckRefused);
        Assert.Equal(said, window.NewKeyText.Text);
        Assert.Equal("The app could not ask the security key whether it already holds a StruggleBus key. Windows did not give administrator rights, so the security key was not asked. Checking needs administrator rights on this PC.", said);
        Assert.Equal((said + "\n\n" + NewKeyLogic.MakeAnyway, NewKeyLogic.Caption), Assert.Single(scene.Platform.Confirmations));
        Assert.Empty(scene.Platform.KeysAsked);

        scene.Platform.ConfirmAnswers.Enqueue(true);
        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);

        Assert.Single(scene.Platform.KeysAsked);
    });

    [Fact]
    public void ANewKeyTheOperatorDeclinesIsMadeButIsNotASigner() => sta.Run(() =>
    {
        var folder = Directory.CreateTempSubdirectory("new-key-window-").FullName;
        try
        {
            using var scene = Open(fleet: null);
            var window = scene.Window;
            scene.Platform.ConfirmAnswer = false;
            scene.Platform.NewKey = name =>
            {
                var publicFile = Path.Combine(folder, NewKeyLogic.FileName(name) + ".pub");
                File.WriteAllText(publicFile, $"sk-ssh-ed25519@openssh.com {KeyA}\n");
                scene.Platform.PublicKeys.Add((publicFile, File.ReadAllText(publicFile)));
                return publicFile;
            };

            window.NewKeyName.Text = "A";
            StaWindowAdminScene.ClickAndWait(window.NewKeyButton);

            Assert.Equal(string.Empty, window.HostSigners.Text);
            Assert.Empty(scene.Platform.HelloPrompts);
            Assert.Equal("id_ed25519_sk_strugglebus_A.pub", Assert.Single((IEnumerable<FoundKey>)window.FoundKeysList.ItemsSource).FileName);
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    });

    [Fact]
    public void NoNameNoToolAndAToolThatMakesNoKeyEachSayWhyAndAddNothing() => sta.Run(() =>
    {
        using var scene = Open(fleet: null);
        var window = scene.Window;

        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);
        Assert.Equal(NewKeyLogic.NameNeeded, scene.Notice);
        Assert.Empty(scene.Platform.KeysAsked);

        window.NewKeyName.Text = "spare";
        var tool = scene.Platform.HardwareSigningTool;
        scene.Platform.HardwareSigningTool = null;
        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);
        Assert.Equal(NewKeyLogic.NoTool, scene.Notice);
        Assert.Empty(scene.Platform.KeysAsked);

        scene.Platform.HardwareSigningTool = tool;
        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);
        Assert.Equal(NewKeyLogic.Failed(255), scene.Notice);
        Assert.Equal("spare", window.NewKeyName.Text);
        Assert.Equal(string.Empty, window.NewKeyText.Text);
        Assert.Equal(string.Empty, window.HostSigners.Text);
        Assert.Empty(scene.Platform.Confirmations);
        Assert.Equal("Key setup for \"spare\" ended, exit code 255: ssh-keygen ended with an error.", LogLines(window)[0]);
        Assert.StartsWith("Key setup started for \"spare\"", LogLines(window)[1]);
    });

    private static List<string> LogLines(MainWindow window) =>
        ((IEnumerable<ConnectionEvent>)window.ConnectionLogList.ItemsSource).Select(entry => entry.Text).ToList();

    [Fact]
    public void AClosedConsoleOrANameTakenEachSayTheirOwnSentenceAndAreLogged() => sta.Run(() =>
    {
        using var scene = Open(fleet: null);
        var window = scene.Window;
        window.NewKeyName.Text = "spare";

        scene.Platform.NewKeyRun = name => new(NewKeyOutcome.Closed, NewKeyLogic.ConsoleClosed, @"C:\u\.ssh\" + NewKeyLogic.FileName(name));
        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);
        Assert.Equal(NewKeyLogic.Closed, scene.Notice);
        Assert.Equal("Key setup for \"spare\" ended, exit code 0xC000013A: the console was closed or the answer was no.", LogLines(window)[0]);

        scene.Platform.NewKeyRun = name => new(NewKeyOutcome.NameTaken, null, @"C:\u\.ssh\" + NewKeyLogic.FileName(name));
        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);
        Assert.Equal(NewKeyLogic.Exists("id_ed25519_sk_strugglebus_spare"), scene.Notice);
        Assert.Equal("Key setup for \"spare\" ended, exit code none: refused before ssh-keygen was started, a key file of that name is already in .ssh.", LogLines(window)[0]);
        Assert.Empty(scene.Platform.Confirmations);
    });

    [Fact]
    public void AnErrorInTheAppIsLoggedAndShown() => sta.Run(() =>
    {
        using var scene = Open(fleet: null);
        var window = scene.Window;
        window.NewKeyName.Text = "spare";
        scene.Platform.NewKeyFailure = new IOException("The .ssh folder could not be made.");

        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);

        Assert.Contains("The .ssh folder could not be made.", scene.Notice);
        Assert.Equal("Key setup for \"spare\" stopped with an error in the app; the notice said why.", LogLines(window)[0]);
        Assert.Equal(string.Empty, window.NewKeyText.Text);
    });

    /// <summary>Windows lists no security key: the owner is asked, and No starts nothing and logs nothing.</summary>
    [Fact]
    public void NoSecurityKeyFoundAsksFirstAndNoStartsNothing() => sta.Run(() =>
    {
        using var scene = Open(fleet: null);
        var window = scene.Window;
        window.NewKeyName.Text = "spare";
        scene.Platform.SecurityKeyPresent = false;
        var logged = LogLines(window).Count;

        scene.Platform.ConfirmAnswers.Enqueue(false);
        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);
        Assert.Equal((NewKeyLogic.NoKeyFound, NewKeyLogic.Caption), Assert.Single(scene.Platform.Confirmations));
        Assert.Empty(scene.Platform.KeysAsked);
        Assert.Equal(logged, LogLines(window).Count);
        Assert.Equal(string.Empty, scene.Notice);

        // Yes carries on, and so does a Windows that cannot say.
        scene.Platform.ConfirmAnswers.Enqueue(true);
        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);
        Assert.Single(scene.Platform.KeysAsked);
        scene.Platform.SecurityKeyPresent = null;
        StaWindowAdminScene.ClickAndWait(window.NewKeyButton);
        Assert.Equal(2, scene.Platform.KeysAsked.Count);
        Assert.Equal(2, scene.Platform.Confirmations.Count);
    });
}
