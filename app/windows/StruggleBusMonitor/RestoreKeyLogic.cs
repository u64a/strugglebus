namespace StruggleBusMonitor;

/// <summary>What became of one key read back from the security key.</summary>
internal enum RestoreResult
{
    /// <summary>Its pair is now in .ssh under the app's own name.</summary>
    Restored,

    /// <summary>The same key's file is already in .ssh under that name; nothing was touched.</summary>
    AlreadyHere,

    /// <summary>A file of that name is in .ssh and is not this key, or cannot be shown to be; nothing was touched.</summary>
    NameTaken,

    /// <summary>A resident key made for something else than this app; left on the security key.</summary>
    NotThisApp,

    /// <summary>This app's application, but a user name the app would never have given; left alone.</summary>
    BadName,

    /// <summary>Its public file is not a hardware key's; left alone.</summary>
    NotAHardwareKey,

    /// <summary>The tool wrote a public file with no key file beside it.</summary>
    NoKeyFile,

    /// <summary>The elevated tool wrote a file this Windows account may not read.</summary>
    Unreadable
}

/// <summary>
/// One key from the security key: its short name (or, when it is not the app's, the file the tool
/// wrote) and what happened to it. <paramref name="OwnName"/> is false for a key the security key
/// holds no name for, which the app named itself.
/// </summary>
internal sealed record RestoredKey(string Name, RestoreResult Result, bool OwnName = true);

/// <summary>The name the app gives a key it reads back, and whether that name was the key's own.</summary>
internal sealed record ToolName(string Name, bool OwnName);

/// <summary>
/// Restoring a hardware key's file from the security key itself. The app makes its keys resident,
/// so the security key holds a copy of the small handle file the app needs to ask it to sign.
/// Reading it back trusts nothing: a restored key is listed like any key found in .ssh, and only
/// <b>Add this key</b>, with its fingerprint and Windows Hello, makes it a site signer.
/// </summary>
internal static class RestoreKeyLogic
{
    /// <summary>
    /// What ssh-keygen is asked: download every resident key (it writes them to its working
    /// directory, which is always a new empty folder), and put no passphrase on the files, which
    /// are only handles, so it never waits for one. One string, because an elevated start goes
    /// through the shell's own launcher, which takes the arguments as a command line.
    /// </summary>
    public const string Arguments = "-K -N \"\"";

    /// <summary>
    /// The name ssh-keygen gives a key the app made: "id_", the key type, "_rk", then the
    /// application without "ssh:" and the user, each after an underscore.
    /// </summary>
    public static readonly string ToolPrefix = "id_ed25519_sk_rk_" + NewKeyLogic.Application["ssh:".Length..] + "_";

    /// <summary>
    /// A resident key's user id is 32 bytes. Windows' ssh-keygen fills them with random bytes, then
    /// writes the user name and a zero byte over the start. When it restores the key it drops the
    /// zero bytes at the end of the id and names the file after the rest in hex, lower case,
    /// always: 64 characters, or fewer when the id happens to end in zeros.
    /// </summary>
    private const int IdLength = 32;

    /// <summary>The longest name <see cref="NewKeyLogic.NameProblem"/> accepts; hex no longer than this may be a name typed as text.</summary>
    private const int LongestName = 24;

    /// <summary>What a key with no name of its own is called: this, then the first eight hex characters of its id.</summary>
    public const string UnnamedPrefix = "key-";

    /// <summary>
    /// The name to give a key, worked out from the part of the tool's file name after
    /// <see cref="ToolPrefix"/>, or null when it is not one the app would give. An id in the
    /// tool's hex, with the zero bytes it dropped put back at the end, holds the name up to its
    /// first zero byte; when that is not a name the app accepts, the key has none of its own and
    /// is called <see cref="UnnamedPrefix"/> and the start of its id. Anything else is the name as
    /// text, which must be one the app accepts.
    /// </summary>
    public static ToolName? NameFrom(string written)
    {
        if (!IsId(written)) return Named(written) ? new(written, OwnName: true) : null;
        var text = TextBeforeZero(IdOf(written));
        return text is not null && Named(text) ? new(text, OwnName: true) : new(UnnamedPrefix + written[..8], OwnName: false);
    }

    /// <summary>A name the app accepts, or a user id it gives a new key: a name, a hyphen and six hex characters.</summary>
    private static bool Named(string text) => NewKeyLogic.NameProblem(text) is null || NewKeyLogic.IsUserId(text);

