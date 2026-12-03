using System.Buffers.Binary;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;

namespace StruggleBusMonitor.Tests;

/// <summary>
/// Restoring a key's file from the security key: how the tool is started, where it writes, what is
/// taken from what it wrote, and that nothing in .ssh is ever overwritten. No security key is
/// needed: the tool is a function that writes what the real one would.
/// </summary>
public sealed class RestoreKeyTests : IDisposable
{
    private const string Prefix = "id_ed25519_sk_rk_strugglebus-signing_";
    private static readonly string PublicA = PublicFile(31);
    private static readonly string PublicB = PublicFile(32);

    private readonly string _root = Directory.CreateTempSubdirectory("restore-key-test-").FullName;
    private string Ssh => Path.Combine(_root, ".ssh");
    private string Work => Path.Combine(_root, "work");

    public void Dispose() => Directory.Delete(_root, recursive: true);

    private static byte[] Field(byte[] value)
    {
        var field = new byte[4 + value.Length];
        BinaryPrimitives.WriteUInt32BigEndian(field, (uint)value.Length);
        value.CopyTo(field, 4);
        return field;
    }

    private static byte[] Blob(string type, byte seed, string application, byte[]? trailing = null) =>
        [.. Field(Encoding.ASCII.GetBytes(type)), .. Field(Enumerable.Repeat(seed, 32).ToArray()), .. Field(Encoding.ASCII.GetBytes(application)), .. (trailing ?? Array.Empty<byte>())];

    /// <summary>A hardware key's public file as ssh-keygen writes it: the type, then the key with its application inside.</summary>
    private static string PublicFile(byte seed, string application = NewKeyLogic.Application) =>
        "sk-ssh-ed25519@openssh.com " + Convert.ToBase64String(Blob("sk-ssh-ed25519@openssh.com", seed, application)) + "\n";

    /// <summary>A tool that writes these files into the folder it is given, and exits with this code.</summary>
    private static Func<string, Task<int>> Writes(int exit, params (string File, string Text)[] files) => folder =>
    {
        foreach (var (file, text) in files) File.WriteAllText(Path.Combine(folder, file), text);
        return Task.FromResult(exit);
    };

    /// <summary>The same, then something more done to the folder before the tool exits.</summary>
    private static Func<string, Task<int>> WritesThen(Action<string> then, params (string File, string Text)[] files) => async folder =>
    {
        var exit = await Writes(0, files)(folder);
        then(folder);
        return exit;
    };

    private static (string, string)[] Pair(string toolName, string publicText) =>
        [(toolName, "a key handle " + toolName), (toolName + ".pub", publicText)];

    private Task<IReadOnlyList<RestoredKey>> Restore(Func<string, Task<int>> run) => SshKeygen.RestoreKeysAsync(Ssh, Work, run);

    private bool WorkIsEmpty() => !Directory.Exists(Work) || !Directory.EnumerateFileSystemEntries(Work).Any();

    private bool SshIsEmpty() => !Directory.Exists(Ssh) || !Directory.EnumerateFileSystemEntries(Ssh).Any();

