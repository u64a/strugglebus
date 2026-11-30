using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;

namespace StruggleBusMonitor;

/// <summary>A token sealed to one host: the two fields a sign-in command carries, both base64.</summary>
internal sealed record SealedSecret(string Epk, string Ct);

/// <summary>Why nothing was sealed, in the operator's words. Never carries the token or any key.</summary>
internal sealed class SealRefusedException(string message) : Exception(message);

/// <summary>
/// A token sealed so only one worker host can open it (worker-host/docs/app-host-integration.md,
/// section 4a; the host's side is worker-host/workerhost/sealed.py). The bus only ever carries the
/// ciphertext:
/// <code>
/// shared = X25519(a one-off private key, the host's public key)        refused if all zero
/// key    = HKDF-SHA256(shared, salt = epk || host public key, info, 32 bytes)
/// aad    = UTF-8 of "&lt;host agent name&gt;\n&lt;command nonce&gt;"   so it opens for no other host or command
/// ct     = base64(IV (12) || AES-256-GCM(key, IV, token, aad) || tag (16))
/// </code>
/// The info text names the kind of token, so another kind can be sealed later under its own.
/// X25519 is Windows' own (CNG, through <see cref="Curve25519"/>); HKDF and AES-GCM are .NET's.
/// Nothing here is shown to anyone or written anywhere.
/// </summary>
internal static class SealedToken
{
    /// <summary>The info text for a Claude setup token. The host opens it under exactly this.</summary>
    public const string ClaudeInfo = "strugglebus-claude-token v1";

    /// <summary>The info text for a fine-grained GitHub token. The host picks it from the verb, sign-in-github-token.</summary>
    public const string GitHubInfo = "strugglebus-github-token v1";

    /// <summary>The host's limit for a sealed token. A Claude setup token is about 108 characters.</summary>
    public const int MaxToken = 512;
    public const int KeySize = Curve25519.KeySize;
    public const int IvSize = 12;
    public const int TagSize = 16;

    public const string Empty = "The token box is empty. Paste the token, then send it.";
    public const string TooLong = "That is longer than any token this app sends (512 characters at most). Check you copied only the token. Nothing was sent.";
    public const string NotPrintable =
        "The token holds a space, a line break or a character that is not plain text. A Claude token is one line of letters, digits and punctuation: check you copied only the token. Nothing was sent.";
    public const string LowOrderKey =
        "The host's key is not a usable key (a token sealed to it could be opened by anyone), so nothing was sealed or sent. Do not confirm this key: install the host again with a current installer.";
    public const string NotAKey = "The host's key is not 32 bytes, so nothing was sealed or sent.";

    /// <summary>
    /// Throws, in words, unless the token is something a host would keep: 1 to 512 bytes of
    /// printable ASCII with no space. Checked before anything is sealed.
    /// </summary>
    public static void RequireToken(ReadOnlySpan<byte> token)
    {
        if (token.IsEmpty) throw new SealRefusedException(Empty);
        if (token.Length > MaxToken) throw new SealRefusedException(TooLong);
        // The host strips and then refuses any whitespace, so a space is refused here too, not sent to fail there.
        if (token.ContainsAnyExceptInRange((byte)0x21, (byte)0x7E)) throw new SealRefusedException(NotPrintable);
    }

    /// <summary>Seals with a fresh one-off key and a fresh IV, both from the system's cryptographic generator.</summary>
    public static SealedSecret Seal(ReadOnlySpan<byte> token, ReadOnlySpan<byte> hostPublic, string agent, string nonce, string info)
    {
        Span<byte> ephemeral = stackalloc byte[KeySize];
        Span<byte> iv = stackalloc byte[IvSize];
        RandomNumberGenerator.Fill(ephemeral);
        RandomNumberGenerator.Fill(iv);
        try
        {
            return Seal(token, hostPublic, agent, nonce, info, ephemeral, iv);
        }
        finally
        {
            CryptographicOperations.ZeroMemory(ephemeral);
        }
    }

