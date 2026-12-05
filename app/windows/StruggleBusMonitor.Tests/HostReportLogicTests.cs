using System.IO;
using System.Text;
using System.Text.Json.Nodes;

namespace StruggleBusMonitor.Tests;

/// <summary>The removal script's report, read strictly as data, bound to its removal, and turned into the bus's steps.</summary>
public sealed class HostReportLogicTests
{
    internal static readonly string HeadA = new('a', 40);
    internal static readonly string IdB = new('b', 40);
    internal static readonly string IdC = new('c', 64);
    internal const string Sid = "S-1-5-21-1000000001-1000000002-1000000003-1001";

    internal static readonly string[] Local = ["stopped", "task", "workers", "home", "machine-records", "profile", "user-rights", "account"];

    internal static string LocalJson(string outcome = "done") => string.Join(",\n", Local.Select(detail =>
        $$"""    {"detail": "{{detail}}", "outcome": "{{(detail == "profile" ? "skipped" : outcome)}}", "note": "{{(detail == "profile" ? "still loaded" : "")}}"}"""));

    internal static readonly string Unsaved = $$"""
            {"folder": "app1", "source": "host-reported", "remote": "https://github.com/example/widgets", "branch": "feature/tidy", "head": "{{HeadA}}", "unpushed_count": 3, "unpushed": ["{{IdB}}", "{{IdC}}"], "uncommitted_count": 1},
            {"folder": "app2", "source": "host-reported", "unchecked": true},
            {"folder": "app3", "source": "admin-checked", "finding": "differs", "branch": "main", "head": "{{HeadA}}"},
            {"folder": "app4", "source": "admin-checked", "finding": "possibly-unsaved:something-new"},
            {"folder": "app5", "source": "host-reported", "unpushed_count": 0, "unpushed": [], "uncommitted_count": 2}
        """;

    /// <summary>A report as the removal script writes it: UTF-8 without a BOM, LF only, one trailing newline.</summary>
    internal static string Text(
        string account = "sb-office2", string sid = Sid, string mode = "normal", string hostReported = "present", string? unsaved = null,
        string? local = null, string leftovers = "\"isolation-exec:1\"", string left = "\"tools\", \"profile-loaded\"",
        string isolation = "{\"exec\": 1, \"info\": 2}", string writtenAt = "2030-12-01T10:30:00Z", string extra = "") =>
        ($$"""
        {
          "v": 1,
          "account": "{{account}}",
          "sid": "{{sid}}",
          "home": "C:\\ProgramData\\strugglebus\\host\\{{account}}",
          "workers_root": "C:\\sb-workers\\{{account}}",
          "mode": "{{mode}}",
          "host_reported": "{{hostReported}}",
          "unsaved": [
        {{unsaved ?? Unsaved}}
          ],
          "local_removal": [
        {{local ?? LocalJson()}}
          ],
          "leftovers": [{{leftovers}}],
          "left": [{{left}}],
          "isolation": {{isolation}},
          "credential_manager": "in the profile: removed with it",{{extra}}
          "written_at": "{{writtenAt}}"
        }

        """).Replace("\r\n", "\n");

    internal static byte[] Bytes(string text) => new UTF8Encoding(false).GetBytes(text);

    private static HostRemovalReport Read(string text) => HostReportLogic.Read(Bytes(text));

    private static string Refusal(string text) => Assert.Throws<InvalidOperationException>(() => Read(text)).Message;

    private static readonly DateTimeOffset Start = DateTimeOffset.Parse("2030-12-01T10:00:00Z");
    private static readonly DateTimeOffset Now = DateTimeOffset.Parse("2030-12-01T11:00:00Z");

    private static RemovalRecord Record(string account = "sb-office2", string sid = Sid, DateTimeOffset? started = null) =>
        HostRemovalLogic.Started("rec-1", "office2", "office2", RemovalMode.Normal, []) with { Account = account, Sid = sid, StartedAt = started ?? Start };

    // ---- Reading ----------------------------------------------------------------------------