    /// <summary>A junction needs no special right to make, unlike a symbolic link, so a test can always make one.</summary>
    private static void Junction(string link, string target)
    {
        var start = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "cmd.exe")) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true };
        foreach (var argument in new[] { "/c", "mklink", "/J", link, target }) start.ArgumentList.Add(argument);
        using var process = Process.Start(start)!;
        process.StandardOutput.ReadToEnd();
        process.WaitForExit();
        Assert.Equal(0, process.ExitCode);
    }

    [Fact]
    public void TheToolIsAskedForEveryResidentKeyWithNoPassphraseAndNothingElse()
    {
        Assert.Equal("-K -N \"\"", RestoreKeyLogic.Arguments);
        Assert.Equal(Prefix, RestoreKeyLogic.ToolPrefix);
    }

    /// <summary>The owner's decision: elevated through Windows' prompt, by full path, in the new folder, never a shell.</summary>
    [Fact]
    public void TheToolIsStartedElevatedByFullPathInTheNewFolder()
    {
        var start = SshKeygen.ElevatedStart(@"C:\Program Files\OpenSSH\ssh-keygen.exe", @"C:\u\AppData\Local\StruggleBusMonitor\restore-1");

        Assert.Equal(@"C:\Program Files\OpenSSH\ssh-keygen.exe", start.FileName);
        Assert.Equal(RestoreKeyLogic.Arguments, start.Arguments);
        Assert.Empty(start.ArgumentList);
        Assert.True(start.UseShellExecute);
        Assert.Equal("runas", start.Verb);
        Assert.Equal(@"C:\u\AppData\Local\StruggleBusMonitor\restore-1", start.WorkingDirectory);
    }

    [Fact]
    public async Task WaitingForAStartedProgramGivesItsExitCode()
    {
        // where.exe, asked quietly for a program no PC has, says no with exit code 1.
        var start = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "where.exe"), "/q no-such-program-strugglebus") { UseShellExecute = true, WindowStyle = ProcessWindowStyle.Hidden };

        Assert.Equal(1, await SshKeygen.RunToExitAsync(start));
    }

    [Fact]
    public async Task TheToolRunsInANewEmptyFolderOfTheOperatorsOwnAndNeverInSsh()
    {
        Directory.CreateDirectory(Ssh);
        File.WriteAllText(Path.Combine(Ssh, "known_hosts"), "x");
        string? ranIn = null;
        using var me = WindowsIdentity.GetCurrent();

        await Restore(folder =>
        {
            ranIn = folder;
            Assert.Empty(Directory.EnumerateFileSystemEntries(folder));
            var security = new DirectoryInfo(folder).GetAccessControl();
            Assert.True(security.AreAccessRulesProtected);
            Assert.Equal(me.User, security.GetOwner(typeof(SecurityIdentifier)));
            var rules = security.GetAccessRules(true, true, typeof(SecurityIdentifier)).Cast<FileSystemAccessRule>().ToList();
            Assert.All(rules, rule => Assert.False(rule.IsInherited));
            Assert.Equal(
                new[] { me.User!, new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null), new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null) }.Order(),
                rules.Select(rule => (SecurityIdentifier)rule.IdentityReference).Distinct().Order());
            return Task.FromResult(0);
        });

        Assert.NotNull(ranIn);
        Assert.Equal(Work, Path.GetDirectoryName(ranIn));
        Assert.Matches("^restore-[0-9a-f]{32}$", Path.GetFileName(ranIn));
        Assert.False(Directory.Exists(ranIn));
        Assert.Equal(["known_hosts"], Directory.EnumerateFiles(Ssh).Select(Path.GetFileName));
    }

    /// <summary>
    /// Before a new key is made the security key is asked whether it holds one of the app's keys,
    /// with the same elevated tool, in a new folder of the operator's own that is then deleted.
    /// Other services' keys do not count, and nothing reaches .ssh.
    /// </summary>
    [Fact]
    public async Task TheSecurityKeyIsAskedWhetherItHoldsOneOfTheAppsKeysAndNothingIsKept()
    {
        string? ranIn = null;
        var holds = await SshKeygen.HoldsThisAppsKeyAsync(Work, async folder =>
        {
            ranIn = folder;
            return await Writes(0, [.. Pair(Prefix + "spare-3f9a1c", PublicA), .. Pair("id_ed25519_sk_rk_github", PublicFile(9, "ssh:github"))])(folder);
        });

        Assert.True(holds);
        Assert.False(Directory.Exists(ranIn));
        Assert.True(WorkIsEmpty());
        Assert.True(SshIsEmpty());
        Assert.False(await SshKeygen.HoldsThisAppsKeyAsync(Work, Writes(0, Pair("id_ed25519_sk_rk_github", PublicFile(9, "ssh:github")))));
        Assert.False(await SshKeygen.HoldsThisAppsKeyAsync(Work, Writes(0, Pair(Prefix + "spare", PublicFile(9, "ssh:other")))));
        Assert.False(await SshKeygen.HoldsThisAppsKeyAsync(Work, Writes(0)));
        Assert.True(WorkIsEmpty());
    }

    [Fact]
    public async Task ASecurityKeyThatCouldNotBeAskedIsSaidInWords()
    {
        Assert.Equal(NewKeyLogic.CheckFailed(1), (await Assert.ThrowsAsync<InvalidOperationException>(() => SshKeygen.HoldsThisAppsKeyAsync(Work, Writes(1, Pair(Prefix + "spare", PublicA))))).Message);
        Assert.Equal(NewKeyLogic.CheckRefused, (await Assert.ThrowsAsync<InvalidOperationException>(() => SshKeygen.HoldsThisAppsKeyAsync(Work, _ => throw new Win32Exception(1223)))).Message);
        Assert.Equal(NewKeyLogic.CheckRefused, (await Assert.ThrowsAsync<InvalidOperationException>(() => SshKeygen.HoldsThisAppsKeyAsync(Work, _ => throw new Win32Exception(5)))).Message);
        Assert.Contains("administrator rights", NewKeyLogic.CheckRefused);
        Assert.Equal("ssh-keygen stopped with code 1: the PIN prompt was cancelled or timed out, the PIN was wrong, or the security key has no PIN yet.", NewKeyLogic.CheckFailed(1));
        Assert.True(WorkIsEmpty());
    }

    [Fact]
    public async Task APairIsPutInSshUnderTheAppsNameAndTheFolderIsRemoved()
    {
        var restored = await Restore(Writes(0, Pair(Prefix + "spare", PublicA)));

        Assert.Equal([new RestoredKey("spare", RestoreResult.Restored)], restored);
        Assert.Equal("a key handle " + Prefix + "spare", File.ReadAllText(Path.Combine(Ssh, "id_ed25519_sk_strugglebus_spare")));
        Assert.Equal(PublicA, File.ReadAllText(Path.Combine(Ssh, "id_ed25519_sk_strugglebus_spare.pub")));
        Assert.Equal(2, Directory.EnumerateFiles(Ssh).Count());
        Assert.True(WorkIsEmpty());
        Assert.Equal("Restored 1 key: spare. A key that is not yet a site signer is listed under Keys you already have, and signs nothing until you add it with Add this key.", RestoreKeyLogic.Summary(restored));
    }

    /// <summary>The two names the tool really wrote, from the owner's security key on 2026-11-30: one this app made ("YubiKey-Gold"), one made by hand with no user.</summary>
    private const string RealNamed = "597562694b65792d476f6c64000e2da8305271d673c11757dc46ef2ccf845be7";
    private const string RealUnnamed = "bfc8a295fedb3ec52e5191e5da642f89db5dc9f8238781ae1fe4373689dcc4ee";

    /// <summary>A 32-byte user id in the tool's hex: this text, then these bytes, then zeros to fill it.</summary>
    private static string Id(string text, params byte[] then)
    {
        var id = new byte[32];
        Encoding.ASCII.GetBytes(text).CopyTo(id, 0);
        then.CopyTo(id, text.Length);
        return Convert.ToHexStringLower(id);
    }

    public static TheoryData<string, string?, bool> ToolNames() => new()
    {
        { RealNamed, "YubiKey-Gold", true },
        { RealUnnamed, "key-bfc8a295", false },
        // A name with nothing after its zero byte.
        { Id("YubiKey-Gold"), "YubiKey-Gold", true },
        // A name and then non-zero bytes with no zero between: no name ends, so it has none.
        { Id("YubiKey-Gold", [.. Enumerable.Repeat((byte)0xff, 20)]), "key-59756269", false },
        // A real id whose text before the zero is not a name the app gives.
        { Id("two words", 0, 0x11, 0x22), "key-74776f20", false },
        { Id("ok", 0x80, 0), "key-6f6b8000", false },
        { Id(string.Empty, 0, 0x5a), "key-005a0000", false },
        // Text, as the tool writes it elsewhere, is the name as it stands.
        { "spare", "spare", true },
        { "two words", null, false },
        // The tool writes hex in lower case only; upper case is not its id, and as text no 64-character name passes.
        { RealNamed.ToUpperInvariant(), null, false },
        { RealNamed[..63], null, false },
        { RealNamed + "0", null, false },
        // The tool drops zero bytes from the end of an id, so an unlucky id is shorter: they are put back.
        { Id("YubiKey-Gold", [0, .. Enumerable.Repeat((byte)0x5a, 18)])[..62], "YubiKey-Gold", true },
        { RealUnnamed[..62], "key-bfc8a295", false },
        { RealNamed[..61], null, false },
        { "597562694b65792d476f6c6400", "YubiKey-Gold", true },
        { "6f6b8000000000000000000000", "key-6f6b8000", false },
        // Hex no longer than a name may be a name typed as text, so it is read as one.
        { "deadbeefdeadbeefdeadbeef", "deadbeefdeadbeefdeadbeef", true },
        { "cafe", "cafe", true },
        { string.Empty, null, false }
    };

    [Theory]
    [MemberData(nameof(ToolNames))]
    public void AKeysNameIsWorkedOutFromWhatTheToolWrote(string written, string? name, bool ownName)
    {
        var named = RestoreKeyLogic.NameFrom(written);

        Assert.Equal(name, named?.Name);
        if (named is null) return;
        Assert.Equal(ownName, named.OwnName);
        Assert.Null(NewKeyLogic.NameProblem(named.Name));
    }

    /// <summary>A key made with a user id of its own comes back under that id, even when it is longer than any name, so Restore finds new keys as it finds old ones.</summary>
    [Theory]
    [InlineData("spare-3f9a1c")]
    [InlineData("abcdefghijklmnopqrstuvwx-0a1b2c")]
    public async Task AKeyMadeWithAUniqueUserIdIsRestoredUnderThatId(string userId)
    {
        Assert.Equal(new ToolName(userId, OwnName: true), RestoreKeyLogic.NameFrom(Id(userId, 0)));
        Assert.Equal(new ToolName(userId, OwnName: true), RestoreKeyLogic.NameFrom(userId));

        var restored = await Restore(Writes(0, Pair(Prefix + Id(userId, 0), PublicA)));

        Assert.Equal([new RestoredKey(userId, RestoreResult.Restored)], restored);
        Assert.Equal(PublicA, File.ReadAllText(Path.Combine(Ssh, NewKeyLogic.FileName(userId) + ".pub")));
    }

    [Theory]
    [InlineData("abcdefghijklmnopqrstuvwxy-0a1b2c")]
    [InlineData("abcdefghijklmnopqrstuvwxy-0A1B2C")]
    [InlineData("-spare-0a1b2c")]
    public void AnIdThatIsNeitherANameNorOneTheAppGivesIsNotTakenAsAName(string text) => Assert.Null(RestoreKeyLogic.NameFrom(text));

    private static SiteSigner SignerOf(string publicText) => FleetPublishLogic.Signers(SiteSignersLogic.LineFor(publicText))[0];

    /// <summary>After a restore, each key now here is matched by its key against the site's signers, and said either way.</summary>
    [Fact]
    public void ARestoredKeyIsCheckedAgainstTheSitesSigners()
    {
        var files = new[]
        {
            (@"C:\u\.ssh\id_ed25519_sk_strugglebus_desk-3f9a1c.pub", PublicA),
            (@"C:\u\.ssh\id_ed25519_sk_strugglebus_spare.pub", PublicB),
            (@"C:\u\.ssh\id_ed25519_sk_strugglebus_old.pub", PublicA)
        };
        RestoredKey[] keys =
        [
            new("desk-3f9a1c", RestoreResult.Restored),
            new("spare", RestoreResult.AlreadyHere),
            new("old", RestoreResult.NameTaken),
            new("gone", RestoreResult.Restored)
        ];

        Assert.Equal(
            "This is your key desk-3f9a1c, already trusted by this site.\n" +
            "The key spare is not one of this site's signers on this PC. Add it with Add this key only if its fingerprint is one you know as yours.",
            RestoreKeyLogic.Trusted(keys, files, [SignerOf(PublicA)]));
        Assert.Equal(RestoreKeyLogic.NotASigner("desk-3f9a1c"), RestoreKeyLogic.Trusted([keys[0]], files, []));
        Assert.Equal(string.Empty, RestoreKeyLogic.Trusted([keys[0]], [(files[0].Item1, "not a key")], [SignerOf(PublicA)]));
    }

    [Fact]
    public async Task TheRealNamesAreRestoredOneUnderItsOwnNameAndOneUnderTheAppsName()
    {
        var restored = await Restore(Writes(0, [.. Pair(Prefix + RealNamed, PublicA), .. Pair(Prefix + RealUnnamed, PublicB)]));

        Assert.Equal([new RestoredKey("YubiKey-Gold", RestoreResult.Restored), new RestoredKey("key-bfc8a295", RestoreResult.Restored, OwnName: false)], restored);
        Assert.Equal(PublicA, File.ReadAllText(Path.Combine(Ssh, "id_ed25519_sk_strugglebus_YubiKey-Gold.pub")));
        Assert.Equal("a key handle " + Prefix + RealUnnamed, File.ReadAllText(Path.Combine(Ssh, "id_ed25519_sk_strugglebus_key-bfc8a295")));
        Assert.Equal(PublicB, File.ReadAllText(Path.Combine(Ssh, "id_ed25519_sk_strugglebus_key-bfc8a295.pub")));
        Assert.Equal(4, Directory.EnumerateFiles(Ssh).Count());
        Assert.True(WorkIsEmpty());
        Assert.Equal(
            "Restored 2 keys: YubiKey-Gold," +
            " key-bfc8a295. A key that is not yet a site signer is listed under Keys you already have, and signs nothing until you add it with Add this key.\n" +
            "Made without a name, so this app named the file after the start of the key's id: key-bfc8a295. To tell which key that is, use its fingerprint, shown in the list.",
            RestoreKeyLogic.Summary(restored));
    }

    /// <summary>Two keys with no name whose ids start alike would get one name: the second is refused, never put over the first.</summary>
    [Fact]
    public async Task TwoUnnamedKeysWhoseIdsStartAlikeNeverShareAFile()
    {
        // Sorts after the real one, so the real one is read first.
        var second = RealUnnamed[..8] + "ff" + RealUnnamed[10..];

        var restored = await Restore(Writes(0, [.. Pair(Prefix + RealUnnamed, PublicA), .. Pair(Prefix + second, PublicB)]));

        Assert.Equal([new RestoredKey("key-bfc8a295", RestoreResult.Restored, OwnName: false), new RestoredKey("key-bfc8a295", RestoreResult.NameTaken, OwnName: false)], restored);
        Assert.Equal(PublicA, File.ReadAllText(Path.Combine(Ssh, "id_ed25519_sk_strugglebus_key-bfc8a295.pub")));
        Assert.Equal("a key handle " + Prefix + RealUnnamed, File.ReadAllText(Path.Combine(Ssh, "id_ed25519_sk_strugglebus_key-bfc8a295")));
        Assert.Equal(2, Directory.EnumerateFiles(Ssh).Count());
        Assert.True(WorkIsEmpty());
        Assert.Contains("A different key has this name: key-bfc8a295.", RestoreKeyLogic.Summary(restored));
    }

    /// <summary>A worked-out name changes nothing else: another application's key under a hex id is still not this app's, and a refused id is named as the tool wrote it.</summary>
    [Fact]
    public async Task AHexIdStillPassesEveryOtherCheck()
    {
        var restored = await Restore(Writes(0, [.. Pair(Prefix + RealNamed, PublicFile(42, "ssh:strugglebus-signing_x")), .. Pair(Prefix + RealUnnamed.ToUpperInvariant(), PublicA)]));

        Assert.Equal([new RestoredKey("YubiKey-Gold", RestoreResult.NotThisApp), new RestoredKey(RealUnnamed.ToUpperInvariant(), RestoreResult.BadName)], restored.OrderBy(key => key.Result));
        Assert.True(SshIsEmpty());
        Assert.True(WorkIsEmpty());
    }

    [Fact]
    public async Task TheSameKeyAlreadyHereIsLeftAlone()
    {
        Directory.CreateDirectory(Ssh);
        File.WriteAllText(Path.Combine(Ssh, "id_ed25519_sk_strugglebus_A"), "mine");
        File.WriteAllText(Path.Combine(Ssh, "id_ed25519_sk_strugglebus_A.pub"), PublicA.TrimEnd() + " strugglebus-A\r\n");

        var restored = await Restore(Writes(0, Pair(Prefix + "A", PublicA)));

        Assert.Equal([new RestoredKey("A", RestoreResult.AlreadyHere)], restored);
        Assert.Equal("mine", File.ReadAllText(Path.Combine(Ssh, "id_ed25519_sk_strugglebus_A")));
        Assert.Equal(PublicA.TrimEnd() + " strugglebus-A\r\n", File.ReadAllText(Path.Combine(Ssh, "id_ed25519_sk_strugglebus_A.pub")));
        Assert.True(WorkIsEmpty());
        Assert.StartsWith("Already here: A.", RestoreKeyLogic.Summary(restored));
    }

    [Theory]
    [InlineData("id_ed25519_sk_strugglebus_A", "mine", "id_ed25519_sk_strugglebus_A.pub", "other")]
    [InlineData("id_ed25519_sk_strugglebus_A", "mine", "unrelated", "x")]
    [InlineData("unrelated", "x", "id_ed25519_sk_strugglebus_A.pub", "not a key at all")]
    public async Task ADifferentKeyWithTheNameIsNeverOverwritten(string firstFile, string firstText, string secondFile, string secondText)
    {
        Directory.CreateDirectory(Ssh);
        File.WriteAllText(Path.Combine(Ssh, firstFile), firstText);
        File.WriteAllText(Path.Combine(Ssh, secondFile), secondText == "other" ? PublicB : secondText);
        var before = Directory.EnumerateFiles(Ssh).Order().Select(path => (path, File.ReadAllText(path))).ToList();

        var restored = await Restore(Writes(0, Pair(Prefix + "A", PublicA)));

        Assert.Equal([new RestoredKey("A", RestoreResult.NameTaken)], restored);
        Assert.Equal(before, Directory.EnumerateFiles(Ssh).Order().Select(path => (path, File.ReadAllText(path))).ToList());
        Assert.True(WorkIsEmpty());
        Assert.StartsWith("A different key has this name: A.", RestoreKeyLogic.Summary(restored));
    }

    /// <summary>Security's condition 3: other services' pairs are deleted, never moved, and never named.</summary>
    [Fact]
    public async Task AnotherServicesPairIsDeletedAndNeverMoved()
    {
        var seen = new List<string?>();
        var restored = await Restore(WritesThen(
            folder => seen.AddRange(Directory.EnumerateFiles(folder).Select(Path.GetFileName)),
            [.. Pair("id_ed25519_sk_rk_github.com_me", PublicFile(41, "ssh:github.com")), .. Pair("id_ecdsa_sk_rk", "ecdsa"), .. Pair(Prefix + "A", PublicA)]));

        Assert.Equal(6, seen.Count);
        Assert.Equal(
            [new RestoredKey("A", RestoreResult.Restored), new RestoredKey("id_ecdsa_sk_rk", RestoreResult.NotThisApp), new RestoredKey("id_ed25519_sk_rk_github.com_me", RestoreResult.NotThisApp)],
            restored.OrderBy(key => key.Result).ThenBy(key => key.Name, StringComparer.Ordinal));
        Assert.Equal(["id_ed25519_sk_strugglebus_A", "id_ed25519_sk_strugglebus_A.pub"], Directory.EnumerateFiles(Ssh).Select(Path.GetFileName).Order());
        Assert.True(WorkIsEmpty());

        var summary = RestoreKeyLogic.Summary(restored);
        Assert.Contains("Left on the security key: 2 keys not made by this app. ssh-keygen copied their files out too; they were deleted at once.", summary);
        Assert.DoesNotContain("github", summary);
        Assert.DoesNotContain(RestoreKeyLogic.NothingFound, summary);
    }

    [Fact]
    public async Task PairsThatAreBadlyNamedNotAHardwareKeyOrAnotherApplicationsAreSkipped()
    {
        var restored = await Restore(Writes(0,
        [
            .. Pair(Prefix + "two words", PublicA),
            .. Pair(Prefix + "soft", "ssh-ed25519 " + Convert.ToBase64String(SshSignatureMaker.Key("ssh-ed25519")) + "\n"),
            .. Pair(Prefix + "junk", "not a key"),
            // Named like the app's own, but the key inside says another application.
            .. Pair(Prefix + "other", PublicFile(42, "ssh:strugglebus-signing_x")),
            (Prefix + "lonely.pub", PublicB),
            (Prefix + "odd.pubx", PublicB),
            (Prefix + "handle-only", "a key handle")
        ]));

        Assert.Equal(
            [
                new RestoredKey("junk", RestoreResult.NotAHardwareKey),
                new RestoredKey("lonely", RestoreResult.NoKeyFile),
                new RestoredKey("other", RestoreResult.NotThisApp),
                new RestoredKey("soft", RestoreResult.NotAHardwareKey),
                new RestoredKey("two words", RestoreResult.BadName)
            ],
            restored);
        Assert.True(SshIsEmpty());
        Assert.True(WorkIsEmpty());

        var summary = RestoreKeyLogic.Summary(restored);
        Assert.Contains("Not restored, a name this app would not give a key: two words.", summary);
        Assert.Contains("Not restored, not a hardware key: junk, soft.", summary);
        Assert.Contains("Not restored, ssh-keygen wrote no key file: lonely.", summary);
        Assert.Contains("Left on the security key: 1 key not made by this app. ssh-keygen copied its file out too; it was deleted at once.", summary);
        Assert.DoesNotContain(RestoreKeyLogic.NothingFound, summary);
        Assert.DoesNotContain("Restored", summary);
    }

    [Fact]
    public async Task AFileThisAccountCannotReadIsSaidAndNothingIsHalfWritten()
    {
        using var me = WindowsIdentity.GetCurrent();
        var restored = await Restore(WritesThen(folder =>
        {
            var handle = new FileInfo(Path.Combine(folder, Prefix + "A"));
            var security = handle.GetAccessControl();
            security.AddAccessRule(new FileSystemAccessRule(me.User!, FileSystemRights.ReadData, AccessControlType.Deny));
            handle.SetAccessControl(security);
        }, Pair(Prefix + "A", PublicA)));

        Assert.Equal([new RestoredKey("A", RestoreResult.Unreadable)], restored);
        Assert.True(SshIsEmpty());
        Assert.True(WorkIsEmpty());
        Assert.StartsWith("Not restored, ssh-keygen wrote a file this Windows account cannot read: A.", RestoreKeyLogic.Summary(restored));
    }

    /// <summary>Security's condition 2: a link in the folder, a folder in it, or other permissions on it, and nothing is taken.</summary>
    [Theory]
    [InlineData("junction")]
    [InlineData("folder")]
    [InlineData("permissions")]
    public async Task AFolderChangedByAnythingButTheToolTakesNothing(string change)
    {
        var elsewhere = Directory.CreateDirectory(Path.Combine(_root, "elsewhere")).FullName;
        File.WriteAllText(Path.Combine(elsewhere, "keep"), "kept");

        var error = await Assert.ThrowsAsync<InvalidOperationException>(() => Restore(WritesThen(folder =>
        {
            if (change == "junction") Junction(Path.Combine(folder, "link"), elsewhere);
            if (change == "folder") Directory.CreateDirectory(Path.Combine(folder, "inside"));
            if (change == "permissions")
            {
                var info = new DirectoryInfo(folder);
                var security = info.GetAccessControl();
                security.AddAccessRule(new FileSystemAccessRule(new SecurityIdentifier(WellKnownSidType.WorldSid, null), FileSystemRights.Read, AccessControlType.Allow));
                info.SetAccessControl(security);
            }
        }, Pair(Prefix + "A", PublicA))));

        Assert.Equal(RestoreKeyLogic.FolderChanged, error.Message);
        Assert.True(SshIsEmpty());
        Assert.True(WorkIsEmpty());
        Assert.Equal("kept", File.ReadAllText(Path.Combine(elsewhere, "keep")));
    }

    [Fact]
    public async Task AFolderReachedThroughALinkIsNeverUsedAndTheToolIsNotStarted()
    {
        var real = Directory.CreateDirectory(Path.Combine(_root, "real")).FullName;
        var linked = Path.Combine(_root, "linked");
        Junction(linked, real);
        try
        {
            var started = false;

            var error = await Assert.ThrowsAsync<InvalidOperationException>(() => SshKeygen.RestoreKeysAsync(Ssh, Path.Combine(linked, "work"), _ =>
            {
                started = true;
                return Task.FromResult(0);
            }));

            Assert.Equal(RestoreKeyLogic.FolderUnderALink, error.Message);
            Assert.False(started);
            Assert.Equal(["work"], Directory.EnumerateFileSystemEntries(real).Select(Path.GetFileName));
            Assert.Empty(Directory.EnumerateFileSystemEntries(Path.Combine(real, "work")));
        }
        finally
        {
            // Removes the junction itself; Directory.Delete's recursion cannot.
            Directory.Delete(linked);
        }
    }

    [Fact]
    public async Task AKeyHoldingNoneOfTheAppsKeysSaysSo()
    {
        Assert.Equal(RestoreKeyLogic.NothingFound, RestoreKeyLogic.Summary(await Restore(Writes(0))));

        var others = await Restore(Writes(0, Pair("id_ed25519_sk_rk_github_me", PublicA)));
        Assert.Equal(RestoreKeyLogic.NothingFound + "\nLeft on the security key: 1 key not made by this app. ssh-keygen copied its file out too; it was deleted at once.", RestoreKeyLogic.Summary(others));
        Assert.True(WorkIsEmpty());
    }

    [Fact]
    public void ManyKeysAreCountedInWords()
    {
        var summary = RestoreKeyLogic.Summary([new("A", RestoreResult.Restored), new("spare", RestoreResult.Restored)]);

        Assert.StartsWith("Restored 2 keys: A, spare.", summary);
    }

    [Fact]
    public void TheApplicationIsReadFromTheKeyItselfAndOnlyFromAWellFormedOne()
    {
        Assert.Equal("ssh:strugglebus-signing", RestoreKeyLogic.ApplicationOf(PublicA));
        Assert.Equal("ssh:github.com", RestoreKeyLogic.ApplicationOf(PublicFile(1, "ssh:github.com").TrimEnd() + " a comment"));
        Assert.Null(RestoreKeyLogic.ApplicationOf("sk-ssh-ed25519@openssh.com " + Convert.ToBase64String(Blob("t", 1, NewKeyLogic.Application, trailing: [0]))));
        Assert.Null(RestoreKeyLogic.ApplicationOf("sk-ssh-ed25519@openssh.com " + Convert.ToBase64String(Blob("t", 1, NewKeyLogic.Application)[..^3])));
        Assert.Null(RestoreKeyLogic.ApplicationOf("sk-ssh-ed25519@openssh.com " + Convert.ToBase64String([0, 0, 0, 1, 65])));
        Assert.Null(RestoreKeyLogic.ApplicationOf("sk-ssh-ed25519@openssh.com AAAA*"));
        Assert.Null(RestoreKeyLogic.ApplicationOf("one-word"));
    }

    /// <summary>The tool failing, the console closed included, restores nothing, even what it wrote, and the folder goes.</summary>
    [Fact]
    public async Task AToolThatFailsRestoresNothingSaysWhyAndLeavesNothingBehind()
    {
        var error = await Assert.ThrowsAsync<InvalidOperationException>(() => Restore(Writes(255, Pair(Prefix + "A", PublicA))));

        Assert.Equal(RestoreKeyLogic.Failed(255), error.Message);
        Assert.StartsWith("No key file was restored: ssh-keygen stopped with code 255.", error.Message);
        Assert.Contains("the PIN was wrong", error.Message);
        Assert.Contains("no security key is plugged in", error.Message);
        Assert.False(Directory.Exists(Ssh));
        Assert.True(WorkIsEmpty());
    }

    /// <summary>Security's condition 5: a cancelled prompt is said, leaves no folder, and is not asked again.</summary>
    [Fact]
    public async Task ACancelledPermissionPromptIsSaidInWordsAndLeavesNoFolder()
    {
        var asked = 0;
        var error = await Assert.ThrowsAsync<InvalidOperationException>(() => Restore(_ =>
        {
            asked++;
            throw new Win32Exception(RestoreKeyLogic.PromptRefused);
        }));

        Assert.Equal(RestoreKeyLogic.Refused, error.Message);
        Assert.StartsWith("Nothing was changed", error.Message);
        Assert.Contains("Restoring needs administrator rights on this PC. Ask whoever manages it, or sign from a PC where you have them.", error.Message);
        Assert.Equal(1, asked);
        Assert.False(Directory.Exists(Ssh));
        Assert.True(WorkIsEmpty());
    }

    /// <summary>An account that may not ask for administrator rights at all is told so in the same words.</summary>
    [Fact]
    public async Task ElevationDeniedOutrightIsSaidInWords()
    {
        var error = await Assert.ThrowsAsync<InvalidOperationException>(() => Restore(_ => throw new Win32Exception(RestoreKeyLogic.AccessDenied)));

        Assert.Equal(RestoreKeyLogic.Refused, error.Message);
        Assert.True(WorkIsEmpty());
    }

    [Fact]
    public async Task AnyOtherFailureToStartIsNotMistakenForARefusalAndStillLeavesNothingBehind()
    {
        await Assert.ThrowsAsync<Win32Exception>(() => Restore(_ => throw new Win32Exception(2)));

        Assert.True(WorkIsEmpty());
    }
}

