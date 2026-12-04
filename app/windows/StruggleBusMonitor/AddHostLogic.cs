namespace StruggleBusMonitor;

/// <summary>What the operator filled in on the Add a host form.</summary>
public sealed record AddHostForm(
    string PcName,
    bool Claude,
    bool Copilot,
    bool Dedicated,
    string Signers,
    string Remotes,
    string FleetSource,
    string Reason);

/// <summary>What the PC name box says once checked with the bus, and a free name to offer when the name is taken.</summary>
internal sealed record HostNameCheck(NameFeedback Feedback, string? Offer);

/// <summary>
/// The names the bus has given out: every agent, retired ones too, and every service principal,
/// whatever its status. Either list is null when it could not be read.
/// </summary>
internal sealed record BusNames(IReadOnlyList<ManagedAgent>? Agents, IReadOnlyList<ManagedServicePrincipal>? Principals)
{
    public bool NoneRead => Agents is null && Principals is null;
    public bool PartlyRead => (Agents is null) != (Principals is null);
}

/// <summary>Pure decisions for adding a worker host, kept apart from the window so they can be tested.</summary>
internal static class AddHostLogic
{
    public const string PrefixStart = "host-";
    public const string DefaultFleetSource = "bus";

    public const string BusTooOld =
        "This bus does not have host codes yet. Update the bus to a release with worker host support, then try again.";

    /// <summary>
    /// A code that passes the installer's shape check, used to test every other value before a
    /// real code is asked for. A real code is single use, so it is never spent on a form that
    /// would be refused anyway.
    /// </summary>
    internal static readonly string PlaceholderCode = "sbhe1_" + new string('A', 22) + "_" + new string('A', 43);

    /// <summary>The host's name on the bus: "host-" and the PC's name, tidied the way the bus tidies names.</summary>
    public static string Prefix(string pcName)
    {
        var name = EnrollmentNames.Canonical(NameRule.Device, pcName);
        return name.StartsWith(PrefixStart, StringComparison.Ordinal) ? name : PrefixStart + name;
    }

    /// <summary>What to show under the PC name box while the operator types.</summary>
    public static NameFeedback NameFeedback(string pcName)
    {
        if (pcName.Trim().Length == 0) return StruggleBusMonitor.NameFeedback.None;
        if (EnrollmentNames.Problem(NameRule.Device, pcName) is { } problem) return new NameFeedback(problem, true);
        var prefix = Prefix(pcName);
        return prefix.Length > MaxPrefixLength
            ? new NameFeedback($"That name is too long: {prefix} has {prefix.Length} characters and the limit is {MaxPrefixLength}.", true)
            : new NameFeedback($"It will join the bus as {prefix}", false);
    }

    public const int MaxPrefixLength = 31;

    public const string CouldNotCheck = "Couldn't check the name with the bus.";
    public const string CouldNotFullyCheck = "Couldn't fully check the name with the bus.";

    /// <summary>
    /// What to show under the PC name box once the name has been checked with the bus, and the
    /// free name to offer when this one is taken. A name stays taken for good once it has been used.
    /// </summary>
    public static HostNameCheck Check(string pcName, BusNames names)
    {
        var feedback = NameFeedback(pcName);
        if (feedback.IsProblem || feedback.Text.Length == 0) return new(feedback, null);
        if (names.NoneRead) return new(Adding(feedback, CouldNotCheck), null);
        var prefix = Prefix(pcName);
        if (UsedBy(prefix, names) is not { } used) return new(Free(feedback, names), null);
        return Taken(prefix, used, names);
    }

    private static NameFeedback Free(NameFeedback feedback, BusNames names) =>
        names.PartlyRead ? Adding(feedback, CouldNotFullyCheck) : feedback;

    private static HostNameCheck Taken(string prefix, string used, BusNames names)
    {
        var offer = NextFreeName(prefix, names);
        var text = $"{prefix} {used}. {Instead(offer)}";
        return new(new NameFeedback(names.PartlyRead ? $"{text} {CouldNotFullyCheck}" : text, true), offer);
    }

    private static NameFeedback Adding(NameFeedback feedback, string note) => feedback with { Text = $"{feedback.Text}. {note}" };