    /// <summary>
    /// Whole bytes of lower-case hex, longer than any name and no longer than an id. The tool
    /// writes hex in lower case only, so upper case is not its id and is read as text (which no
    /// name that long passes). Hex no longer than a name stays the name as text: a key may really
    /// be called cafe.
    /// </summary>
    private static bool IsId(string written) =>
        written.Length is > LongestName and <= IdLength * 2 && written.Length % 2 == 0 && written.All(char.IsAsciiHexDigitLower);

    /// <summary>The 32 bytes of the id: the hex, then the zero bytes the tool dropped from the end.</summary>
    private static byte[] IdOf(string written)
    {
        var id = new byte[IdLength];
        Convert.FromHexString(written).CopyTo(id, 0);
        return id;
    }

    /// <summary>The bytes before the first zero, as text; null when there is no zero, as then no name ends anywhere.</summary>
    private static string? TextBeforeZero(byte[] id)
    {
        var zero = Array.IndexOf(id, (byte)0);
        // Latin-1 maps each byte to one character, so a byte outside ASCII can never pass the name rule.
        return zero < 0 ? null : System.Text.Encoding.Latin1.GetString(id, 0, zero);
    }

    /// <summary>The Windows error for "the operator said no to the permission prompt".</summary>
    public const int PromptRefused = 1223;

    /// <summary>The Windows error when elevation is denied outright, as for an account that may not ask for it.</summary>
    public const int AccessDenied = 5;

    /// <summary>Whether a failure to start the tool means Windows gave it no administrator rights.</summary>
    public static bool NotElevated(int windowsError) => windowsError is PromptRefused or AccessDenied;

    public const string NeedsAdministrator =
        "Restoring needs administrator rights on this PC. Ask whoever manages it, or sign from a PC where you have them.";

    public const string WaitText =
        "Windows is asking for permission now: reading keys back from a security key needs administrator rights. " +
        "Then a black window asks for the security key's PIN; typing it shows nothing, which is normal. Touch the key if it flashes. " +
        "This app never sees the PIN. If nothing appears, look behind this window.";

    public const string NoTool =
        "This PC has no ssh-keygen signed by Microsoft that can talk to a hardware key, so nothing could be read from it. Install the Windows OpenSSH Client (Settings, System, Optional features), then try again.";

    public const string Refused =
        "Nothing was changed: Windows did not give administrator rights, so the security key was not read. " + NeedsAdministrator +
        " If you are an administrator here, press the button again and choose Yes.";

    /// <summary>The tool's console closes when it stops, and the app cannot read an elevated console, so its exit code is all there is.</summary>
    public static string Failed(int exitCode) =>
        $"No key file was restored: ssh-keygen stopped with code {exitCode}. " +
        "The usual causes: the PIN was wrong, the black window was closed or timed out, or no security key is plugged in. Plug the key in and try again.";

    public const string FolderUnderALink =
        "Nothing was restored, and ssh-keygen was not started: the app's own folder in your profile is reached through a link (a junction or symbolic link), so it is not a safe place for key files. Ask whoever looks after this PC.";

    public const string FolderChanged =
        "Nothing was restored: the folder the app made for ssh-keygen was changed by something other than ssh-keygen (a link, a folder, or other permissions), so nothing in it was trusted. It has been deleted. Try again; if this happens again, ask whoever looks after this PC.";

    /// <summary>
    /// The application a hardware key's public file was made for. The key in the file is three
    /// length-prefixed fields: the type, the key, then the application. Null when it is not that.
    /// </summary>
    public static string? ApplicationOf(string publicKeyFile)
    {
        var parts = publicKeyFile.Trim().Split(' ');
        try
        {
            return parts.Length < 2 ? null : ThirdField(Convert.FromBase64String(parts[1]));
        }
        catch (FormatException)
        {
            return null;
        }
    }

    private static string? ThirdField(ReadOnlySpan<byte> blob)
    {
        for (var field = 0; blob.Length >= 4; field++)
        {
            var length = System.Buffers.Binary.BinaryPrimitives.ReadUInt32BigEndian(blob);
            if (length > blob.Length - 4) return null;
            if (field == 2) return length == blob.Length - 4 ? System.Text.Encoding.UTF8.GetString(blob[4..]) : null;
            blob = blob[(4 + (int)length)..];
        }

        return null;
    }

    /// <summary>In plain words, what the restore did, one sentence for each kind of outcome there was.</summary>
    public static string Summary(IReadOnlyList<RestoredKey> keys)
    {
        var lines = Sentences(keys).Where(line => line.Length > 0).ToList();
        // Another program's keys are no answer to "where is my key", so they never stand alone.
        if (keys.All(key => key.Result == RestoreResult.NotThisApp)) lines.Insert(0, NothingFound);
        return string.Join("\n", lines);
    }

    public const string NothingFound =
        "The security key holds no key made by this app, so no file was restored. If you made the key with this app, check that this is the same security key.";

