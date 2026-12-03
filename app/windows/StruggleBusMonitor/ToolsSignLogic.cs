using System.Text;

namespace StruggleBusMonitor;

/// <summary>
/// Signing and publishing the site's tool list (design section 3): the same journey as the fleet,
/// with its own namespace so a fleet signature can never pass for a tool list or the other way
/// round, and its own words.
/// </summary>
internal static class ToolsSignLogic
{
    public const string DocumentName = "tools";

    /// <summary>The only namespace a tool list is signed in. Listed in <see cref="SshKeygen.SignablePurposes"/>.</summary>
    public const string Namespace = "strugglebus-tools";

    public const string NotSigned =
        "The hardware key did not sign the tool list. Nothing was published. If no prompt appeared, check that the right key is plugged in: the app asked for";

    public const string Changed =
        "The tool list that was signed is not byte for byte what the app showed you. The signature was thrown away and nothing was published.";

    public static readonly SignaturePurpose Purpose = new(
        Namespace,
        "The signature was not made for a tool list (namespace " + Namespace + "). It is not published.",
        "The signature was made by a key that is not one of this PC's site signers. It is not published.",
        "The tool list must be signed with one of the site's hardware keys (a YubiKey). This signature was made by another kind of key. It is not published.",
        "The hardware key did not record both a touch and the PIN for this signature, which every host requires. Sign again with a key that asks for both. It is not published.",
        "The signature does not verify for these exact bytes. It is not published.",
        FleetPublishLogic.NoTool,
        FleetPublishLogic.UntrustedTool);

    /// <summary>
    /// The site signers, for a tool list: the same principal and the same hardware keys this PC
    /// holds for the fleet, in the tool list's namespace. The lines this PC holds name the fleet
    /// and host commands only, as every host was given them, so the tool list's lines are made
    /// from them rather than added to them; the keys are the same keys either way.
    /// </summary>
    public static IReadOnlyList<SiteSigner> Signers(IReadOnlyList<SiteSigner> held) =>
        held.Where(signer => signer.KeyType == FleetPublishLogic.HardwareKeyType && signer.Namespaces.Contains(FleetPublishLogic.Namespace))
            .Select(signer => new SiteSigner($"{signer.Principal} namespaces=\"{Namespace}\" {signer.KeyType} {signer.KeyBase64}", signer.Principal, [Namespace], signer.KeyType, signer.KeyBase64))
            .ToList();

    /// <summary>Why these bytes cannot be published as a tool list, or null: the bus's and the hosts' limits.</summary>
    public static string? BodyProblem(byte[] body) =>
        body.Length > FleetPublishLogic.MaxBytes
            ? $"The tool list would be {body.Length:N0} bytes. A site document is at most {FleetPublishLogic.MaxBytes:N0}. Remove some tools."
            : null;

    /// <summary>Above the exact document's hash in the review (SOP-0002 step 4: the signer sees what they sign).</summary>
    public const string CompareLabel = "Compare this with the one posted for you to sign:";

    /// <summary>The exact document's whole SHA-256, lower-case hex, as <c>sha256sum</c> prints it.</summary>
    public static string Sha256(byte[] document) => Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(document));

    /// <summary>What the owner reads before the key is asked: the whole new list, what changed, and the exact bytes' whole hash and size.</summary>
    public static string ConfirmText(long serial, IReadOnlyList<ToolEntry> tools, IReadOnlyList<string> changes, byte[] document, SigningKey key)
    {
        var text = new StringBuilder($"Sign and publish tool list serial {serial}?\n\n");
        text.Append(tools.Count == 0 ? "The new list is empty: hosts install nothing from it.\n" : $"The new list ({tools.Count}):\n");
        foreach (var tool in tools) text.Append($"  {tool.Label}  {tool.Sha256[..16]}…  {ToolsDocument.HostsText(tool.Hosts)}\n");
        text.Append("\nWhat changes from the list on the bus:\n");
        foreach (var change in changes) text.Append($"  {change}\n");
        text.Append($"\n{CompareLabel}\n");
        text.Append($"SHA-256:  {Sha256(document)}\n");
        text.Append($"Size:     {document.Length.ToString(System.Globalization.CultureInfo.InvariantCulture)} bytes\n\n");
        text.Append($"Key:      {key.Signer.Fingerprint}\n\n");
        text.Append("Windows will ask for the key's PIN and a touch. The app then checks the signature, asks Windows Hello, and publishes the list to the bus. The app signs only a tool list here, never a software release.");
        return text.ToString();
    }

    public static string HelloPrompt(long serial) => $"Publish tool list serial {serial} to the bus";

    public static string Reason(long serial, IReadOnlyList<string> changes)
    {
        var reason = $"Signed and published in the Windows app: tool list serial {serial}, {string.Join("; ", changes)}";
        return reason.Length > 256 ? reason[..256] : reason;
    }

    /// <summary>What the owner is told once the bus holds it.</summary>
    public static string PublishedText(long serial) => $"Published tool list serial {serial}. Hosts install it within the hour while idle.";

    public const string NothingYet = "The bus holds no tool list yet. Add the tools your hosts need below, then sign and publish the first one.";

    public const string BusTooOld = "This bus cannot hold a tool list yet. It needs the version that stores one; until then nothing can be published here.";

    /// <summary>The bus answered that it does not know a tool list: a bus from before tool lists, or one older still.</summary>
    public static bool IsBusTooOld(BusApiException error) =>
        AdminFlow.IsLegacyBus(error) || (error.StatusCode == 422 && error.Detail == "unknown site document");

    /// <summary>The line about the list on the bus: its serial, its size and who signed it.</summary>
    public static string CurrentText(long serial, int count, string fingerprint) =>
        $"The bus holds tool list serial {serial}: {count} tool{(count == 1 ? string.Empty : "s")}, signed by {fingerprint}.";

    /// <summary>A list on the bus that this app cannot read or check: the owner starts from empty and is told publishing replaces it.</summary>
    public static string UncheckedText(long serial, string problem) =>
        $"The bus holds tool list serial {serial}, but this app does not trust it: {problem}\nThe list below starts empty. Publishing replaces the list on the bus.";

    public const string ChangedOnBus = "The tool list on the bus changed since this page read it. Reload the page and make your changes again; nothing was published.";
}