[Collection(StaWindowAdminCollection.Name)]
public sealed class RestoreKeyWindowTests(StaWindowAdminFixture sta)
{
    private static readonly string KeyA = Convert.ToBase64String(SshSignatureMaker.Key(seed: 33));

    private static StaWindowAdminScene Open()
    {
        var scene = new StaWindowAdminScene().Enroll();
        try
        {
            scene.Bus.On("GET /api/mobile/site-documents/fleet", _ => StaWindowAdminBus.Fail(404, "Not found."));
            scene.Open();
            scene.Window.AdminNav.IsChecked = true;
            scene.Window.ShowAdminPlace(AdminPlace.SigningKeys);
            return scene;
        }
        catch
        {
            scene.Dispose();
            throw;
        }
    }

    private static List<FoundKey> Found(MainWindow window) => ((IEnumerable<FoundKey>)window.FoundKeysList.ItemsSource).ToList();

    /// <summary>Security's condition 4: a restored key is only listed; adding it is still Add this key.</summary>
    [Fact]
    public void ARestoredKeyIsSaidAndListedWithAddThisKeyButIsNotASigner() => sta.Run(() =>
    {
        using var scene = Open();
        var window = scene.Window;
        scene.Platform.Restore = () =>
        {
            Assert.Equal(RestoreKeyLogic.WaitText, window.RestoreKeyText.Text);
            scene.Platform.PublicKeys.Add((@"C:\u\.ssh\id_ed25519_sk_strugglebus_spare.pub", $"sk-ssh-ed25519@openssh.com {KeyA}\n"));
            return [new RestoredKey("spare", RestoreResult.Restored), new RestoredKey("A", RestoreResult.AlreadyHere)];
        };

        StaWindowAdminScene.ClickAndWait(window.RestoreKeyButton);

        Assert.Equal([scene.Platform.HardwareSigningTool!], scene.Platform.RestoresAsked);
        Assert.Equal(RestoreKeyLogic.Summary([new("spare", RestoreResult.Restored), new("A", RestoreResult.AlreadyHere)]) + "\n" + RestoreKeyLogic.NotASigner("spare"), window.RestoreKeyText.Text);
        Assert.Equal("id_ed25519_sk_strugglebus_spare.pub", Assert.Single(Found(window)).FileName);
        Assert.Equal(string.Empty, window.HostSigners.Text);
        Assert.Empty(scene.Platform.Confirmations);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Equal(string.Empty, scene.Notice);
    });