    private static string[] Sentences(IReadOnlyList<RestoredKey> keys) =>
    [
        Sentence(keys, RestoreResult.Restored, names => $"Restored {Keys(Count(keys, RestoreResult.Restored))}: {names}. A key that is not yet a site signer is listed under Keys you already have, and signs nothing until you add it with Add this key."),
        Sentence([.. keys.Where(key => !key.OwnName)], RestoreResult.Restored, names => $"Made without a name, so this app named the file after the start of the key's id: {names}. To tell which key that is, use its fingerprint, shown in the list."),
        Sentence(keys, RestoreResult.AlreadyHere, names => $"Already here: {names}. The same key's file is already in your .ssh folder, so nothing was changed."),
        Sentence(keys, RestoreResult.NameTaken, names => $"A different key has this name: {names}. A file of that name in your .ssh folder is not this key, so it was left alone and this key was not restored. Move or rename that file, then try again."),
        Others(Count(keys, RestoreResult.NotThisApp)),
        Sentence(keys, RestoreResult.BadName, names => $"Not restored, a name this app would not give a key: {names}."),
        Sentence(keys, RestoreResult.NotAHardwareKey, names => $"Not restored, not a hardware key: {names}."),
        Sentence(keys, RestoreResult.NoKeyFile, names => $"Not restored, ssh-keygen wrote no key file: {names}."),
        Sentence(keys, RestoreResult.Unreadable, names => $"Not restored, ssh-keygen wrote a file this Windows account cannot read: {names}. This can happen when another administrator approved the permission prompt; sign in as that administrator to restore it.")
    ];

    /// <summary>Other services' keys are counted, never named: what they are is none of this app's business.</summary>
    private static string Others(int count) => count switch
    {
        0 => string.Empty,
        1 => "Left on the security key: 1 key not made by this app. ssh-keygen copied its file out too; it was deleted at once.",
        _ => $"Left on the security key: {count} keys not made by this app. ssh-keygen copied their files out too; they were deleted at once."
    };

    private static int Count(IReadOnlyList<RestoredKey> keys, RestoreResult result) => keys.Count(key => key.Result == result);

    private static string Sentence(IReadOnlyList<RestoredKey> keys, RestoreResult result, Func<string, string> words)
    {
        var names = keys.Where(key => key.Result == result).Select(key => key.Name).ToList();
        return names.Count == 0 ? string.Empty : words(string.Join(", ", names));
    }

    private static string Keys(int count) => count == 1 ? "1 key" : $"{count} keys";

    /// <summary>
    /// For each key whose file is now in .ssh, restored or already there, whether it is one of the
    /// site's signers, matched by the key in its public file. A key whose public file is not found
    /// among <paramref name="publicFiles"/> is not mentioned.
    /// </summary>
    public static string Trusted(IReadOnlyList<RestoredKey> keys, IEnumerable<(string Path, string Text)> publicFiles, IReadOnlyList<SiteSigner> held)
    {
        var signers = held.Select(signer => signer.KeyBase64).ToHashSet();
        var keyOf = publicFiles
            .Select(file => (Name: System.IO.Path.GetFileName(file.Path), Key: KeyIn(file.Text)))
            .Where(file => file.Key is not null)
            .GroupBy(file => file.Name, StringComparer.OrdinalIgnoreCase)
            .ToDictionary(group => group.Key, group => group.First().Key!, StringComparer.OrdinalIgnoreCase);
        return string.Join("\n", keys
            .Where(key => key.Result is RestoreResult.Restored or RestoreResult.AlreadyHere)
            .Where(key => keyOf.ContainsKey(NewKeyLogic.FileName(key.Name) + ".pub"))
            .Select(key => signers.Contains(keyOf[NewKeyLogic.FileName(key.Name) + ".pub"]) ? IsASigner(key.Name) : NotASigner(key.Name)));
    }

    /// <summary>Said beside Restore: the key is safe on the security key, but this PC shows what is signed.</summary>
    public const string SignFromATrustedPc =
        "Your key stays safe on the security key, but this PC shows you what you're signing, so sign releases from a PC you trust.";

    public static string IsASigner(string name) => $"This is your key {name}, already trusted by this site.";

    public static string NotASigner(string name) =>
        $"The key {name} is not one of this site's signers on this PC. Add it with Add this key only if its fingerprint is one you know as yours.";

    private static string? KeyIn(string publicFile)
    {
        try
        {
            return FleetPublishLogic.Signers(SiteSignersLogic.LineFor(publicFile))[0].KeyBase64;
        }
        catch (InvalidOperationException)
        {
            return null;
        }
    }
}