    /// <summary>
    /// The same with the one-off scalar and the IV given: for the fixed vector in the tests only,
    /// as <see cref="SshKeygen.CreateKeyAsync(string, string, string, TimeSpan)"/> takes its runner.
    /// </summary>
    internal static SealedSecret Seal(
        ReadOnlySpan<byte> token, ReadOnlySpan<byte> hostPublic, string agent, string nonce, string info,
        ReadOnlySpan<byte> ephemeral, ReadOnlySpan<byte> iv)
    {
        RequireToken(token);
        if (hostPublic.Length != KeySize) throw new SealRefusedException(NotAKey);
        var epk = Curve25519.PublicKey(ephemeral);
        var key = new byte[KeySize];
        var sealedBytes = new byte[IvSize + token.Length + TagSize];
        try
        {
            Derive(Curve25519.SharedSecret(ephemeral, hostPublic), epk, hostPublic, info, key);
            iv.CopyTo(sealedBytes);
            using var aes = new AesGcm(key, TagSize);
            aes.Encrypt(iv, token, sealedBytes.AsSpan(IvSize, token.Length), sealedBytes.AsSpan(IvSize + token.Length), Aad(agent, nonce));
            return new SealedSecret(Convert.ToBase64String(epk), Convert.ToBase64String(sealedBytes));
        }
        finally
        {
            CryptographicOperations.ZeroMemory(key);
            CryptographicOperations.ZeroMemory(sealedBytes);
        }
    }

    /// <summary>HKDF-SHA256 over the shared secret, bound to exactly this pair of public keys. The secret is wiped here.</summary>
    internal static void Derive(byte[] shared, ReadOnlySpan<byte> epk, ReadOnlySpan<byte> hostPublic, string info, Span<byte> key)
    {
        try
        {
            HKDF.DeriveKey(HashAlgorithmName.SHA256, shared, key, [.. epk, .. hostPublic], Encoding.UTF8.GetBytes(info));
        }
        finally
        {
            CryptographicOperations.ZeroMemory(shared);
        }
    }

    /// <summary>The associated data: the host's agent name and the command's nonce, so it opens for no other host or command.</summary>
    internal static byte[] Aad(string agent, string nonce) => Encoding.UTF8.GetBytes($"{agent}\n{nonce}");

    /// <summary>"SHA256:" and the unpadded base64 of SHA-256 over the key, as the host's installer prints it.</summary>
    public static string Fingerprint(ReadOnlySpan<byte> hostPublic) =>
        "SHA256:" + Convert.ToBase64String(SHA256.HashData(hostPublic)).TrimEnd('=');
}

/// <summary>
/// X25519 (RFC 7748) through Windows' own cryptography: CNG's ECDH on curve25519 in bcrypt.dll,
/// as the host does (worker-host/workerhost/cng.py). .NET's ECDiffieHellman does not offer this
/// curve on Windows. No curve arithmetic is written here, only the calls and CNG's byte layout,
/// which the host measured and this app's tests pin against the shared vector:
/// <list type="bullet">
/// <item>a private key is the RFC's little-endian scalar, stored clamped (CNG refuses one that is not);</item>
/// <item>a public key is the RFC's bytes as they are;</item>
/// <item>the raw shared secret comes out reversed, and is put back before anything uses it.</item>
/// </list>
/// </summary>
internal static class Curve25519
{
    public const int KeySize = 32;
    private const uint PublicMagic = 0x504B4345;  // BCRYPT_ECDH_PUBLIC_GENERIC_MAGIC
    private const uint PrivateMagic = 0x564B4345; // BCRYPT_ECDH_PRIVATE_GENERIC_MAGIC
    private const string PublicBlob = "ECCPUBLICBLOB";
    private const string PrivateBlob = "ECCPRIVATEBLOB";
    private const string RawSecret = "TRUNCATE"; // BCRYPT_KDF_RAW_SECRET