    /// <summary>
    /// On another PC: the site has a signer, this PC has none of their files. Restore is the main
    /// action, a new key comes second, and once the file is back the key is said to be trusted.
    /// </summary>
    [Fact]
    public void WithSignersButNoKeyFileHereRestoreComesFirstAndTheRestoredKeyIsSaidToBeTrusted() => sta.Run(() =>
    {
        using var scene = Open();
        var window = scene.Window;
        Assert.Equal(System.Windows.Visibility.Collapsed, window.RestoreFirstPanel.Visibility);
        Assert.Equal(SiteSignersLogic.NewKeyHeading(restoreFirst: false), window.NewKeyHeading.Text);

        window.HostSigners.Text = SiteSignersLogic.LineFor($"sk-ssh-ed25519@openssh.com {KeyA}");

        Assert.Equal(System.Windows.Visibility.Visible, window.RestoreFirstPanel.Visibility);
        Assert.Equal(SiteSignersLogic.RestoreWhy, window.RestoreFirstText.Text);
        Assert.Equal(SiteSignersLogic.RestoreButton, window.RestoreFirstButton.Content);
        Assert.Equal("Your key stays safe on the security key, but this PC shows you what you're signing, so sign releases from a PC you trust.", window.RestoreFirstTrust.Text);
        Assert.Equal(RestoreKeyLogic.SignFromATrustedPc, window.RestoreTrust.Text);
        Assert.Equal(SiteSignersLogic.NewKeyHeading(restoreFirst: true), window.NewKeyHeading.Text);
        Assert.Same(window.FindResource("BtnOutline"), window.NewKeyButton.Style);
        Assert.Contains(SiteSignersLogic.RestoreWhy, window.SigningKeyText.Text);

        scene.Platform.Restore = () =>
        {
            scene.Platform.PublicKeys.Add((@"C:\u\.ssh\id_ed25519_sk_strugglebus_desk-3f9a1c.pub", $"sk-ssh-ed25519@openssh.com {KeyA}\n"));
            scene.Platform.KeyFiles.Add(@"C:\u\.ssh\id_ed25519_sk_strugglebus_desk-3f9a1c");
            return [new RestoredKey("desk-3f9a1c", RestoreResult.Restored)];
        };
        StaWindowAdminScene.ClickAndWait(window.RestoreFirstButton);

        Assert.EndsWith("\n" + RestoreKeyLogic.IsASigner("desk-3f9a1c"), window.RestoreKeyText.Text);
        Assert.Equal("This is your key desk-3f9a1c, already trusted by this site.", RestoreKeyLogic.IsASigner("desk-3f9a1c"));
        Assert.Equal(System.Windows.Visibility.Collapsed, window.RestoreFirstPanel.Visibility);
        Assert.Same(window.FindResource("Btn"), window.NewKeyButton.Style);
        Assert.Contains("(id_ed25519_sk_strugglebus_desk-3f9a1c)", window.SigningKeyText.Text);
        Assert.Equal("desk-3f9a1c", Assert.Single((IEnumerable<SignerRow>)window.SignersList.ItemsSource).Name);
        Assert.Empty(scene.Platform.HelloPrompts);
        Assert.Equal(string.Empty, scene.Notice);
    });

