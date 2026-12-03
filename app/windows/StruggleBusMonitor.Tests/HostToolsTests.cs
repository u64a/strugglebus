using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace StruggleBusMonitor.Tests;

/// <summary>Each host's tools, as its details show them.</summary>
public sealed class HostToolsTests
{
    /// <summary>The <c>tools</c> object of B-106a's contract case <c>snapshot-v2-tools.json</c>, copied until that case is on main.</summary>
    private const string ContractTools = """
        {"serial":3,
         "installed":[{"kind":"psgallery","name":"Pester","version":"5.7.1","sha256":"0123456789abcdef"},
                      {"kind":"wheel","name":"example_pkg","version":"2.0.1+local.1","sha256":"fedcba9876543210"}],
         "failed":[{"name":"PyYAML","reason":"hash-mismatch"}]}
        """;

    private static HostSnapshot Snapshot(string? tools)
    {
        var snapshot = JsonNode.Parse(File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "host-status", "snapshot-v2.json")))!.AsObject();
        if (tools is not null) snapshot["tools"] = JsonNode.Parse(tools);
        var answer = new JsonObject { ["now"] = "2026-11-27T04:01:00Z", ["hosts"] = new JsonArray(new JsonObject { ["agent_id"] = "a-1", ["agent"] = "host-box1-host", ["snapshot"] = snapshot }) };
        return HostsParser.Status(JsonDocument.Parse(answer.ToJsonString()).RootElement.Clone()).Hosts[0].Snapshot!;
    }

    [Fact]
    public void TheContractsToolsAreReadAndPutIntoWords()
    {
        var tools = Snapshot(ContractTools).Tools!;

        Assert.Equal(3, tools.Serial);
        Assert.Equal([new HostToolInstalled("psgallery", "Pester", "5.7.1", "0123456789abcdef"), new HostToolInstalled("wheel", "example_pkg", "2.0.1+local.1", "fedcba9876543210")], tools.Installed);
        Assert.Equal(
            "Tool list serial 3 applied.\nPowerShell module Pester 5.7.1  0123456789abcdef\nPython package example_pkg 2.0.1+local.1  fedcba9876543210\nNot installed: PyYAML: the file did not match the list.",
            HostToolsLogic.Text(tools));
    }

    [Fact]
    public void AHostThatReportsNoToolsSaysSo()
    {
        Assert.Null(Snapshot(null).Tools);
        Assert.Null(Snapshot("[]").Tools);
        Assert.Equal("This host does not report its tools yet.", HostToolsLogic.Text(null));
        Assert.Equal("This host does not report its tools yet.", HostsPageLogic.Card(new HostReport("a", "h", null, Snapshot(null)), DateTimeOffset.UtcNow).ToolsText);
        Assert.Contains("Tool list serial 3", HostsPageLogic.Card(new HostReport("a", "h", null, Snapshot(ContractTools)), DateTimeOffset.UtcNow).ToolsText);
        Assert.Equal("This host does not report its tools yet.", HostsPageLogic.Card(new HostReport("a", "h", null, null), DateTimeOffset.UtcNow).ToolsText);
    }

    [Fact]
    public void AnOddReportNeverThrowsAndLongHashesAreShortened()
    {
        var tools = Snapshot("""{"serial":-4,"installed":[7,{"kind":"msi","name":"x","version":"1","sha256":"0123456789abcdef0123"}],"failed":"no"}""").Tools!;

        Assert.Equal(0, tools.Serial);
        Assert.Equal("0123456789abcdef", Assert.Single(tools.Installed).Sha256);
        Assert.Empty(tools.Failed);
        Assert.Equal("No tool list applied yet.\nmsi x 1  0123456789abcdef", HostToolsLogic.Text(tools));
        Assert.Equal("Tool list serial 2 applied.\nNo tools installed.", HostToolsLogic.Text(new HostTools(2, [], [])));
    }

    [Theory]
    [InlineData("hash-mismatch", "the file did not match the list")]
    [InlineData("unsafe-content", "the file holds something hosts refuse to install (a start-up hook, a script or an unsafe path)")]
    [InlineData("source-refused", "the host refused where the file came from")]
    [InlineData("signature-invalid", "the list's signature did not check on this host")]
    [InlineData("serial-old", "the list is older than the one this host already applied")]
    [InlineData("publisher-mismatch", "the module was not signed by the publisher the list names")]
    [InlineData("install-failed", "installing it failed")]
    [InlineData("gremlins", "the host gave a reason this app does not know (gremlins)")]
    public void EachReasonIsInWords(string reason, string words) => Assert.Equal(words, HostToolsLogic.ReasonText(reason));
}