    [Fact]
    public void AGoodReportIsReadWithEveryFieldChecked()
    {
        var report = Read(Text());

        Assert.Equal(("sb-office2", Sid, true), (report.Account, report.Sid, report.HostReported));
        Assert.Equal(5, report.Unsaved.Count);
        Assert.Equal(Local, report.LocalRemoval.Select(step => step.Detail));
        Assert.Equal("skipped", report.LocalRemoval[5].Outcome);
        Assert.Equal(["isolation-exec:1"], report.Leftovers);
        Assert.Equal(["tools", "profile-loaded"], report.Left);
        Assert.Equal(new ReportIsolation(1, 2), report.Isolation);
        Assert.Equal(DateTimeOffset.Parse("2030-12-01T10:30:00Z"), report.WrittenAt);
        Assert.Null(Read(Text(isolation: "null", hostReported: "missing")).Isolation);
    }

    [Fact]
    public void AFieldThisAppDoesNotKnowIsRefusedAtTheRoot() =>
        Assert.Contains("holds a field this app doesn't know", Refusal(Text(extra: "\n  \"extra\": 1,")));

    [Theory]
    [InlineData("""{"folder": "app1", "source": "admin-checked", "finding": "differs", "path": "C:\\x"}""")]
    [InlineData("""{"folder": "app1", "source": "host-reported", "unchecked": true, "remote": "https://github.com/example/w"}""")]
    [InlineData("""{"folder": "app1", "source": "host-reported", "unpushed_count": 0, "unpushed": [], "uncommitted_count": 0, "diff": "x"}""")]
    public void AFieldThisAppDoesNotKnowIsRefusedInsideToo(string entry)
    {
        Assert.Contains("holds a field this app doesn't know", Refusal(Text(unsaved: entry)));
        Assert.Contains("holds a field this app doesn't know",
            Refusal(Text(local: LocalJson().Replace("\"note\": \"\"}", "\"note\": \"\", \"why\": 1}"))));
        Assert.Contains("holds a field this app doesn't know", Refusal(Text(isolation: "{\"exec\": 0, \"info\": 0, \"more\": 0}")));
    }

    [Theory]
    [InlineData("\"v\": 1,", "\"v\": \"1\",")]
    [InlineData("\"v\": 1,", "\"v\": 1.0,")]
    [InlineData("\"v\": 1,", "\"v\": 2,")]
    [InlineData("\"unpushed_count\": 3", "\"unpushed_count\": \"3\"")]
    [InlineData("\"unpushed_count\": 3", "\"unpushed_count\": 1e1")]
    [InlineData("\"unpushed_count\": 3", "\"unpushed_count\": 1")]
    [InlineData("\"uncommitted_count\": 1", "\"uncommitted_count\": 1000001")]
    [InlineData("\"unchecked\": true", "\"unchecked\": false")]
    [InlineData("\"exec\": 1", "\"exec\": -2")]
    [InlineData("\"leftovers\": [", "\"leftovers\": [1, ")]
    [InlineData("\"left\": [\"tools\"", "\"left\": [\"tools\", \"tools\"")]
    [InlineData("\"left\": [\"tools\"", "\"left\": [\"the-disk\"")]
    [InlineData("\"host_reported\": \"present\"", "\"host_reported\": \"yes\"")]
    [InlineData("\"written_at\": \"2030-12-01T10:30:00Z\"", "\"written_at\": \"2030-12-01 10:30:00\"")]
    [InlineData("\"written_at\": \"2030-12-01T10:30:00Z\"", "\"written_at\": \"2030-13-41T10:30:00Z\"")]
    [InlineData("\"workers_root\": \"C:\\\\sb-workers\\\\sb-office2\"", "\"workers_root\": \"sb-workers\"")]
    [InlineData("\"home\": \"C:\\\\ProgramData\\\\strugglebus\\\\host\\\\sb-office2\"", "\"home\": \"C:\\\\Users\\\\sb-office2\"")]
    [InlineData("\"account\": \"sb-office2\"", "\"account\": [\"sb-office2\"]")]
    [InlineData("\"sid\": \"S-1-5-21", "\"sid\": \"X-1-5-21")]
    [InlineData("\"remote\": \"https://github.com/example/widgets\"", "\"remote\": 7")]
    [InlineData("\"branch\": \"feature/tidy\"", "\"branch\": \"feature/../tidy\"")]
    [InlineData("\"folder\": \"app1\"", "\"folder\": \"..\\\\app1\"")]
    [InlineData("\"source\": \"host-reported\", \"unchecked\"", "\"source\": \"the-admin\", \"unchecked\"")]
    [InlineData("\"unsaved\": [", "\"unsaved\": [1, ")]
    [InlineData("\"isolation\": {\"exec\": 1, \"info\": 2}", "\"isolation\": [1, 2]")]
    public void AValueOfTheWrongTypeOrFormIsRefused(string from, string to)
    {
        var text = Text();
        Assert.Contains(from, text);
        Assert.StartsWith("This report can't be imported: ", Refusal(text.Replace(from, to)));
    }

