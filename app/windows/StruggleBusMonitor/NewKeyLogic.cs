using System.Security.Cryptography;
using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>What one attempt to set up a key came to.</summary>
internal enum NewKeyOutcome
{
    /// <summary>The key was made: both files are there and the public one is this app's kind.</summary>
    Made,

    /// <summary>A file of that name is already in .ssh; ssh-keygen was not started.</summary>
    NameTaken,

    /// <summary>Windows could not start ssh-keygen.</summary>
    NotStarted,

    /// <summary>The console was closed, or ssh-keygen stopped with Ctrl+C.</summary>
    Closed,

    /// <summary>ssh-keygen ended with an error, the answer n to its overwrite question included.</summary>
    Failed,

    /// <summary>ssh-keygen said it succeeded, but its public file is not a hardware key made for this app.</summary>
    WrongKind
}

/// <summary>One attempt: its outcome, ssh-keygen's exit code (null when it was never started) and the key file it was asked for.</summary>
internal sealed record NewKeyResult(NewKeyOutcome Outcome, int? ExitCode, string KeyFile)
{
    public string PublicFile => KeyFile + ".pub";

    public string FileName => System.IO.Path.GetFileName(KeyFile);
}

/// <summary>
/// Setting up a new signing key on a hardware security key, from the app. The key is made by
/// Windows' own ssh-keygen; the private half never leaves the security key, and the app never
/// sees its PIN. A key made here is trusted by nothing until it is added as a site signer, which
/// takes the same question and Windows Hello as any other key.
/// </summary>
internal static partial class NewKeyLogic
{
    /// <summary>The same as the project's existing keys, so every site key is one kind and hosts treat them alike.</summary>
    public const string Application = "ssh:strugglebus-signing";

    public const string FilePrefix = "id_ed25519_sk_strugglebus_";

    public const string NameNeeded =
        "Give the key a short name first, for example A, spare or desk: 1 to 24 letters, digits or hyphens, starting with a letter or digit. It becomes part of the key's file name.";

    public const string NoTool =
        "This PC has no ssh-keygen signed by Microsoft that can talk to a hardware key. Install the Windows OpenSSH Client (Settings, System, Optional features), then try again.";

    /// <summary>
    /// What to do when ssh-keygen asks "Overwrite key in token (y/n)?". Windows' own OpenSSH asks
    /// it for every new key. The app never answers it; every key gets a user id of its own (see
    /// <see cref="UserId"/>), and Windows' own ssh-keygen pads it with random bytes, so y makes a
    /// new key and cannot replace one.
    /// </summary>
    public const string OverwriteQuestion =
        "Windows' own OpenSSH asks 'Overwrite key in token?' every time, even when there's nothing to overwrite. " +
        "This app gives every key its own id, so answering y here makes a new key and cannot replace one. " +
        "But if this security key already holds your StruggleBus key, don't make a new one: use Restore.";

    /// <summary>What happens when the button is pressed, shown on the page before anything starts.</summary>
    public const string Steps =
        "Plug the YubiKey in, give the key a short name, and press the button. Then:\n" +
        "1. First the app asks the security key whether it already holds a StruggleBus key. Windows asks for administrator rights, then a black window asks for the key's PIN.\n" +
        "2. A console window (a black window) opens: Windows' own ssh-keygen, which makes the key.\n" +
        "3. Windows asks for the security key's PIN. Type it where Windows asks; the app never sees it.\n" +
        "4. Touch the key when it flashes.\n" +
        "5. " + OverwriteQuestion + "\n" +
        "The secret half is made on the YubiKey and never leaves it.";

    /// <summary>Shown while the security key is asked whether it already holds one of this app's keys.</summary>
    public const string CheckWaitText =
        "First the app asks the security key whether it already holds a StruggleBus key. Allow Windows' permission prompt, then enter the PIN in the black window. " +
        "Nothing is copied from the key by this check.";

