using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>A hardware key's public file found on this PC that is not a site signer yet.</summary>
public sealed class FoundKey
{
    public required string Path { get; init; }
    public required string FileName { get; init; }
    public required string Fingerprint { get; init; }
}

/// <summary>
/// The site's signers, set up from the app: the operator points at a hardware key's public file
/// and the app writes the signer line. Nothing here is secret; a signer line holds a public key.
/// </summary>
internal static partial class SiteSignersLogic
{
    /// <summary>The name a line the app writes is given. It is a label only; the key is what counts.</summary>
    public const string Principal = "owner";

    /// <summary>The namespaces a line the app writes carries, so a host joined from this app also verifies a tool list.</summary>
    public const string Namespaces = "strugglebus-fleet,strugglebus-host-command,strugglebus-tools";

    public const string NotAPublicKey =
        "That is not a public key file. Choose the .pub file beside the hardware key's file, for example id_ed25519_sk_....pub. It is one line starting with the key's type.";

    public const string NotAHardwareKey =
        "That key is not a hardware key (its type is not sk-ssh-ed25519). Hosts accept fleet signatures only from a hardware key that asks for a touch and its PIN, so the app does not add it.";

    /// <summary>What having only one key costs, said wherever the operator has one.</summary>
    public const string OneKeyNote =
        "One key is enough. If it is lost or broken, nothing about the fleet or the hosts can be changed until each host is given a new key at its own keyboard; a second key avoids that.";

    public const string AlreadyHeld = "That key is already one of this PC's site signers.";

    /// <summary>The main action when the site has signers but this PC has none of their files.</summary>
    public const string RestoreButton = "Restore your signing key from your security key";

    /// <summary>The one sentence beside it, and wherever the app says it has no key to sign with.</summary>
    public const string RestoreWhy = "Your key is on your security key; this PC just needs its file. Restore copies it here.";

    /// <summary>Where to find it, for messages shown away from the Signing keys page.</summary>
    public const string RestoreWhere = RestoreWhy + " On Admin, Signing keys, plug the security key in and press " + RestoreButton + ".";

    /// <summary>
    /// Whether Restore is offered first: the site has signers, and this PC has the key file of
    /// none of them. Then the key is almost certainly on the owner's security key already, and
    /// what this PC lacks is its file, which Restore brings back; a new key would be a new signer.
    /// </summary>
    public static bool RestoreFirst(int heldSigners, bool keyFileHere) => heldSigners > 0 && !keyFileHere;

    /// <summary>The heading over Set up a new hardware key: second when Restore comes first, and only for a new security key.</summary>
    public static string NewKeyHeading(bool restoreFirst) =>
        restoreFirst ? "Only for a new security key, one that holds no StruggleBus key yet" : "A new security key";

    public const string PrivateKeyChosen =
        "That is the key file itself, not its public half. Choose the file ending in .pub beside it.";

    public const string LastSigner =
        "This is the site's only signer, and without one nothing can sign its fleet. Add another hardware key before removing this one.";

    [GeneratedRegex(@"\A(?<type>(ssh|sk|ecdsa)-[a-z0-9@.-]+) (?<key>[A-Za-z0-9+/]+={0,2})( [^\n]*)?\z")]
    private static partial Regex PublicKey();

    /// <summary>The signer line for a public key file's text. Throws, in words, for anything that is not a hardware key's public file.</summary>
    public static string LineFor(string publicKeyFile)
    {
        var key = KeyIn(publicKeyFile.Trim());
        if (key.Groups["type"].Value != FleetPublishLogic.HardwareKeyType) throw new InvalidOperationException(NotAHardwareKey);

        var line = $"{Principal} namespaces=\"{Namespaces}\" {FleetPublishLogic.HardwareKeyType} {key.Groups["key"].Value}";
        return HostEnrolFile.IsSignerLine(line) ? line : throw new InvalidOperationException(NotAPublicKey);
    }

    /// <summary>The type and key of a one-line public key file.</summary>
    private static Match KeyIn(string text)
    {
        if (text.StartsWith("-----BEGIN", StringComparison.Ordinal)) throw new InvalidOperationException(PrivateKeyChosen);
        var match = PublicKey().Match(text);
        return match.Success ? match : throw new InvalidOperationException(NotAPublicKey);
    }