    [Fact]
    public void ARemovalThatWasNotNormalIsRefused() =>
        Assert.Contains("isn't from a normal removal", Refusal(Text(mode: "lost")));

    [Fact]
    public void LocalRemovalIsExactlyTheEightStepsInOrderWithKnownOutcomes()
    {
        Assert.Contains("eight steps in their order", Refusal(Text(local: LocalJson().Replace("\"stopped\"", "\"started\""))));
        Assert.Contains("eight steps in their order", Refusal(Text(local: string.Join(",\n", LocalJson().Split(",\n").Take(7)))));
        Assert.Contains("holds more than 8", Refusal(Text(local: LocalJson() + ",\n" + LocalJson().Split(",\n")[0])));
        Assert.Contains("isn't done, failed or skipped", Refusal(Text(local: LocalJson("maybe"))));
        Assert.StartsWith("This report can't be imported", Refusal(Text(local: LocalJson().Replace("still loaded", "still\\u0007loaded"))));
    }

    [Fact]
    public void TheFileIsReadAsBoundedUtf8JsonWithOneObjectAndNoNameTwice()
    {
        var good = Text();
        Assert.Equal(Read(good).Account, HostReportLogic.Read([0xEF, 0xBB, 0xBF, .. Bytes(good)]).Account);
        Assert.Contains("names one field twice", Refusal(good.Replace("\"v\": 1,", "\"v\": 1,\n  \"v\": 1,")));
        Assert.Contains("names one field twice", Refusal(Text(isolation: "{\"exec\": 1, \"exec\": 1, \"info\": 2}")));
        Assert.Contains("well-formed JSON", Refusal(good.Replace("\"v\": 1,", "\"v\": NaN,")));
        Assert.Contains("well-formed JSON", Refusal(good.Replace("\"v\": 1,", "\"v\": Infinity,")));
        Assert.Contains("well-formed JSON", Refusal(good + "{}"));
        Assert.Contains("well-formed JSON", Refusal(good.Replace("\"v\": 1,", "// a comment\n  \"v\": 1,")));
        Assert.Contains("well-formed JSON", Refusal(Text(leftovers: "[[[\"deep\"]]]")));
        Assert.Contains("isn't UTF-8", Assert.Throws<InvalidOperationException>(() => HostReportLogic.Read([.. Bytes(good)[..^2], 0xC3, 0x28])).Message);
        Assert.Contains("isn't UTF-8", Assert.Throws<InvalidOperationException>(() => HostReportLogic.Read([0xFF, 0xFE, .. Encoding.Unicode.GetBytes(good)])).Message);
        Assert.Contains("bigger than 1 MB", Assert.Throws<InvalidOperationException>(() => HostReportLogic.Read(new byte[HostReportLogic.MaxBytes + 1])).Message);
    }

    [Fact]
    public void ListsAreCappedAtTheScriptsLimitsAndTheBussPerRecordLimit()
    {
        string Folders(int count) => string.Join(",\n", Enumerable.Range(1, count).Select(n => $$"""{"folder": "w{{n}}", "source": "host-reported", "unchecked": true}"""));
        Assert.Equal(32, Read(Text(unsaved: Folders(32))).Unsaved.Count);
        Assert.Contains("at most 32 unsaved-work summaries", Refusal(Text(unsaved: Folders(33))));
        Assert.Contains("holds more than 256", Refusal(Text(unsaved: Folders(257))));
        var ids = string.Join(", ", Enumerable.Range(0, 33).Select(n => $"\"{n:x40}\""));
        Assert.Contains("holds more than 32", Refusal(Text(unsaved: $$"""{"folder": "a", "source": "host-reported", "unpushed_count": 33, "unpushed": [{{ids}}], "uncommitted_count": 0}""")));
        Assert.Contains("one unpushed commit twice",
            Refusal(Text(unsaved: $$"""{"folder": "a", "source": "host-reported", "unpushed_count": 2, "unpushed": ["{{IdB}}", "{{IdB}}"], "uncommitted_count": 0}""")));
    }

