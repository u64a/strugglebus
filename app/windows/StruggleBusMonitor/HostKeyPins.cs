using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace StruggleBusMonitor;

/// <summary>
/// The key a host reports for tokens sealed to it (<c>sign_in_key</c> in its status, admin only).
/// The host's own word, until the operator has compared its fingerprint with the installer's printout.
/// </summary>
public sealed record HostSignInKey(string X25519, string Fingerprint);

/// <summary>
/// A host key the operator confirmed, by the host's agent id and never its name: a host that is
/// renamed keeps its pin, and a new host given an old name does not inherit one.
/// </summary>
internal sealed record HostKeyPin(string AgentId, string Fingerprint, DateTimeOffset ConfirmedAt, string ConfirmedAgainst);

internal enum HostKeyState
{
    /// <summary>The host reports no key: it was installed before hosts made one.</summary>
    NoKey,

    /// <summary>The fingerprint the host reports is not the SHA-256 of the key it reports, or the key is not a key.</summary>
    NotItsKey,

    /// <summary>No key is pinned for this host yet.</summary>
    New,

    /// <summary>The key is the one the operator confirmed.</summary>
    Pinned,

    /// <summary>The key is not the one the operator confirmed. Never used until confirmed again.</summary>
    Changed
}

/// <summary>What the app makes of a host's reported key. <see cref="Key"/> is the 32 bytes, empty unless the key is well formed.</summary>
internal sealed record HostKeyCheck(HostKeyState State, byte[] Key, string Fingerprint, HostKeyPin? Pin);

/// <summary>
/// Pinning a host's sign-in key (worker-host/docs/app-host-integration.md, section 4a): the first
/// time, the operator compares the fingerprint with the one the installer printed on that PC and
/// confirms with Windows Hello. A key that differs from the pin is never used until the operator
/// confirms it again the same way.
/// </summary>
internal static class HostKeyPins
{
    /// <summary>How every pin is confirmed: against what the installer printed on the host's own PC.</summary>
    public const string InstallerPrintout = "installer-printout";

    public const string Caption = "Confirm a host's sign-in key";

    /// <summary>
    /// What the reported key is: absent, not matching its own fingerprint, new, pinned, or changed.
    /// The fingerprint is checked against the key before anything else, so a pin is only ever
    /// compared with a fingerprint the app worked out itself.
    /// </summary>
    public static HostKeyCheck Check(string agentId, HostSignInKey? reported, IReadOnlyDictionary<string, HostKeyPin> pins)
    {
        if (reported is null || reported.X25519.Length == 0) return new(HostKeyState.NoKey, [], string.Empty, null);
        var key = Decode(reported.X25519);
        return IsItsKey(key, reported.Fingerprint)
            ? Compare(agentId, key, reported.Fingerprint, pins)
            : new(HostKeyState.NotItsKey, [], string.Empty, null);
    }

    private static bool IsItsKey(byte[] key, string fingerprint) =>
        key.Length == SealedToken.KeySize && SealedToken.Fingerprint(key) == fingerprint;

    /// <summary>A well-formed key against the pin for this agent id: new, the same, or changed.</summary>
    private static HostKeyCheck Compare(string agentId, byte[] key, string fingerprint, IReadOnlyDictionary<string, HostKeyPin> pins)
    {
        if (!pins.TryGetValue(agentId, out var pin)) return new(HostKeyState.New, key, fingerprint, null);
        return new(pin.Fingerprint == fingerprint ? HostKeyState.Pinned : HostKeyState.Changed, key, fingerprint, pin);
    }

    private static byte[] Decode(string base64)
    {
        try { return Convert.FromBase64String(base64); }
        catch (FormatException) { return []; }
    }

    /// <summary>The pins with this host's key confirmed now, replacing any earlier pin for the same agent id.</summary>
    public static Dictionary<string, HostKeyPin> Pin(IReadOnlyDictionary<string, HostKeyPin> pins, string agentId, string fingerprint, DateTimeOffset now) =>
        new(pins, StringComparer.Ordinal) { [agentId] = new HostKeyPin(agentId, fingerprint, now, InstallerPrintout) };

    public static string NoKeyText(string hostLabel) =>
        $"Host {hostLabel} has not reported a sign-in key, so a token cannot be sealed to it and nothing was sent. " +
        "It was installed before hosts made one. Install it again with a current installer, which makes the key and prints its fingerprint.";