    /// <summary>The held lines without the one for this key. Refuses to remove the last signer.</summary>
    public static string Remove(string held, string keyBase64)
    {
        var signers = FleetPublishLogic.Signers(held);
        if (signers.Count <= HostEnrolFile.MinSigners) throw new InvalidOperationException(LastSigner);
        return string.Join("\n", signers.Where(signer => signer.KeyBase64 != keyBase64).Select(signer => signer.Line));
    }

    /// <summary>
    /// The question before a key is added. The fingerprint is what the operator checks against
    /// the key itself, so a public file swapped on disk does not become a site signer unnoticed.
    /// </summary>
    public static string AddReview(SiteSigner signer, string fileName) =>
        $"Add this hardware key as a site signer?\n\nFingerprint:  {signer.Fingerprint}\nFrom file:    {fileName}\n\n" +
        "Check the fingerprint against the key itself before saying yes: with the key plugged in, " +
        $"ssh-keygen -lf <that file> prints it.\n\n" +
        "A site signer can sign the fleet: it decides which agents may task every worker host. " +
        "New hosts are told to trust it. Hosts already installed trust only the keys pinned on them, and are not changed by this.";

    public static string RemoveReview(SiteSigner signer) =>
        $"Remove this hardware key from the site's signers?\n\nFingerprint:  {signer.Fingerprint}\n\n" +
        "This app will no longer accept a fleet signed by it, and new hosts will not be told to trust it. " +
        "Hosts already installed keep trusting it until it is removed on each host.";

    public static string AddHelloPrompt(SiteSigner signer) => $"Add site signer {signer.Fingerprint}";

    public static string RemoveHelloPrompt(SiteSigner signer) => $"Remove site signer {signer.Fingerprint}";

    [GeneratedRegex(@" (?<type>[a-z0-9@.-]+) (?<key>[A-Za-z0-9+/]+={0,2})( [A-Za-z0-9._@-]{1,64})?\z")]
    private static partial Regex KeyOfLine();

    /// <summary>
    /// The hardware keys named in lines an earlier version of the app kept in its plain settings
    /// file, as lines the app would write today, less any already held. That file could be changed
    /// by any program running as the operator, and its lines could carry other namespaces. So
    /// nothing is taken from it as it stands: only a hardware key survives, its line is rebuilt
    /// with the app's own name and namespaces, and the operator confirms each fingerprint.
    /// </summary>
    public static IReadOnlyList<SiteSigner> Earlier(string earlierLines, string held)
    {
        var known = FleetPublishLogic.Signers(held).Select(signer => signer.KeyBase64).ToHashSet();
        var rebuilt = earlierLines.Replace("\r\n", "\n").Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
            .Select(Rebuilt)
            .OfType<string>()
            .Distinct();
        return FleetPublishLogic.Signers(string.Join("\n", rebuilt)).Where(signer => !known.Contains(signer.KeyBase64)).ToList();
    }

    /// <summary>The line the app would write for the key on an earlier line, or null when it is not a hardware key's line.</summary>
    private static string? Rebuilt(string earlierLine)
    {
        var match = KeyOfLine().Match(earlierLine);
        if (!match.Success) return null;
        try
        {
            return LineFor($"{match.Groups["type"].Value} {match.Groups["key"].Value}");
        }
        catch (InvalidOperationException)
        {
            return null;
        }
    }

    public static string EarlierReview(IReadOnlyList<SiteSigner> earlier) =>
        $"An earlier version of this app kept {earlier.Count} site signer key{(earlier.Count == 1 ? "" : "s")} in its settings file. Keep {(earlier.Count == 1 ? "it" : "them")} as site signers?\n\n" +
        string.Join("\n", earlier.Select(signer => $"Fingerprint:  {signer.Fingerprint}")) +
        "\n\nCheck each fingerprint against the key itself before saying yes. That file was not protected, so a key you do not recognise must not be kept; say no and add your keys with Add a hardware key instead.";

    public static string EarlierHelloPrompt(int count) => $"Keep {count} earlier site signer key{(count == 1 ? "" : "s")}";

    public static string EarlierButton(int count) => $"Confirm {count} signer key{(count == 1 ? "" : "s")} from an earlier version";

