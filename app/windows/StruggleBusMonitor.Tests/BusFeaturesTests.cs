namespace StruggleBusMonitor.Tests;

/// <summary>B-131: the App uses a route only when the bus's version is known to have it, or is not known at all.</summary>
public class BusFeaturesTests
{
    [Theory]
    [InlineData("0.2.87", 0, 2, 87)]
    [InlineData(" 1.10.0 ", 1, 10, 0)]
    public void AVersionIsReadAsMajorMinorPatch(string text, int major, int minor, int patch) =>
        Assert.Equal(new BusVersion(major, minor, patch), BusVersion.Parse(text));

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("0.2")]
    [InlineData("0.2.87.1")]
    [InlineData("v0.2.87")]
    [InlineData("0.2.87-dev")]
    [InlineData("0.-2.87")]
    [InlineData("0..87")]
    [InlineData("0.2.99999999999")]
    public void AnythingElseIsAnUnknownVersion(string? text) => Assert.Null(BusVersion.Parse(text));

    [Theory]
    [InlineData("0.2.87", false)]
    [InlineData("0.1.99", false)]
    [InlineData("0.2.88", true)]
    [InlineData("0.2.89", true)]
    [InlineData("0.3.0", true)]
    [InlineData("1.0.0", true)]
    public void AFeatureNeedsItsMinimum(string bus, bool has) =>
        Assert.Equal(has, BusFeatures.Has(BusVersion.Parse(bus), BusFeatures.HumanInvites));

    [Theory]
    [InlineData(null)]
    [InlineData("not a version")]
    public void AnUnknownOrUnparseableVersionBlocksNothing(string? bus)
    {
        var version = BusVersion.Parse(bus);
        Assert.True(BusFeatures.Has(version, BusFeatures.HumanInvites));
        Assert.Null(BusFeatures.TooOld(version, BusFeatures.People, BusFeatures.HumanInvites, BusFeatures.HumanRemoval));
    }

    [Fact]
    public void TheLineNamesWhatIsMissingAndTheBusItNeeds()
    {
        var bus = BusVersion.Parse("0.2.87");

        Assert.Equal("Invites and removing a person need bus 0.2.88 or later. This bus is 0.2.87.",
            BusFeatures.TooOld(bus, BusFeatures.HumanInvites, BusFeatures.HumanRemoval));
        Assert.Equal("Removing a worker host needs bus 0.2.87 or later. This bus is 0.2.86.",
            BusFeatures.TooOld(BusVersion.Parse("0.2.86"), BusFeatures.HostRemoval));
        Assert.Null(BusFeatures.TooOld(bus, BusFeatures.People, BusFeatures.HostRemoval));
    }

    [Fact]
    public void ABusTooOldToRemoveAnyoneOffersRemoveOnNobody()
    {
        var at = DateTimeOffset.UnixEpoch;
        BusHuman[] humans = [new("h1", "chris", "Chris", PeopleLogic.Active, at), new("h3", "alex", "Alex", PeopleLogic.Active, at)];

        Assert.Equal([false, true], PeopleLogic.Rows(humans, "h1", []).Select(row => row.CanRemove));
        Assert.All(PeopleLogic.Rows(humans, "h1", [], removal: false), row => Assert.False(row.CanRemove));
    }
}