    public static string NotItsKeyText(string hostLabel) =>
        $"Host {hostLabel} reported a sign-in key whose fingerprint does not match the key itself, so the app will not use it and nothing was sent. " +
        "Something is wrong with that host or with what reached this PC. Check the host, and install it again if it keeps happening.";

    /// <summary>The first time: the operator compares the fingerprint with what the installer printed on that PC.</summary>
    public static string FirstQuestion(string hostLabel, string fingerprint) => string.Join("\n",
    [
        $"Host {hostLabel} reports this sign-in key:",
        "",
        $"    {fingerprint}",
        "",
        "Does this match the sign-in key fingerprint the installer printed on that PC?",
        "",
        "Answer Yes only if every character matches. Then Windows Hello, and the app remembers this key for this host. A token is only ever sealed to a key you have confirmed."
    ]);

    /// <summary>A changed key, said plainly, and what to compare it with before it replaces the pin.</summary>
    public static string ChangedQuestion(string hostLabel, HostKeyCheck check) => string.Join("\n",
    [
        $"Host {hostLabel}'s sign-in key has changed. The app will not use the new key until you confirm it.",
        "",
        $"Confirmed before:  {check.Pin!.Fingerprint}",
        $"Reported now:      {check.Fingerprint}",
        "",
        "This happens when a host is installed again. If it was, compare the new fingerprint with the one the new installer printed on that PC. If it was not, answer No and find out why before sending it anything.",
        "",
        "Does the new fingerprint match the sign-in key fingerprint the installer printed on that PC?"
    ]);

    public static string Question(string hostLabel, HostKeyCheck check) =>
        check.State == HostKeyState.Changed ? ChangedQuestion(hostLabel, check) : FirstQuestion(hostLabel, check.Fingerprint);

    public static string HelloPrompt(string host) => $"Confirm the sign-in key of {host}";

    public const string NotConfirmed =
        "The host's sign-in key is not one you have confirmed on this PC, so nothing was sealed or sent. Open Give this host a Claude token again to confirm it.";

    public static string Serialize(IReadOnlyDictionary<string, HostKeyPin> pins) =>
        JsonSerializer.Serialize(pins.Values.OrderBy(pin => pin.AgentId, StringComparer.Ordinal).ToList());

    /// <summary>The pins in a stored text. Anything unreadable is no pins: every host is then confirmed afresh.</summary>
    public static Dictionary<string, HostKeyPin> Deserialize(string text)
    {
        return Parsed(text).Where(IsUsable)
            .GroupBy(pin => pin.AgentId, StringComparer.Ordinal)
            .ToDictionary(group => group.Key, group => group.Last(), StringComparer.Ordinal);
    }

    private static List<HostKeyPin> Parsed(string text)
    {
        try { return JsonSerializer.Deserialize<List<HostKeyPin>>(text) ?? []; }
        catch (JsonException) { return []; }
    }

    private static bool IsUsable(HostKeyPin? pin) => pin is { AgentId.Length: > 0, Fingerprint.Length: > 0 };
}

/// <summary>
/// Where the pinned host keys are kept on this PC: protected with DPAPI for this Windows account,
/// as the site's signers are (<see cref="SiteSignersStore"/>). They are public fingerprints, so
/// nothing here is secret; the protection stops another program quietly swapping the key a token
/// is sealed to by editing a file.
/// </summary>
internal static class HostKeyPinStore
{
    private static string StorePath => AppPaths.File("host-key-pins.bin");

    /// <summary>The stored pins. A missing or unreadable store is none: every host's key is then confirmed again.</summary>
    public static Dictionary<string, HostKeyPin> Load() => HostKeyPins.Deserialize(File.Exists(StorePath) ? Read() : string.Empty);

    private static string Read()
    {
        try
        {
            return Encoding.UTF8.GetString(ProtectedData.Unprotect(File.ReadAllBytes(StorePath), null, DataProtectionScope.CurrentUser));
        }
        catch (Exception error) when (error is CryptographicException or IOException)
        {
            return string.Empty;
        }
    }

    public static void Save(IReadOnlyDictionary<string, HostKeyPin> pins)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(StorePath)!);
        File.WriteAllBytes(StorePath, ProtectedData.Protect(Encoding.UTF8.GetBytes(HostKeyPins.Serialize(pins)), null, DataProtectionScope.CurrentUser));
    }
}