    /// <summary>The held lines with these added.</summary>
    public static string With(string held, IEnumerable<SiteSigner> more) =>
        string.Join("\n", FleetPublishLogic.Signers(held).Concat(more).Select(signer => signer.Line));

    /// <summary>
    /// The lines a new host is given: the held lines less any plain key's, since a host with a
    /// plain key pinned refuses to start. Any other line is kept as it is, so a broken line is
    /// still refused in words rather than dropped unseen.
    /// </summary>
    public static IReadOnlyList<string> HostLines(string held) =>
        AddHostLogic.Lines(held).Where(line => !HostEnrolFile.IsPlainKeyLine(line)).ToList();

    /// <summary>What was left out of a host's lines and why, or null when nothing was.</summary>
    public static string? LeftOut(string held)
    {
        var plain = AddHostLogic.Lines(held).Where(HostEnrolFile.IsPlainKeyLine).ToList();
        if (plain.Count == 0) return null;
        var keys = string.Join(",  ", plain.Select(HostEnrolFile.SignerFingerprint));
        return $"Left out of the host's signers: {plain.Count} plain key{(plain.Count == 1 ? "" : "s")} in the site's list ({keys}). " +
            "Only hardware security keys can sign for a host, and a host with a plain key pinned will not start. " +
            "Set up the signing key on a YubiKey (Admin, Signing keys).";
    }

    /// <summary>
    /// The hardware keys whose public files are on this PC and that are not site signers yet, so
    /// the operator adds one with a button instead of hunting for a file. A file that is not a
    /// hardware key's public file is simply not listed. Listing a key adds nothing: adding still
    /// shows the fingerprint and needs Windows Hello.
    /// </summary>
    public static IReadOnlyList<FoundKey> Found(IEnumerable<(string Path, string Text)> publicFiles, string held)
    {
        var known = FleetPublishLogic.Signers(held).Select(signer => signer.KeyBase64).ToHashSet();
        var found = new List<FoundKey>();
        foreach (var (path, text) in publicFiles.OrderBy(file => file.Path, StringComparer.OrdinalIgnoreCase))
        {
            if (LineOrNull(text) is not { } line) continue;
            var signer = FleetPublishLogic.Signers(line)[0];
            if (known.Add(signer.KeyBase64)) found.Add(new FoundKey { Path = path, FileName = System.IO.Path.GetFileName(path), Fingerprint = signer.Fingerprint });
        }

        return found;
    }

    private static string? LineOrNull(string publicFile)
    {
        try
        {
            return LineFor(publicFile);
        }
        catch (InvalidOperationException)
        {
            return null;
        }
    }

    public static string FoundText(int found, int held) => found switch
    {
        0 when held == 0 => "No hardware key's public file was found in your .ssh folder. If your keys are kept somewhere else, choose the file yourself below.",
        0 => "Every hardware key found in your .ssh folder is already a site signer.",
        _ => $"Found on this PC ({found}), not yet site signers. Check each fingerprint against the key itself before adding it:"
    };

    /// <summary>The held lines with one more. Throws when that key is already among them.</summary>
    public static string Add(string held, string line)
    {
        var key = line.Split(' ')[3];
        if (FleetPublishLogic.Signers(held).Any(signer => signer.KeyBase64 == key)) throw new InvalidOperationException(AlreadyHeld);
        var kept = held.Replace("\r\n", "\n").TrimEnd('\n', ' ');
        return kept.Length == 0 ? line : kept + "\n" + line;
    }

    /// <summary>What the held lines amount to, in a sentence, with each key's fingerprint.</summary>
    public static string Summary(string held)
    {
        var signers = FleetPublishLogic.Signers(held);
        var hardware = signers.Count(signer => signer.KeyType == FleetPublishLogic.HardwareKeyType);
        if (signers.Count == 0) return "No site signers yet. If your security key already holds this site's key, restore its file below, then add it. Otherwise set up a hardware key or add one you have. One is enough; a second means losing one does not lock the site out.";
        var keys = string.Join(",  ", signers.Select(signer => signer.Fingerprint));
        var enough = signers.Count > 1 ? string.Empty : "  " + OneKeyNote;
        return $"{signers.Count} site signer{(signers.Count == 1 ? "" : "s")}, {hardware} on a hardware key:  {keys}.{enough}";
    }
}
