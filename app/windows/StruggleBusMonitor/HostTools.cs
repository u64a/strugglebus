using System.Text.Json;

namespace StruggleBusMonitor;

/// <summary>One tool a host says it installed: the first 16 characters of its hash, as the host reports them.</summary>
public sealed record HostToolInstalled(string Kind, string Name, string Version, string Sha256);

/// <summary>One tool a host could not install, and the short code for why.</summary>
public sealed record HostToolFailed(string Name, string Reason);

/// <summary>What a host's updater did with the site's tool list (operators only). Serial 0: none applied yet.</summary>
public sealed record HostTools(long Serial, IReadOnlyList<HostToolInstalled> Installed, IReadOnlyList<HostToolFailed> Failed);

/// <summary>Reading a host's <c>tools</c> report and putting it into words for the host's details.</summary>
internal static class HostToolsLogic
{
    private const int MostRows = 200;

    public const string NotReported = "This host does not report its tools yet.";

    /// <summary>Without operator access the bus leaves each host's tools out.</summary>
    public const string NeedsOperator = "Each host's tools are shown with operator access saved on Admin.";

    /// <summary>The host's report, or null when it sent none or sent something that is not one.</summary>
    public static HostTools? Read(JsonElement? tools)
    {
        if (tools is not { ValueKind: JsonValueKind.Object } report) return null;
        return new HostTools(
            Math.Max(0L, HostStatusParser.Number(report, "serial") ?? 0),
            Rows(report, "installed").Select(row => new HostToolInstalled(
                HostStatusParser.Text(row, "kind"), HostStatusParser.Text(row, "name"), HostStatusParser.Text(row, "version"), Short(HostStatusParser.Text(row, "sha256")))).ToList(),
            Rows(report, "failed").Select(row => new HostToolFailed(HostStatusParser.Text(row, "name"), HostStatusParser.Text(row, "reason"))).ToList());
    }

    private static IEnumerable<JsonElement> Rows(JsonElement report, string name) =>
        HostStatusParser.Property(report, name) is { ValueKind: JsonValueKind.Array } rows
            ? rows.EnumerateArray().Where(row => row.ValueKind == JsonValueKind.Object).Take(MostRows)
            : [];

    private static string Short(string hash) => hash.Length > 16 ? hash[..16] : hash;

    private static readonly Dictionary<string, string> Reasons = new(StringComparer.Ordinal)
    {
        ["hash-mismatch"] = "the file did not match the list",
        ["unsafe-content"] = "the file holds something hosts refuse to install (a start-up hook, a script or an unsafe path)",
        ["source-refused"] = "the host refused where the file came from",
        ["signature-invalid"] = "the list's signature did not check on this host",
        ["serial-old"] = "the list is older than the one this host already applied",
        ["publisher-mismatch"] = "the module was not signed by the publisher the list names",
        ["install-failed"] = "installing it failed"
    };

    /// <summary>Why a tool was not installed, in words a person reads.</summary>
    public static string ReasonText(string reason) =>
        Reasons.TryGetValue(reason, out var text) ? text : $"the host gave a reason this app does not know ({reason})";

    /// <summary>The host's tools as its details show them, one line each.</summary>
    public static string Text(HostTools? tools)
    {
        if (tools is null) return NotReported;
        var lines = new List<string> { tools.Serial == 0 ? "No tool list applied yet." : $"Tool list serial {tools.Serial} applied." };
        lines.AddRange(tools.Installed.Select(tool => $"{KindText(tool.Kind)} {tool.Name} {tool.Version}  {tool.Sha256}"));
        if (tools.Installed.Count == 0 && tools.Serial > 0) lines.Add("No tools installed.");
        lines.AddRange(tools.Failed.Select(failed => $"Not installed: {failed.Name}: {ReasonText(failed.Reason)}."));
        return string.Join("\n", lines);
    }

    private static string KindText(string kind) => kind switch
    {
        ToolsDocument.Gallery => "PowerShell module",
        ToolsDocument.Wheel => "Python package",
        _ => kind
    };
}