    /// <summary>The page leads with this when the security key already holds one of this app's keys.</summary>
    public static readonly string AlreadyHasKey =
        "This security key already has a StruggleBus key: restore it. Press " + SiteSignersLogic.RestoreButton + " instead of making a new one.";

    /// <summary>The security key could not be asked; why comes after.</summary>
    public const string NotChecked = "The app could not ask the security key whether it already holds a StruggleBus key.";

    /// <summary>
    /// What the page leads with after the security key was asked: null when it holds none of this
    /// app's keys, and a new one is made straight away. Otherwise a new key needs
    /// <see cref="MakeAnyway"/> as well.
    /// </summary>
    public static string? BeforeMaking(bool holdsOne) => holdsOne ? AlreadyHasKey : null;

    public static string CouldNotCheck(string why) => NotChecked + " " + why;

    public const string CheckRefused =
        "Windows did not give administrator rights, so the security key was not asked. Checking needs administrator rights on this PC.";

    public static string CheckFailed(int exitCode) =>
        $"ssh-keygen stopped with code {Code(exitCode)}: the PIN prompt was cancelled or timed out, the PIN was wrong, or the security key has no PIN yet.";

    /// <summary>
    /// The second confirmation, asked when the security key holds one of this app's keys or could
    /// not be asked. No is the safe answer.
    /// </summary>
    public static readonly string MakeAnyway =
        "Make a new key anyway?\n\n" +
        "Do this only for a security key that holds no StruggleBus key yet. If it already holds your key, choose No and press " + SiteSignersLogic.RestoreButton + ": " +
        "a new key is a new signer, and hosts trust only the keys they were given.\n\n" +
        "The new key gets an id of its own, so it cannot replace a key already on the security key.";

    /// <summary>Keys are made only with Windows' own ssh-keygen, never one found on PATH or Git for Windows'.</summary>
    public const string NotWindowsOwn =
        "No key was made: the app makes keys only with Windows' own ssh-keygen, in Program Files\\OpenSSH or Windows\\System32\\OpenSSH, never one found on PATH or Git for Windows'. " +
        "Install the Windows OpenSSH Client (Settings, System, Optional features), then try again.";

    /// <summary>Shown while the console is open. Windows decides how long it waits, so no countdown is shown.</summary>
    public const string WaitText =
        "Waiting for the console window: enter the PIN there and touch the key. If you cannot see it, look behind this window. " +
        "Windows gives up after a short while if nothing happens; then press the button again.";

    public const string Caption = "Set up a new hardware key";

    /// <summary>Asked when Windows lists no security key plugged in. Windows may still find one the check cannot see, so the owner may carry on.</summary>
    public const string NoKeyFound =
        "No security key was found plugged into this PC.\n\nPlug the YubiKey in now, then choose Yes to carry on. Choose No to stop; nothing has been started.";

    /// <summary>The console was closed, or ssh-keygen was stopped with Ctrl+C: Windows ends it with this code.</summary>
    public const int ConsoleClosed = unchecked((int)0xC000013A);

    public const string Closed = "No key was made: the console was closed or the answer was no.";

    public const string NotStarted =
        "No key was made: ssh-keygen could not be started. Check that the Windows OpenSSH Client is installed (Settings, System, Optional features), then try again.";

    [GeneratedRegex(@"\A[A-Za-z0-9][A-Za-z0-9-]{0,23}\z")]
    private static partial Regex Name();

    /// <summary>Why this name cannot be used, or null when it can.</summary>
    public static string? NameProblem(string name) => Name().IsMatch(name) ? null : NameNeeded;

    /// <summary>
    /// The user id a new key is made under: the name, a hyphen and six random lower-case hex
    /// characters. A resident key is found on the security key by its application and user id,
    /// so with an id no earlier key has, ssh-keygen has nothing to replace. The application stays
    /// <see cref="Application"/>, so Restore finds old and new keys alike. At most 31 characters:
    /// ssh-keygen keeps the id in 32 bytes, ending in a zero.
    /// </summary>
    public static string UserId(string name) =>
        NameProblem(name) is { } problem ? throw new InvalidOperationException(problem) : name + "-" + RandomNumberGenerator.GetHexString(UserIdSuffix, lowercase: true);