    private static string Instead(string? offer) =>
        offer is null ? "Type another name." : $"Names can't be reused, so this host can be {offer}.";

    /// <summary>
    /// The first of prefix-2, prefix-3 and so on that the bus has not given out, within the length
    /// limit: the PC part is shortened when the number would not fit. Null when none is free.
    /// </summary>
    public static string? NextFreeName(string prefix, BusNames names)
    {
        for (var number = 2; number < 1000; number++)
        {
            var suffix = "-" + number.ToString(System.Globalization.CultureInfo.InvariantCulture);
            var start = prefix.Length + suffix.Length > MaxPrefixLength ? prefix[..(MaxPrefixLength - suffix.Length)].TrimEnd('-') : prefix;
            var name = start + suffix;
            if (UsedBy(name, names) is null) return name;
        }
        return null;
    }

    /// <summary>
    /// How the name was used, or null when it is free as far as the bus says. The bus refuses a host
    /// name held by a service principal of any status; an agent that had it says when it was retired.
    /// </summary>
    private static string? UsedBy(string prefix, BusNames names)
    {
        if (AgentHolder(prefix, names.Agents) is { } agent) return AgentUse(agent);
        return PrincipalHolder(prefix, names.Principals) is { } principal ? PrincipalUse(principal) : null;
    }

    private static ManagedServicePrincipal? PrincipalHolder(string prefix, IReadOnlyList<ManagedServicePrincipal>? principals) =>
        (principals ?? []).FirstOrDefault(principal => string.Equals(principal.Name, prefix, StringComparison.OrdinalIgnoreCase));

    private static string PrincipalUse(ManagedServicePrincipal principal) =>
        string.Equals(principal.Status, "enabled", StringComparison.OrdinalIgnoreCase)
            ? "is already in use on the bus"
            : $"was used before ({principal.Status.ToLowerInvariant()})";

    /// <summary>The agent that had this host name: the host itself ("...-host") or one named exactly so. An active one comes first.</summary>
    private static ManagedAgent? AgentHolder(string prefix, IReadOnlyList<ManagedAgent>? agents) => (agents ?? [])
        .Where(agent => string.Equals(agent.Name, prefix, StringComparison.OrdinalIgnoreCase) ||
                        string.Equals(agent.Name, prefix + "-host", StringComparison.OrdinalIgnoreCase))
        .OrderBy(agent => IsRetired(agent) ? 1 : 0)
        .FirstOrDefault();

    private static bool IsRetired(ManagedAgent agent) => string.Equals(agent.State, "retired", StringComparison.OrdinalIgnoreCase);

    private static string AgentUse(ManagedAgent agent)
    {
        if (!IsRetired(agent)) return "is already in use on the bus";
        return agent.RetiredAt is { } at
            ? $"was used before (retired {at.ToLocalTime().ToString("d MMM", System.Globalization.CultureInfo.InvariantCulture)})"
            : "was used before (retired)";
    }

