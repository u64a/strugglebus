namespace StruggleBusMonitor.Tests;

/// <summary>Pinning a host's sign-in key: by agent id, confirmed against the installer's printout, never used once it changes.</summary>
public sealed class HostKeyPinsTests
{
    private static readonly DateTimeOffset Now = DateTimeOffset.Parse("2026-11-30T10:00:00Z");

    // contracts/sealed-signin/vector.json's host key, and a second key for a host installed again.
    private static readonly byte[] KeyA = Convert.FromHexString("07a37cbc142093c8b755dc1b10e86cb426374ad16aa853ed0bdfc0b2b86d1c7c");
    private static readonly byte[] KeyB = Enumerable.Range(1, 32).Select(index => (byte)index).ToArray();
    private const string FingerprintA = "SHA256:qqj/9wO1CyKX9PbhNQj3JCDZb9Aeu4TLB0RJyq72QEE";

    private static HostSignInKey Reported(byte[] key) => new(Convert.ToBase64String(key), SealedToken.Fingerprint(key));

    private static readonly Dictionary<string, HostKeyPin> None = new(StringComparer.Ordinal);

    [Fact]
    public void TheFirstTimeAKeyIsNewAndConfirmingPinsItByAgentIdAgainstTheInstallersPrintout()
    {
        var check = HostKeyPins.Check("a-1", Reported(KeyA), None);

        Assert.Equal(HostKeyState.New, check.State);
        Assert.Equal(KeyA, check.Key);
        Assert.Equal(FingerprintA, check.Fingerprint);
        Assert.Null(check.Pin);

        var pins = HostKeyPins.Pin(None, "a-1", check.Fingerprint, Now);
        Assert.Equal(new HostKeyPin("a-1", FingerprintA, Now, "installer-printout"), pins["a-1"]);
        Assert.Empty(None);
    }

    [Fact]
    public void AMatchingKeyIsPinnedAndUsed()
    {
        var pins = HostKeyPins.Pin(None, "a-1", FingerprintA, Now);

        var check = HostKeyPins.Check("a-1", Reported(KeyA), pins);

        Assert.Equal(HostKeyState.Pinned, check.State);
        Assert.Equal(KeyA, check.Key);
    }

    [Fact]
    public void AChangedKeyIsRefusedUntilConfirmedAgain()
    {
        var pins = HostKeyPins.Pin(None, "a-1", FingerprintA, Now);

        var check = HostKeyPins.Check("a-1", Reported(KeyB), pins);
        Assert.Equal(HostKeyState.Changed, check.State);
        Assert.Equal(FingerprintA, check.Pin!.Fingerprint);

        var again = HostKeyPins.Pin(pins, "a-1", check.Fingerprint, Now.AddDays(1));
        Assert.Equal(HostKeyState.Pinned, HostKeyPins.Check("a-1", Reported(KeyB), again).State);
        Assert.Equal(HostKeyState.Changed, HostKeyPins.Check("a-1", Reported(KeyA), again).State);
        Assert.Single(again);
    }

    [Fact]
    public void AHostThatReportsNoKeyCannotBeSentAToken()
    {
        Assert.Equal(HostKeyState.NoKey, HostKeyPins.Check("a-1", null, None).State);
        Assert.Equal(HostKeyState.NoKey, HostKeyPins.Check("a-1", new HostSignInKey("", ""), None).State);
        Assert.Contains("has not reported a sign-in key", HostKeyPins.NoKeyText("box1 (host-box1-host)"));
        Assert.Contains("Install it again with a current installer", HostKeyPins.NoKeyText("box1 (host-box1-host)"));
    }

    [Fact]
    public void AReportedFingerprintThatIsNotTheKeysIsRefusedBeforeAnyPinIsLookedAt()
    {
        var pins = HostKeyPins.Pin(None, "a-1", FingerprintA, Now);

        // The host claims the pinned fingerprint for another key.
        Assert.Equal(HostKeyState.NotItsKey, HostKeyPins.Check("a-1", new HostSignInKey(Convert.ToBase64String(KeyB), FingerprintA), pins).State);
        Assert.Equal(HostKeyState.NotItsKey, HostKeyPins.Check("a-1", new HostSignInKey("not base64!", FingerprintA), pins).State);
        Assert.Equal(HostKeyState.NotItsKey, HostKeyPins.Check("a-1", new HostSignInKey(Convert.ToBase64String(new byte[31]), SealedToken.Fingerprint(new byte[31])), pins).State);
        Assert.Empty(HostKeyPins.Check("a-1", new HostSignInKey(Convert.ToBase64String(KeyB), FingerprintA), pins).Key);
        Assert.Contains("does not match the key itself", HostKeyPins.NotItsKeyText("host-box1-host"));
    }

    [Fact]
    public void ARenamedHostKeepsItsPinAndANewAgentWithAnOldNameDoesNotInheritOne()
    {
        // Pinned under the agent id; the name the host goes by is not part of it.
        var pins = HostKeyPins.Pin(None, "a-1", FingerprintA, Now);

        Assert.Equal(HostKeyState.Pinned, HostKeyPins.Check("a-1", Reported(KeyA), pins).State);
        Assert.Equal(HostKeyState.New, HostKeyPins.Check("a-2", Reported(KeyA), pins).State);
        Assert.Equal(HostKeyState.New, HostKeyPins.Check("A-1", Reported(KeyA), pins).State);
    }

    [Fact]
    public void TheQuestionsShowTheFingerprintAndSayWhatToCompareItWith()
    {
        var first = HostKeyPins.Question("box1 (host-box1-host)", HostKeyPins.Check("a-1", Reported(KeyA), None));
        Assert.Contains("box1 (host-box1-host)", first);
        Assert.Contains(FingerprintA, first);
        Assert.Contains("Does this match the sign-in key fingerprint the installer printed on that PC?", first);

        var changed = HostKeyPins.Question("host-box1-host", HostKeyPins.Check("a-1", Reported(KeyB), HostKeyPins.Pin(None, "a-1", FingerprintA, Now)));
        Assert.StartsWith("Host host-box1-host's sign-in key has changed.", changed);
        Assert.Contains("This happens when a host is installed again", changed);
        Assert.Contains("the new installer printed", changed);
        Assert.Contains(FingerprintA, changed);
        Assert.Contains(SealedToken.Fingerprint(KeyB), changed);
        Assert.Equal("Confirm the sign-in key of host-box1-host", HostKeyPins.HelloPrompt("host-box1-host"));
    }

    [Fact]
    public void PinsAreKeptAsTextAndAnythingUnreadableIsNoPins()
    {
        var pins = HostKeyPins.Pin(HostKeyPins.Pin(None, "b-2", FingerprintA, Now), "a-1", FingerprintA, Now);

        var text = HostKeyPins.Serialize(pins);
        Assert.Equal(pins, HostKeyPins.Deserialize(text));
        Assert.True(text.IndexOf("a-1", StringComparison.Ordinal) < text.IndexOf("b-2", StringComparison.Ordinal));

        Assert.Empty(HostKeyPins.Deserialize(""));
        Assert.Empty(HostKeyPins.Deserialize("{not json"));
        Assert.Empty(HostKeyPins.Deserialize("null"));
        Assert.Empty(HostKeyPins.Deserialize("""[{"AgentId":"","Fingerprint":"x","ConfirmedAt":"2026-11-30T10:00:00Z","ConfirmedAgainst":"installer-printout"}]"""));
    }
}
