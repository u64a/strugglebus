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
    NoKeyFile
}

/// <summary>One key from the security key: its short name (or, when it is not the app's, the file the tool wrote) and what happened to it.</summary>
internal sealed record RestoredKey(string Name, RestoreResult Result);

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
    /// are only handles, so it never waits for one.
    /// </summary>
    public static readonly IReadOnlyList<string> Arguments = ["-K", "-N", string.Empty];

    /// <summary>
    /// The name ssh-keygen gives a key the app made: "id_", the key type, "_rk", then the
    /// application without "ssh:" and the user, each after an underscore.
    /// </summary>
    public static readonly string ToolPrefix = "id_ed25519_sk_rk_" + NewKeyLogic.Application["ssh:".Length..] + "_";

    public const string WaitText =
        "Windows is asking for the security key now: enter its PIN, and touch it if it flashes. If no prompt appears, look behind this window.";

    public const string NoTool =
        "This PC has no ssh-keygen signed by Microsoft that can talk to a hardware key, so nothing could be read from it. Install the Windows OpenSSH Client (Settings, System, Optional features), then try again.";

    public static string Failed(string toolSaid) =>
        "No key file was restored. " + (toolSaid.Length == 0 ? "ssh-keygen stopped without saying why." : "ssh-keygen said: " + toolSaid) +
        "\n\nThe usual causes: the PIN was wrong, the prompt was cancelled or timed out, or no security key is plugged in. Plug the key in and try again.";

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

    private static IEnumerable<string> Sentences(IReadOnlyList<RestoredKey> keys)
    {
        var restored = keys.Count(key => key.Result == RestoreResult.Restored);
        yield return Sentence(keys, RestoreResult.Restored, names => $"Restored {Keys(restored)}: {names}. Each is listed under Keys you already have; it signs nothing until you add it with Add this key.");
        yield return Sentence(keys, RestoreResult.AlreadyHere, names => $"Already here: {names}. The same key's file is already in your .ssh folder, so nothing was changed.");
        yield return Sentence(keys, RestoreResult.NameTaken, names => $"A different key has this name: {names}. A file of that name in your .ssh folder is not this key, so it was left alone and this key was not restored. Move or rename that file, then try again.");
        yield return Sentence(keys, RestoreResult.NotThisApp, names => $"Left on the security key, not made by this app: {names}.");
        yield return Sentence(keys, RestoreResult.BadName, names => $"Not restored, a name this app would not give a key: {names}.");
        yield return Sentence(keys, RestoreResult.NotAHardwareKey, names => $"Not restored, not a hardware key: {names}.");
        yield return Sentence(keys, RestoreResult.NoKeyFile, names => $"Not restored, ssh-keygen wrote no key file: {names}.");
    }

    private static string Sentence(IReadOnlyList<RestoredKey> keys, RestoreResult result, Func<string, string> words)
    {
        var names = keys.Where(key => key.Result == result).Select(key => key.Name).ToList();
        return names.Count == 0 ? string.Empty : words(string.Join(", ", names));
    }

    private static string Keys(int count) => count == 1 ? "1 key" : $"{count} keys";
}
