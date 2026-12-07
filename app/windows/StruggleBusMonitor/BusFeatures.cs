using System.Globalization;
using System.Text.RegularExpressions;

namespace StruggleBusMonitor;

/// <summary>A bus's release, MAJOR.MINOR.PATCH, as its log reports it.</summary>
public sealed record BusVersion(int Major, int Minor, int Patch) : IComparable<BusVersion>
{
    private static readonly Regex Shape = new(@"^([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})$", RegexOptions.CultureInvariant, TimeSpan.FromSeconds(1));

    /// <summary>The version in <paramref name="text"/>, or null when it is not exactly MAJOR.MINOR.PATCH: an unknown version.</summary>
    public static BusVersion? Parse(string? text)
    {
        var match = Shape.Match((text ?? string.Empty).Trim());
        return match.Success ? new BusVersion(Part(match, 1), Part(match, 2), Part(match, 3)) : null;
    }

    private static int Part(Match match, int group) => int.Parse(match.Groups[group].Value, CultureInfo.InvariantCulture);

    public int CompareTo(BusVersion? other) =>
        other is null ? 1 : (Major, Minor, Patch).CompareTo((other.Major, other.Minor, other.Patch));

    public override string ToString() => $"{Major}.{Minor}.{Patch}";
}

/// <summary>Something the App does that needs a route the bus gained in <see cref="Minimum"/>; <see cref="Doing"/> names it in a sentence.</summary>
public sealed record BusFeature(string Doing, BusVersion Minimum);

/// <summary>
/// Which App features a bus is new enough for (B-131). Each feature names the first bus release
/// whose capabilities include its routes (bus/src/strugglebus/capabilities.py at the release tags).
/// A version the App has not read, or could not read, blocks nothing: the call is tried as before.
/// </summary>
internal static class BusFeatures
{
    /// <summary><c>humans/list</c> and <c>humans/self/display-name</c>.</summary>
    public static readonly BusFeature People = new("Admin, People", new(0, 2, 87));

    /// <summary><c>humans/invite</c>, <c>humans/invites</c> and <c>humans/invites/{id}/revoke</c>.</summary>
    public static readonly BusFeature HumanInvites = new("Invites", new(0, 2, 88));

    /// <summary><c>humans/{id}/remove</c>.</summary>
    public static readonly BusFeature HumanRemoval = new("removing a person", new(0, 2, 88));

    /// <summary><c>offboarding</c>, <c>offboarding/records</c> and <c>offboarding/{record}/steps|finish|trail</c>.</summary>
    public static readonly BusFeature HostRemoval = new("Removing a worker host", new(0, 2, 87));

    /// <summary><c>admin/bus-status</c>. Below it, Admin, Bus status shows only what the bus log says.</summary>
    public static readonly BusFeature BusStatus = new("Full status", new(0, 2, 90));

    /// <summary>False only when the bus's version is known and older than the feature needs.</summary>
    public static bool Has(BusVersion? bus, BusFeature feature) => bus is null || bus.CompareTo(feature.Minimum) >= 0;

    /// <summary>
    /// One line saying which of <paramref name="features"/> this bus is too old for, and what it
    /// would need; null when it has them all or its version is unknown.
    /// </summary>
    public static string? TooOld(BusVersion? bus, params BusFeature[] features)
    {
        var missing = features.Where(feature => !Has(bus, feature)).ToList();
        if (missing.Count == 0) return null;
        var doing = string.Join(" and ", missing.Select(feature => feature.Doing));
        var needed = missing.Max(feature => feature.Minimum)!;
        return $"{char.ToUpperInvariant(doing[0])}{doing[1..]} {(missing.Count == 1 ? "needs" : "need")} bus {needed} or later. This bus is {bus}.";
    }
}