    [Fact]
    public void ReadFileChecksTheSizeBeforeReadingAndReadsTheExactBytes()
    {
        var folder = Directory.CreateTempSubdirectory("sb-report-");
        try
        {
            var path = Path.Combine(folder.FullName, "offboard-report-sb-office2-20301201T103000Z.json");
            File.WriteAllBytes(path, Bytes(Text()));
            Assert.Equal(Bytes(Text()), HostReportLogic.ReadFile(path));

            using (var big = File.Create(path)) big.SetLength(HostReportLogic.MaxBytes + 1);
            Assert.Contains("bigger than 1 MB", Assert.Throws<InvalidOperationException>(() => HostReportLogic.ReadFile(path)).Message);
        }
        finally
        {
            folder.Delete(recursive: true);
        }
    }

    // ---- The confirmation code ----------------------------------------------------------------

    [Fact]
    public void TheCodeIsTheFirstEightHexDigitsOfTheSha256OfTheExactBytes()
    {
        Assert.Equal("BA7816BF", HostReportLogic.Code(Encoding.ASCII.GetBytes("abc")));
        var lf = Bytes(Text());
        var crlf = Bytes(Text().Replace("\n", "\r\n"));
        var report = HostReportLogic.Read(lf);
        Assert.Equal(HostReportLogic.Code(lf), report.Code);
        Assert.Matches("^[0-9A-F]{8}$", report.Code);

        var copy = HostReportLogic.Read(crlf);
        Assert.NotEqual(report.Code, copy.Code);
        Assert.Contains("changed its line endings", HostReportLogic.CodeProblem(copy.Code, report.Code));
        Assert.Contains("changed its line endings", HostReportLogic.CodeProblem(HostReportLogic.Read([0xEF, 0xBB, 0xBF, .. lf]).Code, report.Code));
        Assert.Null(HostReportLogic.CodeProblem(report.Code, report.Code.ToLowerInvariant()));
        Assert.Null(HostReportLogic.CodeProblem(report.Code, ""));
    }

    // ---- Binding it to this removal ---------------------------------------------------------

    [Fact]
    public void TheReportMustBeThisRemovalsAccountAndRecentAndTheOnlyOne()
    {
        var report = Read(Text());
        Assert.Null(HostReportLogic.BindProblem(report, Record(), Now));
        Assert.Equal(HostReportLogic.NoAccountOnRecord, HostReportLogic.BindProblem(report, Record(account: "", sid: ""), Now));
        Assert.Equal(HostReportLogic.NoAccountOnRecord, HostReportLogic.BindProblem(report, Record(account: ""), Now));
        Assert.Equal(HostReportLogic.NoAccountOnRecord, HostReportLogic.BindProblem(report, Record(sid: ""), Now));
        Assert.Null(HostReportLogic.BindProblem(report, Record(account: "SB-OFFICE2"), Now));
        Assert.Contains("is for account sb-office2", HostReportLogic.BindProblem(report, Record(account: "sb-office3"), Now));
        Assert.Contains("another Windows account", HostReportLogic.BindProblem(report, Record(sid: Sid[..^1] + "2"), Now));
        Assert.Contains("before this removal started", HostReportLogic.BindProblem(report, Record(started: report.WrittenAt), Now));
        Assert.Contains("doesn't say when it started", HostReportLogic.BindProblem(report, Record() with { StartedAt = null }, Now));
        Assert.Contains("in the future", HostReportLogic.BindProblem(report, Record(), report.WrittenAt - TimeSpan.FromMinutes(11)));
        Assert.Null(HostReportLogic.BindProblem(report, Record(), report.WrittenAt - TimeSpan.FromMinutes(9)));
        Assert.Null(HostReportLogic.BindProblem(report, Record(), report.WrittenAt + TimeSpan.FromDays(7)));
        Assert.Contains("more than 7 days old", HostReportLogic.BindProblem(report, Record(), report.WrittenAt + TimeSpan.FromDays(7.01)));
        Assert.Equal(HostReportLogic.AlreadyImported, HostReportLogic.BindProblem(report, HostRemovalLogic.With(Record(), "leftovers-check", "done"), Now));
        Assert.Equal(HostRemovalLogic.RecordFinished,
            HostReportLogic.BindProblem(report, Record() with { Finished = new RemovalFinish("NONE", []) }, Now));
        Assert.Equal(HostReportLogic.WayBHasNoReport, HostReportLogic.BindProblem(report, Record() with { Mode = RemovalMode.Lost }, Now));
    }