    /// <summary>The non-empty lines of a multi-line box, trimmed.</summary>
    public static IReadOnlyList<string> Lines(string text) =>
        text.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).ToList();

    /// <summary>Repository addresses typed one to a line, each in lower case: the app writes every address so.</summary>
    public static IReadOnlyList<string> Addresses(string text) => Lines(text).Select(FleetAllowList.Typed).ToList();

    /// <summary>The same lines as text, for a box that shows the operator what will be written.</summary>
    public static string AddressText(string text) => string.Join(Environment.NewLine, Addresses(text));

    /// <summary>The chosen engines. Claude Code comes first, so it is the default when both are chosen.</summary>
    public static IReadOnlyList<string> Engines(bool claude, bool copilot)
    {
        var engines = new List<string>();
        if (claude) engines.Add("claude");
        if (copilot) engines.Add("ghcp");
        return engines;
    }

    public static HostEnrolData Data(AddHostForm form, Session session, string code, DateTimeOffset now) => new(
        WrittenAt: now,
        Device: session.DeviceLabel,
        BusUrl: session.Endpoint.TrimEnd('/'),
        CaDer: session.CaDer,
        HostPrefix: Prefix(form.PcName),
        EnrolCode: code,
        Engines: Engines(form.Claude, form.Copilot),
        Dedicated: form.Dedicated,
        Signers: SiteSignersLogic.HostLines(form.Signers),
        FleetSource: form.FleetSource,
        Remotes: Lines(form.Remotes));

    /// <summary>
    /// Everything wrong with the form that can be known before a code is minted, or null.
    /// The order follows the form from top to bottom.
    /// </summary>
    public static string? Problem(AddHostForm form, Session session, bool hasGrant, DateTimeOffset now)
    {
        if (form.PcName.Trim().Length == 0) return "Enter the PC's name.";
        if (NameFeedback(form.PcName) is { IsProblem: true } name) return name.Text;
        return HostEnrolFile.Problem(Data(form, session, PlaceholderCode, now)) ?? AuditProblem(form.Reason, hasGrant);
    }

    private static string? AuditProblem(string reason, bool hasGrant)
    {
        if (reason.Trim().Length == 0) return "Enter an audit reason.";
        return hasGrant ? null : "Save operator access on Admin, Access and freeze before adding a host.";
    }

    public static string HelloPrompt(string prefix) => $"Create a one-time code for worker host {prefix}";

    public const string BootstrapFileName = "bootstrap.ps1";

    /// <summary>
    /// The worker host's installer, exactly as it is in this build's source (worker-host/tools). The
    /// app hands it over unchanged and never edits it: only its hash is shown, for the operator to
    /// check on the new PC before running it.
    /// </summary>
    public static byte[] Bootstrap()
    {
        using var stream = typeof(AddHostLogic).Assembly.GetManifestResourceStream(BootstrapFileName)!;
        using var copy = new System.IO.MemoryStream();
        stream.CopyTo(copy);
        return copy.ToArray();
    }

    /// <summary>
    /// How to check the installer on the new PC before running it. A signed installer is checked
    /// by its signature and the certificate's thumbprint (a name can be shared, a thumbprint
    /// cannot); an unsigned one by its hash.
    /// </summary>
    internal static IReadOnlyList<string> InstallerCheck(HostInstaller installer) => installer.Signed
        ?
        [
            $@"1. On the new PC, check the installer before running it:  $s = Get-AuthenticodeSignature .\{BootstrapFileName}; $s.Status -eq 'Valid' -and $s.SignerCertificate.Thumbprint -eq '{installer.Thumbprint}'",
            "   It must print:   True"
        ]
        :
        [
            $@"1. On the new PC, check the installer before running it:  Get-FileHash -Algorithm SHA256 .\{BootstrapFileName}",
            $"   It must print:   {HostEnrolFile.Sha256(installer.Bytes)}"
        ];

    /// <summary>What the operator checks on the new PC, in the order they do it, and any plain key left out of the host's signers.</summary>
    public static string ResultText(string fileName, HostEnrolData data, byte[] file, HostInstaller installer, DateTimeOffset expiresAt, DateTimeOffset now, string? leftOut = null)
    {
        var lines = new List<string>();
        if (installer.Warning is not null) lines.AddRange([installer.Warning, string.Empty]);
        lines.AddRange(
        [
            $"Saved {fileName} and {BootstrapFileName} for {data.HostPrefix}. Move both to the new PC.",
            string.Empty,
            .. InstallerCheck(installer),
            string.Empty,
            $@"2. Run it as an administrator:  powershell -ExecutionPolicy Bypass -File .\{BootstrapFileName} -DataFile .\{HostEnrolFile.FileName}",
            string.Empty,
            "3. Before it does anything, the installer prints these. Check they match, then press Enter there:",
            $"   Data file digest:  {HostEnrolFile.Digest(file)}"
        ]);
        lines.AddRange(data.Signers.Select(signer => $"   Signer:            {HostEnrolFile.SignerFingerprint(signer)}"));
        if (leftOut is not null) lines.AddRange([string.Empty, leftOut]);
        lines.Add(string.Empty);
        lines.Add($"The data file holds a one-time code that works once and expires {FeedLogic.TimeLabel(expiresAt, now)}. Move it privately. The installer blanks the code once it has been used.");
        return string.Join(Environment.NewLine, lines);
    }
}