    [Fact]
    public void EachOtherOutcomeIsSaidInWords() => sta.Run(() =>
    {
        using var scene = Open();
        var window = scene.Window;

        scene.Platform.Restore = () => [];
        StaWindowAdminScene.ClickAndWait(window.RestoreKeyButton);
        Assert.Equal(RestoreKeyLogic.NothingFound, window.RestoreKeyText.Text);

        scene.Platform.Restore = () => [new RestoredKey("A", RestoreResult.NameTaken)];
        StaWindowAdminScene.ClickAndWait(window.RestoreKeyButton);
        Assert.StartsWith("A different key has this name: A.", window.RestoreKeyText.Text);
        Assert.Equal(string.Empty, scene.Notice);
    });

    [Fact]
    public void NoToolARefusedPromptAFailingToolAndAChangedFolderEachSayWhyAndRestoreNothing() => sta.Run(() =>
    {
        using var scene = Open();
        var window = scene.Window;
        var tool = scene.Platform.HardwareSigningTool;

        scene.Platform.HardwareSigningTool = null;
        StaWindowAdminScene.ClickAndWait(window.RestoreKeyButton);
        Assert.Equal(RestoreKeyLogic.NoTool, scene.Notice);
        Assert.Empty(scene.Platform.RestoresAsked);

        scene.Platform.HardwareSigningTool = tool;
        foreach (var words in new[] { RestoreKeyLogic.Refused, RestoreKeyLogic.Failed(255), RestoreKeyLogic.FolderChanged })
        {
            scene.Platform.RestoreFailure = new InvalidOperationException(words);
            StaWindowAdminScene.ClickAndWait(window.RestoreKeyButton);
            Assert.Equal(words, scene.Notice);
            Assert.Equal(string.Empty, window.RestoreKeyText.Text);
        }

        Assert.Equal(3, scene.Platform.RestoresAsked.Count);
        Assert.Empty(Found(window));
        Assert.Equal(string.Empty, window.HostSigners.Text);
    });
}