    // ---- What is posted ---------------------------------------------------------------------

    [Fact]
    public void ThePostsAreWhatTheBusTakesWithNoFolderNameAndNoNote()
    {
        var bodies = HostReportLogic.Bodies(Read(Text())).Select(body => body.ToJsonString()).ToList();

        Assert.Equal(
        [
            $$$"""{"step":"unsaved-work","outcome":"done","detail":{"source":"host-reported","remote":"https://github.com/example/widgets","branch":"feature/tidy","head":"{{{HeadA}}}","unpushed_count":3,"unpushed":["{{{IdB}}}","{{{IdC}}}"],"uncommitted_count":1}}""",
            """{"step":"unsaved-work","outcome":"done","detail":{"source":"host-reported","unchecked":true}}""",
            $$$"""{"step":"unsaved-work","outcome":"done","detail":{"source":"admin-checked","finding":"differs","branch":"main","head":"{{{HeadA}}}"}}""",
            """{"step":"unsaved-work","outcome":"done","detail":{"source":"admin-checked","finding":"refused:other"}}""",
            """{"step":"unsaved-work","outcome":"done","detail":{"source":"host-reported","unpushed_count":0,"unpushed":[],"uncommitted_count":2}}""",
            """{"step":"local-removal","outcome":"done","detail":"stopped"}""",
            """{"step":"local-removal","outcome":"done","detail":"task"}""",
            """{"step":"local-removal","outcome":"done","detail":"workers"}""",
            """{"step":"local-removal","outcome":"done","detail":"home"}""",
            """{"step":"local-removal","outcome":"done","detail":"machine-records"}""",
            """{"step":"local-removal","outcome":"skipped","detail":"profile"}""",
            """{"step":"local-removal","outcome":"done","detail":"user-rights"}""",
            """{"step":"local-removal","outcome":"done","detail":"account"}""",
            """{"step":"leftovers-check","outcome":"failed"}"""
        ], bodies);
        Assert.DoesNotContain(bodies, body => body.Contains("folder") || body.Contains("note") || body.Contains("isolation") || body.Contains("credential"));
    }

    [Fact]
    public void AnEmptyRemoteBranchOrHeadIsLeftOutOfThePost()
    {
        var report = Read(Text(unsaved: """
            {"folder": "a", "source": "host-reported", "remote": "", "branch": "", "head": "", "unpushed_count": 0, "unpushed": [], "uncommitted_count": 0},
            {"folder": "b", "source": "admin-checked", "finding": "detached", "branch": "", "head": ""}
            """));

        Assert.Equal(
        [
            """{"step":"unsaved-work","outcome":"done","detail":{"source":"host-reported","unpushed_count":0,"unpushed":[],"uncommitted_count":0}}""",
            """{"step":"unsaved-work","outcome":"done","detail":{"source":"admin-checked","finding":"detached"}}"""
        ], HostReportLogic.UnsavedBodies(report).Select(body => body.ToJsonString()));
        Assert.StartsWith("This report can't be imported", Refusal(Text(unsaved: """{"folder": "a", "source": "admin-checked", "finding": "detached", "head": 0}""")));
    }