    private const int UserIdSuffix = 6;

    [GeneratedRegex(@"\A[A-Za-z0-9][A-Za-z0-9-]{0,23}-[0-9a-f]{6}\z")]
    private static partial Regex UserIdShape();

    /// <summary>Whether this is a user id <see cref="UserId"/> could have given.</summary>
    public static bool IsUserId(string text) => UserIdShape().IsMatch(text);

    public static string FileName(string name) => FilePrefix + name;

    /// <summary>The short name the operator gave a key, read back from its file's name; any other file is called by its own name.</summary>
    public static string NameOf(string keyFile)
    {
        var file = System.IO.Path.GetFileName(keyFile);
        return file.StartsWith(FilePrefix, StringComparison.OrdinalIgnoreCase) && file.Length > FilePrefix.Length ? file[FilePrefix.Length..] : file;
    }

    /// <summary>
    /// What ssh-keygen is asked: a key on the security key, kept on it (resident) so its file can
    /// be recovered from the key, needing the PIN as well as a touch for every signature, and no
    /// passphrase on the file, which is only a handle. <paramref name="userId"/> is the key's own,
    /// from <see cref="UserId"/>.
    /// </summary>
    public static string[] Arguments(string userId, string keyFile) =>
    [
        "-t", "ed25519-sk",
        "-O", "resident",
        "-O", "verify-required",
        "-O", "application=" + Application,
        "-O", "user=" + userId,
        "-N", string.Empty,
        "-C", "strugglebus-" + userId,
        "-f", keyFile
    ];

    public static string Exists(string fileName) =>
        $"A key file named {fileName} is already in your .ssh folder, and the app never overwrites a key. Choose another name; if that file is the key you mean, add it from the list instead.";

    /// <summary>ssh-keygen ended with an error. The app does not read the console, so it points there.</summary>
    public static string Failed(int? exitCode) =>
        $"No key was made. The console showed why (ssh-keygen stopped with code {Code(exitCode)}); the usual causes are: the PIN prompt was cancelled or timed out, " +
        "the PIN was wrong, the security key has no PIN yet (set one in Windows Settings, Accounts, Sign-in options, Security key), " +
        "or the console asked \"Overwrite key in token (y/n)?\" and the answer was n.";

    public static string WrongKind(string fileName) =>
        $"No key was added: ssh-keygen finished, but {fileName}.pub in your .ssh folder is not a hardware key made for this app, so the app did not use it.";

    public static string Made(string name, string fingerprint) => $"The key {name} was made. Fingerprint: {fingerprint}";

    /// <summary>
    /// What one run of ssh-keygen came to, from its exit code and what is on disk. A key counts as
    /// made only when the tool said so, both files are there and the public one is this app's kind.
    /// The answer n to the overwrite question ends the tool like any other error, so it cannot be
    /// told apart from one.
    /// </summary>
    public static NewKeyOutcome OutcomeOf(int? exitCode, bool bothFiles, bool expectedKind) => exitCode switch
    {
        null => NewKeyOutcome.NotStarted,
        ConsoleClosed => NewKeyOutcome.Closed,
        0 => Finished(bothFiles, expectedKind),
        _ => NewKeyOutcome.Failed
    };

    /// <summary>ssh-keygen said it succeeded: what it left decides.</summary>
    private static NewKeyOutcome Finished(bool bothFiles, bool expectedKind) =>
        !bothFiles ? NewKeyOutcome.Failed : expectedKind ? NewKeyOutcome.Made : NewKeyOutcome.WrongKind;

