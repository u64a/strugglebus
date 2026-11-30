using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace StruggleBusMonitor.Tests;

/// <summary>
/// The Claude token sealed to one host, held to contracts/sealed-signin/vector.json: the host's own
/// code makes and opens these exact bytes, so what the app seals is what the host opens.
/// </summary>
public sealed class SealedTokenTests
{
    private static readonly JsonElement Vector = JsonDocument.Parse(
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "Contracts", "sealed-signin", "vector.json"))).RootElement.Clone();

    private static string Text(string name) => Vector.GetProperty(name).GetString()!;
    private static byte[] Hex(string name) => Convert.FromHexString(Text(name));
    private static byte[] Token => Encoding.ASCII.GetBytes(Text("plaintext"));
    private static byte[] HostPublic => Hex("host_public_hex");

    private static SealedSecret SealVector(byte[]? token = null, string? info = null) => SealedToken.Seal(
        token ?? Token, HostPublic, Text("agent"), Text("nonce"), info ?? SealedToken.ClaudeInfo, Hex("ephemeral_scalar_hex"), Hex("iv_hex"));

    /// <summary>
    /// What the host does (worker-host/workerhost/sealed.py open_sealed), written here for the tests
    /// only: the app never opens a sealed token. Throws when it does not open.
    /// </summary>
    internal static byte[] Open(SealedSecret sealedSecret, byte[] hostScalar, byte[] hostPublic, string agent, string nonce, string info = SealedToken.ClaudeInfo)
    {
        var epk = Convert.FromBase64String(sealedSecret.Epk);
        var blob = Convert.FromBase64String(sealedSecret.Ct);
        var key = new byte[32];
        SealedToken.Derive(Curve25519.SharedSecret(hostScalar, epk), epk, hostPublic, info, key);
        var token = new byte[blob.Length - SealedToken.IvSize - SealedToken.TagSize];
        using var aes = new AesGcm(key, SealedToken.TagSize);
        aes.Decrypt(blob.AsSpan(0, SealedToken.IvSize), blob.AsSpan(SealedToken.IvSize, token.Length), blob.AsSpan(^SealedToken.TagSize), token, SealedToken.Aad(agent, nonce));
        return token;
    }

    [Fact]
    public void TheVectorIsMadeByteForByte()
    {
        var sealedSecret = SealVector();

        Assert.Equal(Text("epk"), sealedSecret.Epk);
        Assert.Equal(Text("ct"), sealedSecret.Ct);
        Assert.Equal(Text("host_fingerprint"), SealedToken.Fingerprint(HostPublic));
        Assert.Equal("strugglebus-claude-token v1", SealedToken.ClaudeInfo);
    }

    [Fact]
    public void CngsPublicKeyIsTheVectorsForItsScalar() =>
        Assert.Equal(HostPublic, Curve25519.PublicKey(Hex("host_scalar_hex")));

    [Fact]
    public void WhatIsSealedOpensWithTheHostsScalar()
    {
        Assert.Equal(Token, Open(SealVector(), Hex("host_scalar_hex"), HostPublic, Text("agent"), Text("nonce")));
        var fresh = SealedToken.Seal(Token, HostPublic, Text("agent"), Text("nonce"), SealedToken.ClaudeInfo);
        Assert.Equal(Token, Open(fresh, Hex("host_scalar_hex"), HostPublic, Text("agent"), Text("nonce")));
    }

    [Fact]
    public void AnotherHostAnotherNonceAnotherInfoOrOneChangedByteDoesNotOpen()
    {
        var sealedSecret = SealVector();
        var scalar = Hex("host_scalar_hex");

        Assert.ThrowsAny<CryptographicException>(() => Open(sealedSecret, scalar, HostPublic, "host-office2-host", Text("nonce")));
        Assert.ThrowsAny<CryptographicException>(() => Open(sealedSecret, scalar, HostPublic, Text("agent"), "0123456789abcdef0123456789abcdee"));
        Assert.ThrowsAny<CryptographicException>(() => Open(sealedSecret, scalar, HostPublic, Text("agent"), Text("nonce"), "strugglebus-github-token v1"));
        var blob = Convert.FromBase64String(sealedSecret.Ct);
        foreach (var at in new[] { 0, SealedToken.IvSize, blob.Length / 2, blob.Length - 1 })
        {
            var changed = (byte[])blob.Clone();
            changed[at] ^= 0x01;
            Assert.ThrowsAny<CryptographicException>(() => Open(sealedSecret with { Ct = Convert.ToBase64String(changed) }, scalar, HostPublic, Text("agent"), Text("nonce")));
        }
    }

    [Fact]
    public void TheInfoTextIsAParameterSoAnotherKindSealsDifferently()
    {
        var other = SealVector(info: "strugglebus-other-token v1");

        Assert.Equal(Text("epk"), other.Epk);
        Assert.NotEqual(Text("ct"), other.Ct);
        Assert.Equal(Token, Open(other, Hex("host_scalar_hex"), HostPublic, Text("agent"), Text("nonce"), "strugglebus-other-token v1"));
    }

    [Fact]
    public void TwoSealsOfTheSameTokenDiffer()
    {
        var first = SealedToken.Seal(Token, HostPublic, Text("agent"), Text("nonce"), SealedToken.ClaudeInfo);
        var second = SealedToken.Seal(Token, HostPublic, Text("agent"), Text("nonce"), SealedToken.ClaudeInfo);

        Assert.NotEqual(first.Epk, second.Epk);
        Assert.NotEqual(Convert.FromBase64String(first.Ct)[..SealedToken.IvSize], Convert.FromBase64String(second.Ct)[..SealedToken.IvSize]);
        Assert.NotEqual(first.Ct, second.Ct);
    }

    /// <summary>
    /// RFC 7748's low-order points, canonical and not (0, 1, the two of order 8, p - 1, p, p + 1,
    /// and 0 with the top bit set): each would give an all-zero secret. Measured on Windows 11:
    /// CNG refuses every one of them as it reads the key in, and the app says so in words.
    /// </summary>
    [Theory]
    [InlineData("0000000000000000000000000000000000000000000000000000000000000000")]
    [InlineData("0100000000000000000000000000000000000000000000000000000000000000")]
    [InlineData("e0eb7a7c3b41b8ae1656e3faf19fc46ada098deb9c32b1fd866205165f49b800")]
    [InlineData("5f9c95bca3508c24b1d0b1559c83ef5b04445cc4581c8e86d8224eddd09f1157")]
    [InlineData("ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f")]
    [InlineData("edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f")]
    [InlineData("eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f")]
    [InlineData("0000000000000000000000000000000000000000000000000000000000000080")]
    public void ALowOrderHostKeyIsRefusedAndNothingIsSealed(string lowOrderHex)
    {
        var error = Assert.Throws<SealRefusedException>(() =>
            SealedToken.Seal(Token, Convert.FromHexString(lowOrderHex), Text("agent"), Text("nonce"), SealedToken.ClaudeInfo));

        Assert.Equal(SealedToken.LowOrderKey, error.Message);
    }

    /// <summary>The second guard, should a Windows build ever let a low-order key through: an all-zero secret is refused.</summary>
    [Fact]
    public void AnAllZeroSharedSecretIsRefused()
    {
        Assert.Equal(SealedToken.LowOrderKey, Assert.Throws<SealRefusedException>(() => Curve25519.RequireNonZero(new byte[32])).Message);
        var one = new byte[32];
        one[31] = 1;
        Assert.Same(one, Curve25519.RequireNonZero(one));
    }

    [Fact]
    public void ATokenThatIsEmptyTooLongOrNotPrintableIsRefusedBeforeAnythingIsSealed()
    {
        Assert.Equal(SealedToken.Empty, Refused([]));
        Assert.Equal(SealedToken.TooLong, Refused(new byte[513].Select(_ => (byte)'a').ToArray()));
        foreach (var bad in new[] { "abc def", "abc\n", "\tabc", "abc\u007f", "abcé" })
            Assert.Equal(SealedToken.NotPrintable, Refused(Encoding.UTF8.GetBytes(bad)));

        SealedToken.RequireToken(new byte[512].Select(_ => (byte)'~').ToArray());
        SealedToken.RequireToken("!"u8);
    }

    private static string Refused(byte[] token) =>
        Assert.Throws<SealRefusedException>(() => SealedToken.Seal(token, HostPublic, Text("agent"), Text("nonce"), SealedToken.ClaudeInfo)).Message;

    [Fact]
    public void AHostKeyThatIsNot32BytesIsRefused() =>
        Assert.Equal(SealedToken.NotAKey, Assert.Throws<SealRefusedException>(() =>
            SealedToken.Seal(Token, new byte[31], Text("agent"), Text("nonce"), SealedToken.ClaudeInfo)).Message);

    [Fact]
    public void AScalarIsClampedAsTheRfcSays()
    {
        var clamped = Curve25519.Clamp(Enumerable.Repeat((byte)0xFF, 32).ToArray());

        Assert.Equal(0xF8, clamped[0]);
        Assert.Equal(0x7F, clamped[31]);
        Assert.Throws<ArgumentException>(() => Curve25519.Clamp(new byte[31]));
    }

    [Fact]
    public void AFailureFromWindowsSaysWhatItRefusedAndNothingElse()
    {
        Curve25519.Check(0, "agree a secret");
        var error = Assert.Throws<CryptographicException>(() => Curve25519.Check(unchecked((int)0xC000000D), "agree a secret"));
        Assert.Equal("Windows' cryptography refused to agree a secret (NTSTATUS 0xC000000D).", error.Message);
    }
}