    [Theory]
    [InlineData("https://github.com/example/widgets/")]
    [InlineData("https://GitHub.com/example/widgets")]
    [InlineData("https://github.com//example/widgets")]
    [InlineData("git@github.com:example/widgets")]
    public void ARemoteNotInTheBusesFormIsLeftOutAndTheRestImports(string remote)
    {
        var report = Read(Text().Replace("https://github.com/example/widgets", remote));

        Assert.Equal(
            $$$"""{"step":"unsaved-work","outcome":"done","detail":{"source":"host-reported","branch":"feature/tidy","head":"{{{HeadA}}}","unpushed_count":3,"unpushed":["{{{IdB}}}","{{{IdC}}}"],"uncommitted_count":1}}""",
            HostReportLogic.UnsavedBodies(report).First().ToJsonString());
        Assert.Equal(5, report.Unsaved.Count);
    }

    [Fact]
    public void WithNoFoldersAndNoLeftoversUnsavedWorkIsSkippedAndTheCheckDone()
    {
        var report = Read(Text(unsaved: "", leftovers: "", left: ""));
        var bodies = HostReportLogic.Bodies(report).Select(body => body.ToJsonString()).ToList();

        Assert.Equal("""{"step":"unsaved-work","outcome":"skipped"}""", bodies[0]);
        Assert.Equal("""{"step":"leftovers-check","outcome":"done"}""", bodies[^1]);
        Assert.Equal(10, bodies.Count);
        Assert.Empty(HostReportLogic.LeftFor(report));
        Assert.Equal(["tools", "profile-loaded"], HostReportLogic.LeftFor(Read(Text(left: "\"profile-loaded\", \"tools\""))));
        Assert.Equal("", HostReportLogic.LeftoversNote(report));
        Assert.Contains("unsaved-work: skipped, no worker folders", HostReportLogic.Review(report, Record()));
        Assert.Contains("left: nothing", HostReportLogic.Review(report, Record()));
    }

    // ---- What is shown ----------------------------------------------------------------------

    [Fact]
    public void TheReviewShowsTheCodeToCompareAndWhatWillBePosted()
    {
        var report = Read(Text());
        var review = HostReportLogic.Review(report, Record());

        Assert.Contains($"Confirmation code worked out from the file: {report.Code}", review);
        Assert.Contains("unsaved-work: 5 summaries, without folder names", review);
        Assert.Contains("leftovers-check: failed, 1 found (shown here, not posted)", review);
        Assert.Contains($"finishes the record with code {report.Code}, left: tools, profile-loaded.", review);
        Assert.Contains("1 summary,", HostReportLogic.Review(Read(Text(unsaved: """{"folder": "a", "source": "host-reported", "unchecked": true}""")), Record()));
        Assert.Equal("From the host's report: unsaved-work: 5 summaries, without folder names.", HostReportLogic.UnsavedNote(report));
        Assert.Equal(HostReportLogic.HostCouldNotReport, HostReportLogic.UnsavedNote(Read(Text(hostReported: "missing"))));
        Assert.Equal("Leftovers: isolation-exec:1.", HostReportLogic.LeftoversNote(report));
    }

    [Fact]
    public void IsolationAndCredentialManagerAreShownAsPlainText()
    {
        Assert.Contains("Isolation check: 1 exec finding, 2 info findings.", HostReportLogic.Info(Read(Text())));
        Assert.Contains("Isolation check: 0 exec findings, 1 info finding.", HostReportLogic.Info(Read(Text(isolation: "{\"exec\": 0, \"info\": 1}"))));
        Assert.Contains("couldn't run (exec couldn't run, info 0)", HostReportLogic.Info(Read(Text(isolation: "{\"exec\": -1, \"info\": 0}"))));
        Assert.Contains("didn't run", HostReportLogic.Info(Read(Text(isolation: "null", leftovers: ""))));
        Assert.Contains("Leftovers: none.", HostReportLogic.Info(Read(Text(leftovers: ""))));
        Assert.Contains("Credential Manager: in the profile: removed with it", HostReportLogic.Info(Read(Text())));
        Assert.Equal("ab", HostReportLogic.Clean("a\u0007\u202Eb\u2028", 10));
        Assert.Equal("abc…", HostReportLogic.Clean("abcdef", 3));
        Assert.Contains("already has the host's report (confirmation code 0A1B2C3D)", HostReportLogic.AlreadyImportedWith("0A1B2C3D"));
    }
}