    /// <summary>RFC 7748's clamping, which X25519 applies to any scalar anyway.</summary>
    internal static byte[] Clamp(ReadOnlySpan<byte> scalar)
    {
        if (scalar.Length != KeySize) throw new ArgumentException("An X25519 private key is 32 bytes.", nameof(scalar));
        var clamped = scalar.ToArray();
        clamped[0] &= 248;
        clamped[31] &= 127;
        clamped[31] |= 64;
        return clamped;
    }

    /// <summary>The public key for a private one: X25519(k, 9).</summary>
    public static byte[] PublicKey(ReadOnlySpan<byte> scalar)
    {
        using var provider = Provider.Open();
        using var key = provider.ImportPrivate(scalar);
        var blob = provider.Export(key, PublicBlob);
        return blob[8..(8 + KeySize)];
    }

    /// <summary>The shared secret, in RFC 7748's byte order. Refuses an all-zero one (a low-order public key).</summary>
    public static byte[] SharedSecret(ReadOnlySpan<byte> scalar, ReadOnlySpan<byte> peerPublic)
    {
        using var provider = Provider.Open();
        using var mine = provider.ImportPrivate(scalar);
        using var theirs = provider.ImportPublic(peerPublic);
        var shared = provider.Agree(mine, theirs);
        shared.AsSpan().Reverse(); // CNG gives it reversed
        return RequireNonZero(shared);
    }

    /// <summary>
    /// Refuses an all-zero secret, as the host does. On the Windows measured, CNG already refuses
    /// every low-order key when it is read in, so this is the second guard, not the only one.
    /// </summary>
    internal static byte[] RequireNonZero(byte[] shared)
    {
        if (shared.AsSpan().ContainsAnyExcept((byte)0)) return shared;
        throw new SealRefusedException(SealedToken.LowOrderKey);
    }

    /// <summary>A key blob: magic, key length, then the parts.</summary>
    internal static byte[] Blob(uint magic, params byte[][] parts)
    {
        var blob = new byte[8 + parts.Sum(part => part.Length)];
        BitConverter.TryWriteBytes(blob.AsSpan(0, 4), magic);
        BitConverter.TryWriteBytes(blob.AsSpan(4, 4), KeySize);
        var at = 8;
        foreach (var part in parts)
        {
            part.CopyTo(blob, at);
            at += part.Length;
        }
        return blob;
    }

    /// <summary>Throws unless CNG returned success. Its status is a number, never anything secret.</summary>
    internal static void Check(int status, string what)
    {
        if (status != 0) throw new CryptographicException($"Windows' cryptography refused to {what} (NTSTATUS 0x{status:X8}).");
    }

    /// <summary>CNG's ECDH provider set to curve25519. Closed when disposed.</summary>
    private sealed class Provider : IDisposable
    {
        private readonly nint _handle;

        private Provider(nint handle) => _handle = handle;

        public static Provider Open()
        {
            Check(Native.BCryptOpenAlgorithmProvider(out var handle, "ECDH", null, 0), "open ECDH");
            var provider = new Provider(handle);
            var curve = Encoding.Unicode.GetBytes("curve25519\0");
            try
            {
                Check(Native.BCryptSetProperty(handle, "ECCCurveName", curve, curve.Length, 0), "choose curve25519");
            }
            catch
            {
                provider.Dispose();
                throw;
            }
            return provider;
        }

        public Key ImportPrivate(ReadOnlySpan<byte> scalar)
        {
            var clamped = Clamp(scalar);
            var blob = Blob(PrivateMagic, new byte[KeySize], new byte[KeySize], clamped);
            try
            {
                return Import(PrivateBlob, blob);
            }
            finally
            {
                CryptographicOperations.ZeroMemory(clamped);
                CryptographicOperations.ZeroMemory(blob);
            }
        }