    /// <summary>The one sentence for a run that made no key.</summary>
    public static string Sentence(NewKeyResult result) => result.Outcome switch
    {
        NewKeyOutcome.NameTaken => Exists(result.FileName),
        NewKeyOutcome.NotStarted => NotStarted,
        NewKeyOutcome.Closed => Closed,
        NewKeyOutcome.WrongKind => WrongKind(result.FileName),
        _ => Failed(result.ExitCode)
    };

    /// <summary>The Logs line written before anything starts. The name is not a secret; the PIN never reaches the app.</summary>
    public static ConnectionEvent Started(DateTimeOffset at, string name, string tool, string version) =>
        new(at, "Ok", $"Key setup started for \"{name}\": {tool}, version {version}.");

    /// <summary>The Logs line for how it ended: the exit code and the outcome, never what the console showed.</summary>
    public static ConnectionEvent Ended(DateTimeOffset at, string name, NewKeyResult result) =>
        new(at, Tone(result.Outcome), $"Key setup for \"{name}\" ended, exit code {Code(result.ExitCode)}: {LogWords(result.Outcome)}.");

    /// <summary>The Logs line when something other than ssh-keygen stopped the setup.</summary>
    public static ConnectionEvent Broke(DateTimeOffset at, string name) =>
        new(at, "Bad", $"Key setup for \"{name}\" stopped with an error in the app; the notice said why.");

    private static string LogWords(NewKeyOutcome outcome) => outcome switch
    {
        NewKeyOutcome.Made => "the key was made",
        NewKeyOutcome.NameTaken => "refused before ssh-keygen was started, a key file of that name is already in .ssh",
        NewKeyOutcome.NotStarted => "ssh-keygen could not be started",
        NewKeyOutcome.Closed => "the console was closed or the answer was no",
        NewKeyOutcome.WrongKind => "ssh-keygen finished, but its file is not a hardware key made for this app",
        _ => "ssh-keygen ended with an error"
    };

    private static string Tone(NewKeyOutcome outcome) => outcome switch
    {
        NewKeyOutcome.Made => "Ok",
        NewKeyOutcome.NameTaken or NewKeyOutcome.Closed => "Warn",
        _ => "Bad"
    };

    /// <summary>An exit code as Windows shows it: small ones in decimal, Windows' own status codes in hex.</summary>
    public static string Code(int? exitCode) => exitCode switch
    {
        null => "none",
        < 0 => $"0x{exitCode:X8}",
        _ => exitCode.Value.ToString(System.Globalization.CultureInfo.InvariantCulture)
    };

    /// <summary>The tool's version as its file says, for the Logs.</summary>
    public static string VersionText(string? product, string? file) =>
        (string.IsNullOrWhiteSpace(product), string.IsNullOrWhiteSpace(file)) switch
        {
            (false, false) => $"{product} ({file})",
            (false, true) => product!,
            (true, false) => file!,
            _ => "unknown"
        };

    /// <summary>The fingerprint of a hardware key's public file, as the list of signers shows it.</summary>
    public static string FingerprintOf(string publicFileText) =>
        FleetPublishLogic.Signers(SiteSignersLogic.LineFor(publicFileText))[0].Fingerprint;

    /// <summary>
    /// The question for a key the app has just made. There is nothing to compare a new key's
    /// fingerprint with, so the operator is asked to record it: the comparison happens later,
    /// against what each host reports it trusts.
    /// </summary>
    public static string Review(SiteSigner signer, string fileName) =>
        $"A new key was made on your security key.\n\nFingerprint:  {signer.Fingerprint}\nFile:         {fileName}  (in your .ssh folder)\n\n" +
        "Write the fingerprint down or photograph it now. It is how you will recognise this key later, on this screen and in what each host says it trusts.\n\n" +
        "Add it as a site signer? A site signer can sign the fleet: it decides which agents may task every worker host. " +
        "New hosts are told to trust it. Hosts already installed trust only the keys pinned on them, and are not changed by this.\n\n" +
        "If you say no, the key stays on the security key and is listed under the keys found on this PC.";
}
