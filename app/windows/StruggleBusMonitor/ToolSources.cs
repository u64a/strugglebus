using System.IO;
using System.Net;
using System.Net.Http;

namespace StruggleBusMonitor;

/// <summary>
/// Where the Host tools page fetches from: PyPI and the PowerShell Gallery only. Tests answer
/// with recorded responses, so no test reaches the internet.
/// </summary>
internal interface IToolSources
{
    /// <summary>The bytes at <paramref name="address"/>, at most <paramref name="most"/> of them. Throws, in words, for anything else.</summary>
    Task<byte[]> GetAsync(Uri address, long most, CancellationToken cancellationToken);
}

/// <summary>The rules for what the app may fetch from, kept apart so they can be tested on their own.</summary>
internal static class ToolSourceRules
{
    /// <summary>The only hosts the app fetches from. Nothing else, and only over https.</summary>
    public static readonly IReadOnlyList<string> Hosts = ["www.powershellgallery.com", "pypi.org", "files.pythonhosted.org"];

    /// <summary>
    /// The one redirect followed: the Gallery serves every package by a 302 from
    /// www.powershellgallery.com to this host. One hop, https, this exact host, from the Gallery
    /// only (coordinator's note 32429, pending the security reviewer). The integrity does not rest
    /// on it: the file's SHA-512 is checked against the Gallery's and its sha256 goes in the list.
    /// </summary>
    public const string GalleryDownloads = "cdn.powershellgallery.com";

    public const long MostJson = 64L * 1024 * 1024;
    public const long MostFile = 256L * 1024 * 1024;

    /// <summary>Why the app will not fetch from this address, or null.</summary>
    public static string? AddressProblem(Uri address) =>
        IsHttps(address) && Hosts.Contains(address.Host, StringComparer.Ordinal)
            ? null
            : $"The app fetches tools only from {string.Join(", ", Hosts)} over https, so it does not fetch {address}.";

    /// <summary>Why the app will not follow a redirect from <paramref name="from"/> to <paramref name="to"/>, or null.</summary>
    public static string? RedirectProblem(Uri from, Uri? to)
    {
        if (to is null) return $"{from.Host} answered with a redirect that does not say where to, so nothing was fetched.";
        return from.Host == "www.powershellgallery.com" && IsHttps(to) && to.Host == GalleryDownloads
            ? null
            : $"{from.Host} redirected to {to}, which is not a source the app fetches tools from. Nothing was fetched.";
    }

    private static bool IsHttps(Uri address) =>
        address.IsAbsoluteUri && address.Scheme == Uri.UriSchemeHttps && address.IsDefaultPort && address.UserInfo.Length == 0;
}

/// <summary>The real sources, over https, following no redirect but the Gallery's one.</summary>
internal sealed class HttpToolSources(HttpMessageHandler? handler = null) : IToolSources
{
    private readonly HttpClient _client = new(handler ?? new SocketsHttpHandler { AllowAutoRedirect = false }) { Timeout = TimeSpan.FromMinutes(5) };

    public async Task<byte[]> GetAsync(Uri address, long most, CancellationToken cancellationToken)
    {
        if (ToolSourceRules.AddressProblem(address) is { } problem) throw new InvalidOperationException(problem);
        using var first = await SendAsync(address, cancellationToken);
        return IsRedirect(first.StatusCode)
            ? await FollowAsync(address, first, most, cancellationToken)
            : await BodyAsync(address, first, most, cancellationToken);
    }

    private async Task<byte[]> FollowAsync(Uri address, HttpResponseMessage first, long most, CancellationToken cancellationToken)
    {
        var target = RedirectTarget(address, first);
        using var second = await SendAsync(target, cancellationToken);
        if (IsRedirect(second.StatusCode)) throw new InvalidOperationException($"{target.Host} redirected again. The app follows one redirect only, so nothing was fetched.");
        return await BodyAsync(target, second, most, cancellationToken);
    }

    private static Uri RedirectTarget(Uri address, HttpResponseMessage response)
    {
        var target = response.Headers.Location is { } location ? new Uri(address, location) : null;
        if (ToolSourceRules.RedirectProblem(address, target) is { } refused) throw new InvalidOperationException(refused);
        return target!;
    }

    private Task<HttpResponseMessage> SendAsync(Uri address, CancellationToken cancellationToken) =>
        _client.GetAsync(address, HttpCompletionOption.ResponseHeadersRead, cancellationToken);

    private static bool IsRedirect(HttpStatusCode status) => (int)status is >= 300 and < 400;

    private static async Task<byte[]> BodyAsync(Uri address, HttpResponseMessage response, long most, CancellationToken cancellationToken)
    {
        RequireSuccess(address, response);
        await using var stream = await response.Content.ReadAsStreamAsync(cancellationToken);
        return await CopyAsync(address, stream, most, cancellationToken);
    }

    private static void RequireSuccess(Uri address, HttpResponseMessage response)
    {
        if (response.StatusCode == HttpStatusCode.NotFound) throw new ToolNotFoundException($"{address.Host} has nothing at {address.AbsolutePath}.");
        if (!response.IsSuccessStatusCode) throw new InvalidOperationException($"{address.Host} answered {(int)response.StatusCode} for {address.AbsolutePath}. Try again later.");
    }

    private static async Task<byte[]> CopyAsync(Uri address, Stream stream, long most, CancellationToken cancellationToken)
    {
        using var copy = new MemoryStream();
        var buffer = new byte[81920];
        int read;
        while ((read = await stream.ReadAsync(buffer, cancellationToken)) > 0)
        {
            if (copy.Length + read > most) throw new InvalidOperationException($"{address.Host} sent more than {most:N0} bytes for {address.AbsolutePath}, so it was not used.");
            copy.Write(buffer, 0, read);
        }

        return copy.ToArray();
    }
}

/// <summary>The source has no such package or version.</summary>
internal sealed class ToolNotFoundException(string message) : InvalidOperationException(message);
