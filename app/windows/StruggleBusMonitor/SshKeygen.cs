using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Security.AccessControl;
using System.Security.Principal;

namespace StruggleBusMonitor;

/// <summary>
/// Asks Windows' own <c>ssh-keygen</c> whether a signature verifies. It is started by its full
/// path under the Windows folder, never found through PATH, so a program of the same name placed
/// somewhere on PATH is never the one that answers.
/// </summary>
/// <summary>ssh-keygen did not produce a signature. The message is what the tool said.</summary>
internal sealed class SshSigningException(string toolSaid) : Exception(toolSaid);

internal static class SshKeygen
{
    public static string DefaultPath => Path.Combine(Environment.SystemDirectory, "OpenSSH", "ssh-keygen.exe");

    /// <summary>
    /// Runs <c>ssh-keygen -Y verify</c> on exactly <paramref name="message"/>, against one signer
    /// line. The three inputs are written to a new folder that is removed afterwards.
    /// </summary>
    public static async Task<SshVerdict> VerifyAsync(string tool, byte[] message, string signature, string signerLine, string principal, string purpose)
    {
        if (!File.Exists(tool)) return SshVerdict.NoTool;
        if (!UpdateTrust.IsMicrosoft(CatalogSignature.OfProgram(tool))) return SshVerdict.UntrustedTool;
        var folder = Directory.CreateTempSubdirectory("strugglebus-verify-").FullName;
        try
        {
            var signers = Path.Combine(folder, "allowed_signers");
            var signed = Path.Combine(folder, "signature.sig");
            var document = Path.Combine(folder, "document");
            await File.WriteAllTextAsync(signers, signerLine + "\n");
            await File.WriteAllTextAsync(signed, signature);
            await File.WriteAllBytesAsync(document, message);
            return await RunAsync(tool, ["-Y", "verify", "-f", signers, "-I", principal, "-n", purpose, "-s", signed], document) == 0
                ? SshVerdict.Good
                : SshVerdict.Bad;
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    /// <summary>
    /// The ssh-keygen used to ask a hardware key to sign: the first found, in OpenSSH's own
    /// folder under Program Files and then Windows' own, that is validly signed by Microsoft,
    /// in the file or through a Windows catalog. Never one found through PATH, and never one
    /// trusted for where it is. Null when there is none.
    /// </summary>
    public static string? SigningTool() => SigningTool(WindowsOwnTools, File.Exists, CatalogSignature.OfProgram);

    /// <summary>
    /// Windows' own ssh-keygen: OpenSSH's own folder under Program Files, then Windows' own. The
    /// only ones that sign, and the only ones that make a key: they pad a key's user id with
    /// random bytes, so a new key can never replace one already on the security key. Git for
    /// Windows' ssh-keygen and any other found on PATH are never used.
    /// </summary>
    public static IReadOnlyList<string> WindowsOwnTools =>
        [Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "OpenSSH", "ssh-keygen.exe"), DefaultPath];

    internal static string? SigningTool(IEnumerable<string> candidates, Func<string, bool> exists, Func<string, FileSignature> signatureOf) =>
        candidates.FirstOrDefault(path => exists(path) && UpdateTrust.IsMicrosoft(signatureOf(path)));

    /// <summary>
    /// Asks the hardware key to sign exactly <paramref name="document"/> for
    /// <paramref name="purpose"/>. The bytes go into a new folder of the user's own, the tool
    /// signs that file, and the folder is removed whatever happens. Returns the signature text.
    /// Throws <see cref="SshSigningException"/> with what the tool said when it does not sign,
    /// and <see cref="InvalidDataException"/> when the file it signed is no longer those bytes.
    /// </summary>
    public static async Task<string> SignAsync(string tool, string keyFile, string purpose, byte[] document, TimeSpan patience)
    {
        RequireSignablePurpose(purpose);
        var folder = Directory.CreateTempSubdirectory("strugglebus-sign-").FullName;
        try
        {
            var file = Path.Combine(folder, "fleet.toml");
            await File.WriteAllBytesAsync(file, document);
            var (exit, said) = await RunToEndAsync(tool, ["-Y", "sign", "-n", purpose, "-f", keyFile, file], patience);
            var signature = file + ".sig";
            if (exit != 0 || !File.Exists(signature)) throw new SshSigningException(said);
            if (!(await File.ReadAllBytesAsync(file)).AsSpan().SequenceEqual(document)) throw new InvalidDataException();
            return await File.ReadAllTextAsync(signature);
        }
        finally
        {
            Directory.Delete(folder, recursive: true);
        }
    }

    /// <summary>
    /// Makes a new signing key on the security key that is plugged in, in a console window of its
    /// own that the owner sees and types into: Windows asks for the PIN and a touch, and any
    /// question the tool asks is answered there, by the owner. The app starts it through the
    /// shell, which gives it no way to write to the tool's input, and only waits for it to exit.
    /// Not elevated: making a key goes through Windows' own security-key service, which any user
    /// may use, so the files are the owner's. The key and its file are named after a user id of
    /// its own (see <see cref="NewKeyLogic.UserId"/>), and a file of that name already in the
    /// folder is refused before the tool is started. See <see cref="NewKeyLogic.Arguments"/> and
    /// <see cref="NewKeyLogic.OutcomeOf"/>.
    /// </summary>
    public static Task<NewKeyResult> CreateKeyAsync(string tool, string folder, string name) =>
        CreateKeyAsync(tool, folder, name, WindowsOwnTools, RunInConsoleAsync);

    /// <summary>Only a tool at one of <paramref name="allowed"/> is ever started; any other is refused, in words, before anything starts.</summary>
    internal static Task<NewKeyResult> CreateKeyAsync(string tool, string folder, string name, IReadOnlyList<string> allowed, Func<ProcessStartInfo, Task<int?>> start)
    {
        if (!allowed.Contains(tool, StringComparer.OrdinalIgnoreCase)) throw new InvalidOperationException(NewKeyLogic.NotWindowsOwn);
        return CreateKeyAsync(folder, name, arguments => start(ConsoleStart(tool, arguments)));
    }

    internal static async Task<NewKeyResult> CreateKeyAsync(string folder, string name, Func<string[], Task<int?>> run, Func<string, string>? userIdOf = null)
    {
        if (NewKeyLogic.NameProblem(name) is { } problem) throw new InvalidOperationException(problem);
        var userId = (userIdOf ?? NewKeyLogic.UserId)(name);
        var keyFile = Path.Combine(folder, NewKeyLogic.FileName(userId));
        if (BothOrEither(keyFile, both: false)) return new(NewKeyOutcome.NameTaken, null, keyFile);
        Directory.CreateDirectory(folder);
        var exit = await run(NewKeyLogic.Arguments(userId, keyFile));
        return new(NewKeyLogic.OutcomeOf(exit, BothOrEither(keyFile, both: true), IsThisAppsKey(keyFile + ".pub")), exit, keyFile);
    }

    /// <summary>Whether the key file and its public file are both there, or either of them.</summary>
    private static bool BothOrEither(string keyFile, bool both) =>
        both ? File.Exists(keyFile) && File.Exists(keyFile + ".pub") : File.Exists(keyFile) || File.Exists(keyFile + ".pub");

    /// <summary>A hardware key's public file, made for this app's application.</summary>
    private static bool IsThisAppsKey(string publicFile) =>
        HardwareLineOrNull(publicFile) is not null && RestoreKeyLogic.ApplicationOf(File.ReadAllText(publicFile)) == NewKeyLogic.Application;

    /// <summary>
    /// How the tool is started to make a key: by full path, through the shell, so Windows gives it
    /// a console window of its own. Through the shell nothing can be redirected, so the app holds
    /// no handle on the tool's input or output. No verb: it is not elevated.
    /// </summary>
    internal static ProcessStartInfo ConsoleStart(string tool, IEnumerable<string> arguments)
    {
        var start = new ProcessStartInfo(tool) { UseShellExecute = true, WindowStyle = ProcessWindowStyle.Normal };
        foreach (var argument in arguments) start.ArgumentList.Add(argument);
        return start;
    }

    /// <summary>Starts the process and waits for the owner to finish with it. Null when Windows could not start it.</summary>
    internal static async Task<int?> RunInConsoleAsync(ProcessStartInfo start)
    {
        Process? process;
        try
        {
            process = Process.Start(start);
        }
        catch (Win32Exception)
        {
            return null;
        }

        if (process is null) return null;
        using (process)
        {
            await process.WaitForExitAsync();
            return process.ExitCode;
        }
    }

    /// <summary>The tool's version as its file says, for the Logs; the tool is not run to ask.</summary>
    public static string VersionOf(string tool)
    {
        if (!File.Exists(tool)) return NewKeyLogic.VersionText(null, null);
        var info = FileVersionInfo.GetVersionInfo(tool);
        return NewKeyLogic.VersionText(info.ProductVersion, info.FileVersion);
    }

    /// <summary>
    /// Reads back every resident key on the security key that is plugged in, and puts the ones
    /// this app made into <paramref name="sshFolder"/> under the app's own names. On Windows this
    /// needs administrator rights, so the tool is started elevated, in a console of its own where
    /// the operator types the PIN; the app never sees it. The tool writes into a new empty folder
    /// under <paramref name="workParent"/>, never into .ssh, and that folder is removed with
    /// whatever is left in it, whatever happens. Nothing in .ssh is ever overwritten. Throws
    /// <see cref="InvalidOperationException"/>, in words, when nothing could be read.
    /// </summary>
    public static Task<IReadOnlyList<RestoredKey>> RestoreKeysAsync(string tool, string sshFolder, string workParent) =>
        RestoreKeysAsync(sshFolder, workParent, folder => RunToExitAsync(ElevatedStart(tool, folder)));

    internal static async Task<IReadOnlyList<RestoredKey>> RestoreKeysAsync(string sshFolder, string workParent, Func<string, Task<int>> run)
    {
        var folder = NewOwnFolder(workParent);
        try
        {
            RequireUntouched(folder, empty: true);
            var exit = await RunOrRefused(run, folder, RestoreKeyLogic.Refused);
            if (exit != 0) throw new InvalidOperationException(RestoreKeyLogic.Failed(exit));
            // The folder is all the elevated tool may touch: it is checked again before anything in it is read.
            RequireUntouched(folder, empty: false);
            var others = DeleteOtherServices(folder);
            Directory.CreateDirectory(sshFolder);
            return [.. others, .. PublicFiles(folder).Select(publicFile => TakePair(publicFile, sshFolder))];
        }
        finally
        {
            DeleteTree(folder);
        }
    }

    /// <summary>
    /// Asks the security key that is plugged in whether it already holds a key this app made,
    /// before a new one is made: the same elevated <c>ssh-keygen -K</c> as a restore, into a new
    /// folder of the operator's own that is deleted with all in it, whatever happens. Nothing is
    /// copied anywhere. Throws <see cref="InvalidOperationException"/>, in words, when the key
    /// could not be asked.
    /// </summary>
    public static Task<bool> HoldsThisAppsKeyAsync(string tool, string workParent) =>
        HoldsThisAppsKeyAsync(workParent, folder => RunToExitAsync(ElevatedStart(tool, folder)));

    internal static async Task<bool> HoldsThisAppsKeyAsync(string workParent, Func<string, Task<int>> run)
    {
        var folder = NewOwnFolder(workParent);
        try
        {
            RequireUntouched(folder, empty: true);
            var exit = await RunOrRefused(run, folder, NewKeyLogic.CheckRefused);
            if (exit != 0) throw new InvalidOperationException(NewKeyLogic.CheckFailed(exit));
            RequireUntouched(folder, empty: false);
            return PublicFiles(folder).Any(IsThisAppsKey);
        }
        finally
        {
            DeleteTree(folder);
        }
    }

    /// <summary>
    /// Deletes the folder and all in it. A link is removed itself, never followed, so nothing it
    /// points at is touched; Directory.Delete's own recursion fails on a junction and would leave
    /// the folder behind.
    /// </summary>
    private static void DeleteTree(string folder)
    {
        foreach (var entry in Directory.EnumerateFileSystemEntries(folder))
        {
            var attributes = File.GetAttributes(entry);
            if (!attributes.HasFlag(FileAttributes.Directory)) File.Delete(entry);
            else if (attributes.HasFlag(FileAttributes.ReparsePoint)) Directory.Delete(entry);
            else DeleteTree(entry);
        }

        Directory.Delete(folder);
    }

    /// <summary>
    /// A folder made now with a random name, reached through no link, that only the operator,
    /// Windows itself and administrators may use, and that inherits nothing.
    /// </summary>
    private static string NewOwnFolder(string parent)
    {
        Directory.CreateDirectory(parent);
        if (UnderALink(parent)) throw new InvalidOperationException(RestoreKeyLogic.FolderUnderALink);
        var folder = new DirectoryInfo(Path.Combine(parent, "restore-" + Guid.NewGuid().ToString("N")));
        folder.Create(OwnOnly());
        return folder.FullName;
    }

    private static DirectorySecurity OwnOnly()
    {
        var security = new DirectorySecurity();
        security.SetOwner(CurrentUser());
        security.SetAccessRuleProtection(isProtected: true, preserveInheritance: false);
        foreach (var person in OwnPeople())
        {
            security.AddAccessRule(new FileSystemAccessRule(person, FileSystemRights.FullControl, InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
        }

        return security;
    }

    private static SecurityIdentifier CurrentUser()
    {
        using var me = WindowsIdentity.GetCurrent();
        return me.User!;
    }

    /// <summary>Who may use the folder: the same three as in a Windows profile. The elevated tool runs as an administrator.</summary>
    private static List<SecurityIdentifier> OwnPeople() =>
        [CurrentUser(), new(WellKnownSidType.LocalSystemSid, null), new(WellKnownSidType.BuiltinAdministratorsSid, null)];

    /// <summary>Nothing is read from a folder that was changed: a link in or above it, other permissions, or anything but plain files.</summary>
    private static void RequireUntouched(string folder, bool empty)
    {
        if (!Untouched(folder) || (empty && Directory.EnumerateFileSystemEntries(folder).Any())) throw new InvalidOperationException(RestoreKeyLogic.FolderChanged);
    }

    private static bool Untouched(string folder) =>
        !UnderALink(folder) && IsOwnOnly(new DirectoryInfo(folder).GetAccessControl()) && !Directory.EnumerateFileSystemEntries(folder).Any(IsLinkOrFolder);

    private static bool UnderALink(string path)
    {
        for (var folder = new DirectoryInfo(path); folder is not null; folder = folder.Parent)
        {
            if (folder.Attributes.HasFlag(FileAttributes.ReparsePoint)) return true;
        }

        return false;
    }

    private static bool IsOwnOnly(DirectorySecurity security) =>
        security.AreAccessRulesProtected && CurrentUser().Equals(security.GetOwner(typeof(SecurityIdentifier))) && OnlyOwnPeople(security);

    private static bool OnlyOwnPeople(DirectorySecurity security)
    {
        var people = OwnPeople();
        return security.GetAccessRules(includeExplicit: true, includeInherited: true, typeof(SecurityIdentifier))
            .Cast<FileSystemAccessRule>()
            .All(rule => IsOwnRule(rule, people));
    }

    /// <summary>An allowing rule of the folder's own, for one of its own people.</summary>
    private static bool IsOwnRule(FileSystemAccessRule rule, List<SecurityIdentifier> people) =>
        !rule.IsInherited && rule.AccessControlType == AccessControlType.Allow && rule.IdentityReference is SecurityIdentifier person && people.Contains(person);

    private static bool IsLinkOrFolder(string entry) => (File.GetAttributes(entry) & (FileAttributes.ReparsePoint | FileAttributes.Directory)) != 0;

    /// <summary>
    /// The tool writes every resident key on the security key, other services' too. Those do not
    /// belong on this disk, so they are deleted at once, unread; only how many is kept.
    /// </summary>
    private static List<RestoredKey> DeleteOtherServices(string folder)
    {
        var others = Directory.GetFiles(folder).Where(file => !Path.GetFileName(file).StartsWith(RestoreKeyLogic.ToolPrefix, StringComparison.Ordinal)).ToList();
        others.ForEach(File.Delete);
        return [.. others.Where(IsPublicFile).Select(file => new RestoredKey(Path.GetFileNameWithoutExtension(file), RestoreResult.NotThisApp))];
    }

    /// <summary>"*.pub" alone would also match ".pubx" on Windows, so the ending is checked again.</summary>
    private static IEnumerable<string> PublicFiles(string folder) =>
        Directory.GetFiles(folder, "*.pub").Where(IsPublicFile).Order(StringComparer.OrdinalIgnoreCase);

    private static bool IsPublicFile(string file) => file.EndsWith(".pub", StringComparison.Ordinal);

    private static string KeyFileOf(string publicFile) => publicFile[..^".pub".Length];

    /// <summary>Deals with one pair, then deletes the tool's copy of it at once, whatever became of it.</summary>
    private static RestoredKey TakePair(string publicFile, string sshFolder)
    {
        try
        {
            return RestorePair(publicFile, sshFolder);
        }
        finally
        {
            File.Delete(publicFile);
            File.Delete(KeyFileOf(publicFile));
        }
    }

    /// <summary>The tool's exit code; Windows giving it no administrator rights, refused or not allowed, is said in words.</summary>
    private static async Task<int> RunOrRefused(Func<string, Task<int>> run, string folder, string refusedText)
    {
        try
        {
            return await run(folder);
        }
        catch (Win32Exception refused) when (RestoreKeyLogic.NotElevated(refused.NativeErrorCode))
        {
            throw new InvalidOperationException(refusedText);
        }
    }

    /// <summary>
    /// How the tool is started to read keys back: by full path, elevated through Windows' own
    /// permission prompt, in a visible console for the PIN, with the new folder as its working
    /// directory. Never through a shell and never through PATH.
    /// </summary>
    internal static ProcessStartInfo ElevatedStart(string tool, string folder) => new(tool, RestoreKeyLogic.Arguments)
    {
        UseShellExecute = true,
        Verb = "runas",
        WorkingDirectory = folder
    };

    /// <summary>Starts the process and waits for it. An elevated console cannot be read or stopped from here; the operator closes it.</summary>
    internal static async Task<int> RunToExitAsync(ProcessStartInfo start)
    {
        using var process = Process.Start(start)!;
        await process.WaitForExitAsync();
        return process.ExitCode;
    }

    /// <summary>Copies one of this app's pairs into .ssh, when it passes every check and its name is free.</summary>
    private static RestoredKey RestorePair(string publicFile, string sshFolder)
    {
        var written = Path.GetFileNameWithoutExtension(publicFile)[RestoreKeyLogic.ToolPrefix.Length..];
        if (RestoreKeyLogic.NameFrom(written) is not { } named) return new(written, RestoreResult.BadName);
        return PairProblem(publicFile) is { } problem ? new(named.Name, problem) : PlacePair(named, publicFile, sshFolder);
    }

    /// <summary>The worked-out name is checked like any other: a different key already under it is never overwritten.</summary>
    private static RestoredKey PlacePair(ToolName named, string publicFile, string sshFolder)
    {
        var keyFile = Path.Combine(sshFolder, NewKeyLogic.FileName(named.Name));
        if (File.Exists(keyFile) || File.Exists(keyFile + ".pub"))
        {
            return new(named.Name, HardwareLineOrNull(keyFile + ".pub") == HardwareLineOrNull(publicFile) ? RestoreResult.AlreadyHere : RestoreResult.NameTaken, named.OwnName);
        }

        return new(named.Name, CopyIn(publicFile, keyFile), named.OwnName);
    }

    /// <summary>Why one of this app's pairs, its name a good one, is not restored, or null when it can be.</summary>
    private static RestoreResult? PairProblem(string publicFile)
    {
        if (HardwareLineOrNull(publicFile) is null) return RestoreResult.NotAHardwareKey;
        // A file name could be another application's that ends in "_<name>"; the key itself says which it is.
        if (RestoreKeyLogic.ApplicationOf(File.ReadAllText(publicFile)) != NewKeyLogic.Application) return RestoreResult.NotThisApp;
        return File.Exists(KeyFileOf(publicFile)) ? null : RestoreResult.NoKeyFile;
    }

    /// <summary>
    /// New files, written by the app: they take .ssh's own permissions and are the operator's,
    /// where moved ones would keep what the elevated tool gave them. CreateNew, so a name taken
    /// since the check fails rather than overwrites.
    /// </summary>
    private static RestoreResult CopyIn(string publicFile, string keyFile)
    {
        byte[] handle, publicKey;
        try
        {
            handle = File.ReadAllBytes(KeyFileOf(publicFile));
            publicKey = File.ReadAllBytes(publicFile);
        }
        catch (UnauthorizedAccessException)
        {
            return RestoreResult.Unreadable;
        }

        WriteNew(keyFile, handle);
        WriteNew(keyFile + ".pub", publicKey);
        return RestoreResult.Restored;
    }

    private static void WriteNew(string path, byte[] bytes)
    {
        using var file = new FileStream(path, FileMode.CreateNew, FileAccess.Write);
        file.Write(bytes);
    }

    /// <summary>The signer line for a hardware key's public file, or null when there is no such file or it is not one.</summary>
    private static string? HardwareLineOrNull(string publicFile)
    {
        if (!File.Exists(publicFile) || new FileInfo(publicFile).Length > SshSignature.MaxLength) return null;
        try
        {
            return SiteSignersLogic.LineFor(File.ReadAllText(publicFile));
        }
        catch (InvalidOperationException)
        {
            return null;
        }
    }

    /// <summary>
    /// The only namespaces this app may ever ask a hardware key to sign for: the site's own fleet
    /// and commands to its hosts. The same keys sign software releases under other namespaces, and
    /// this is the lowest place a signature can be asked for, so the refusal lives here: no screen
    /// built later can turn the app into a release signer by passing something else.
    /// </summary>
    public static readonly IReadOnlyList<string> SignablePurposes = ["strugglebus-fleet", "strugglebus-tools", "strugglebus-host-command"];

    internal static void RequireSignablePurpose(string purpose)
    {
        if (!SignablePurposes.Contains(purpose, StringComparer.Ordinal))
        {
            throw new InvalidOperationException($"This app never asks a hardware key to sign for \"{purpose}\". It signs only the site's fleet, its tool list and commands to its hosts.");
        }
    }

    /// <summary>Runs the tool with no input and no window, and returns its exit code and what it wrote. A tool that outlasts <paramref name="patience"/> is stopped.</summary>
    private static async Task<(int Exit, string Said)> RunToEndAsync(string tool, string[] arguments, TimeSpan patience)
    {
        var start = new ProcessStartInfo(tool)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true
        };
        foreach (var argument in arguments) start.ArgumentList.Add(argument);
        using var process = Process.Start(start) ?? throw new SshSigningException("ssh-keygen could not be started.");
        process.StandardInput.Close();
        var output = process.StandardOutput.ReadToEndAsync();
        var errors = process.StandardError.ReadToEndAsync();
        using var limit = new CancellationTokenSource(patience);
        try
        {
            await process.WaitForExitAsync(limit.Token);
        }
        catch (OperationCanceledException)
        {
            process.Kill(entireProcessTree: true);
            throw new SshSigningException("It waited too long for the key and was stopped.");
        }

        return (process.ExitCode, (await errors + await output).Trim());
    }

    /// <summary>Runs the tool with the file's bytes as its input and returns its exit code.</summary>
    private static async Task<int> RunAsync(string tool, string[] arguments, string inputFile)
    {
        var start = new ProcessStartInfo(tool)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true
        };
        foreach (var argument in arguments) start.ArgumentList.Add(argument);
        using var process = Process.Start(start) ?? throw new InvalidOperationException("ssh-keygen could not be started.");
        var output = process.StandardOutput.ReadToEndAsync();
        var errors = process.StandardError.ReadToEndAsync();
        await using (var input = File.OpenRead(inputFile))
        {
            await input.CopyToAsync(process.StandardInput.BaseStream);
        }
        process.StandardInput.Close();
        await Task.WhenAll(output, errors, process.WaitForExitAsync());
        return process.ExitCode;
    }
}
