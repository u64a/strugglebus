using System.Net;
using System.Net.Http;

namespace StruggleBusMonitor.Tests;

/// <summary>Where the Host tools page may fetch from, with a recorded handler: no test reaches the internet.</summary>
public sealed class ToolSourcesTests
{
    private sealed class Recorded(Func<HttpRequestMessage, HttpResponseMessage> answer) : HttpMessageHandler
    {
        public List<Uri> Asked { get; } = [];

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            Asked.Add(request.RequestUri!);
            return Task.FromResult(answer(request));
        }
    }

    private static HttpResponseMessage Body(byte[] bytes) => new(HttpStatusCode.OK) { Content = new ByteArrayContent(bytes) };

    private static HttpResponseMessage Redirect(string? to)
    {
        var response = new HttpResponseMessage(HttpStatusCode.Found);
        if (to is not null) response.Headers.Location = new Uri(to, UriKind.RelativeOrAbsolute);
        return response;
    }

    private static readonly Uri GalleryPackage = new("https://www.powershellgallery.com/api/v2/package/Pester/5.7.1");

    [Theory]
    [InlineData("https://pypi.org/pypi/pyyaml/json")]
    [InlineData("https://files.pythonhosted.org/packages/x.whl")]
    [InlineData("https://www.powershellgallery.com/api/v2/Search()")]
    public void TheThreeSourcesOverHttpsAreAllowed(string address) => Assert.Null(ToolSourceRules.AddressProblem(new Uri(address)));

    [Theory]
    [InlineData("http://pypi.org/pypi/pyyaml/json")]
    [InlineData("https://pypi.org:8443/pypi/pyyaml/json")]
    [InlineData("https://user@pypi.org/pypi/pyyaml/json")]
    [InlineData("https://cdn.powershellgallery.com/packages/pester.5.7.1.nupkg")]
    [InlineData("https://example.com/x.whl")]
    public void AnythingElseIsRefusedInWords(string address) =>
        Assert.Equal(
            $"The app fetches tools only from www.powershellgallery.com, pypi.org, files.pythonhosted.org over https, so it does not fetch {new Uri(address)}.",
            ToolSourceRules.AddressProblem(new Uri(address)));

    [Fact]
    public async Task TheGallerysOneRedirectToItsDownloadsHostIsFollowed()
    {
        var handler = new Recorded(request => request.RequestUri!.Host == "www.powershellgallery.com"
            ? Redirect("https://cdn.powershellgallery.com/packages/pester.5.7.1.nupkg")
            : Body([1, 2, 3]));

        var bytes = await new HttpToolSources(handler).GetAsync(GalleryPackage, 10, CancellationToken.None);

        Assert.Equal([1, 2, 3], bytes);
        Assert.Equal("cdn.powershellgallery.com", ToolSourceRules.GalleryDownloads);
        Assert.Equal([GalleryPackage, new Uri("https://cdn.powershellgallery.com/packages/pester.5.7.1.nupkg")], handler.Asked);
    }

    [Theory]
    [InlineData("https://www.powershellgallery.com/api/v2/package/Pester/5.7.1", "https://evil.example/pester.nupkg", "www.powershellgallery.com redirected to https://evil.example/pester.nupkg, which is not a source")]
    [InlineData("https://www.powershellgallery.com/api/v2/package/Pester/5.7.1", "http://cdn.powershellgallery.com/p.nupkg", "redirected to http://cdn.powershellgallery.com/p.nupkg")]
    [InlineData("https://pypi.org/pypi/pyyaml/json", "https://cdn.powershellgallery.com/p.nupkg", "pypi.org redirected to https://cdn.powershellgallery.com/p.nupkg")]
    [InlineData("https://pypi.org/pypi/pyyaml/json", null, "does not say where to")]
    public async Task AnyOtherRedirectIsRefusedNamingWhereItPointed(string from, string? to, string words)
    {
        var handler = new Recorded(_ => Redirect(to));

        var error = await Assert.ThrowsAsync<InvalidOperationException>(() => new HttpToolSources(handler).GetAsync(new Uri(from), 10, CancellationToken.None));

        Assert.Contains(words, error.Message);
        Assert.Single(handler.Asked);
    }

    [Fact]
    public async Task ASecondRedirectIsRefused()
    {
        var handler = new Recorded(_ => Redirect("https://cdn.powershellgallery.com/again"));

        var error = await Assert.ThrowsAsync<InvalidOperationException>(() => new HttpToolSources(handler).GetAsync(GalleryPackage, 10, CancellationToken.None));

        Assert.Equal("cdn.powershellgallery.com redirected again. The app follows one redirect only, so nothing was fetched.", error.Message);
    }

    [Fact]
    public async Task AnAddressOffTheListIsNeverAsked()
    {
        var handler = new Recorded(_ => Body([1]));

        await Assert.ThrowsAsync<InvalidOperationException>(() => new HttpToolSources(handler).GetAsync(new Uri("https://example.com/"), 10, CancellationToken.None));

        Assert.Empty(handler.Asked);
    }

    [Fact]
    public async Task MissingFailingAndOversizedAnswersAreRefusedInWords()
    {
        var address = new Uri("https://pypi.org/pypi/nothing/json");
        var missing = await Assert.ThrowsAsync<ToolNotFoundException>(() => new HttpToolSources(new Recorded(_ => new HttpResponseMessage(HttpStatusCode.NotFound))).GetAsync(address, 10, CancellationToken.None));
        var failing = await Assert.ThrowsAsync<InvalidOperationException>(() => new HttpToolSources(new Recorded(_ => new HttpResponseMessage(HttpStatusCode.BadGateway))).GetAsync(address, 10, CancellationToken.None));
        var large = await Assert.ThrowsAsync<InvalidOperationException>(() => new HttpToolSources(new Recorded(_ => Body(new byte[11]))).GetAsync(address, 10, CancellationToken.None));

        Assert.Equal("pypi.org has nothing at /pypi/nothing/json.", missing.Message);
        Assert.Equal("pypi.org answered 502 for /pypi/nothing/json. Try again later.", failing.Message);
        Assert.Equal("pypi.org sent more than 10 bytes for /pypi/nothing/json, so it was not used.", large.Message);
        Assert.Equal(new byte[10], await new HttpToolSources(new Recorded(_ => Body(new byte[10]))).GetAsync(address, 10, CancellationToken.None));
    }
}