        public Key ImportPublic(ReadOnlySpan<byte> peer)
        {
            if (peer.Length != KeySize) throw new SealRefusedException(SealedToken.NotAKey);
            try
            {
                return Import(PublicBlob, Blob(PublicMagic, peer.ToArray(), new byte[KeySize]));
            }
            catch (CryptographicException)
            {
                // Measured: CNG refuses each of RFC 7748's low-order points here, canonical or not.
                throw new SealRefusedException(SealedToken.LowOrderKey);
            }
        }

        private Key Import(string kind, byte[] blob)
        {
            Check(Native.BCryptImportKeyPair(_handle, 0, kind, out var key, blob, blob.Length, 0), "read a key");
            return new Key(key);
        }

        public byte[] Export(Key key, string kind)
        {
            Check(Native.BCryptExportKey(key.Handle, 0, kind, null, 0, out var size, 0), "export a key");
            var blob = new byte[size];
            Check(Native.BCryptExportKey(key.Handle, 0, kind, blob, blob.Length, out size, 0), "export a key");
            return blob[..size];
        }

        public byte[] Agree(Key mine, Key theirs)
        {
            Check(Native.BCryptSecretAgreement(mine.Handle, theirs.Handle, out var secret, 0), "agree a secret");
            try
            {
                Check(Native.BCryptDeriveKey(secret, RawSecret, 0, null, 0, out var size, 0), "read the secret");
                var shared = new byte[size];
                Check(Native.BCryptDeriveKey(secret, RawSecret, 0, shared, shared.Length, out size, 0), "read the secret");
                return shared;
            }
            finally
            {
                _ = Native.BCryptDestroySecret(secret);
            }
        }

        public void Dispose() => _ = Native.BCryptCloseAlgorithmProvider(_handle, 0);
    }

    /// <summary>A CNG key handle, destroyed when disposed, so no key outlives its one use.</summary>
    private sealed class Key(nint handle) : IDisposable
    {
        public nint Handle { get; } = handle;
        public void Dispose() => _ = Native.BCryptDestroyKey(Handle);
    }

    private static class Native
    {
        private const string Bcrypt = "bcrypt.dll";

        [DllImport(Bcrypt, CharSet = CharSet.Unicode, ExactSpelling = true)]
        public static extern int BCryptOpenAlgorithmProvider(out nint algorithm, string id, string? implementation, uint flags);

        [DllImport(Bcrypt, CharSet = CharSet.Unicode, ExactSpelling = true)]
        public static extern int BCryptSetProperty(nint handle, string property, byte[] input, int inputSize, uint flags);

        [DllImport(Bcrypt, CharSet = CharSet.Unicode, ExactSpelling = true)]
        public static extern int BCryptImportKeyPair(nint algorithm, nint importKey, string blobType, out nint key, byte[] input, int inputSize, uint flags);

        [DllImport(Bcrypt, CharSet = CharSet.Unicode, ExactSpelling = true)]
        public static extern int BCryptExportKey(nint key, nint exportKey, string blobType, byte[]? output, int outputSize, out int resultSize, uint flags);

        [DllImport(Bcrypt, ExactSpelling = true)]
        public static extern int BCryptSecretAgreement(nint privateKey, nint publicKey, out nint secret, uint flags);

        [DllImport(Bcrypt, CharSet = CharSet.Unicode, ExactSpelling = true)]
        public static extern int BCryptDeriveKey(nint secret, string kdf, nint parameters, byte[]? derived, int derivedSize, out int resultSize, uint flags);

        [DllImport(Bcrypt, ExactSpelling = true)]
        public static extern int BCryptDestroySecret(nint secret);

        [DllImport(Bcrypt, ExactSpelling = true)]
        public static extern int BCryptDestroyKey(nint key);

        [DllImport(Bcrypt, ExactSpelling = true)]
        public static extern int BCryptCloseAlgorithmProvider(nint algorithm, uint flags);
    }
}
