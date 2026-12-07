using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Data;

namespace StruggleBusMonitor;

/// <summary>
/// Admin's list down the side, and the drop-down that takes its place on a narrow window. What
/// the list holds, each figure and the "where you are" line come from <see cref="AdminNavLogic"/>.
/// </summary>
public partial class MainWindow
{
    private readonly IReadOnlyList<AdminNavItem> _adminNavItems = AdminNavLogic.Items();
    private AdminPlace _adminPlace = AdminNavLogic.Default;

    /// <summary>Coordinators the fleet on the bus lists, or null until it was read.</summary>
    private int? _fleetCoordinators;

    /// <summary>True once the bus has said whether agent access is frozen.</summary>
    private bool _freezeKnown;

    /// <summary>The place whose panel is showing. It stays chosen while the app runs.</summary>
    internal AdminPlace ChosenAdminPlace => _adminPlace;

    private void InitializeAdminNav()
    {
        AdminNavList.ItemsSource = GroupedAdminItems();
        AdminNavDrop.ItemsSource = GroupedAdminItems();
        ShowAdminPlace(_adminPlace);
        ShowAdminFigures();
    }

    /// <summary>A view of the items in their groups, starting on the default place. Each control gets its own, so neither moves the other's selection.</summary>
    private ListCollectionView GroupedAdminItems()
    {
        var view = new ListCollectionView(_adminNavItems.ToList());
        view.GroupDescriptions.Add(new PropertyGroupDescription(nameof(AdminNavItem.Group)));
        view.MoveCurrentTo(_adminNavItems.First(item => item.Place == _adminPlace));
        return view;
    }

    /// <summary>Opens a place's panel, as choosing it in the list does. Buttons elsewhere that open a place use this.</summary>
    internal void ShowAdminPlace(AdminPlace place)
    {
        var item = _adminNavItems.First(candidate => candidate.Place == AdminNavLogic.ListedAs(place));
        var changed = place != _adminPlace;
        if (changed && !LeaveOneTimeSecret())
        {
            // The operator chose to stay: the list and drop-down go back to this section.
            var stay = _adminNavItems.First(candidate => candidate.Place == AdminNavLogic.ListedAs(_adminPlace));
            AdminNavList.SelectedItem = stay;
            AdminNavDrop.SelectedItem = stay;
            return;
        }
        _adminPlace = place;
        AdminNavList.SelectedItem = item;
        AdminNavDrop.SelectedItem = item;
        if (changed) OnAdminPlaceChosen();
        else ShowAdminTab();
    }

    internal void AdminNav_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if ((sender as Selector)?.SelectedItem is AdminNavItem item && item.Place != AdminNavLogic.ListedAs(_adminPlace)) ShowAdminPlace(item.Place);
    }

    /// <summary>Below <see cref="AdminNavLogic.DropDownBelow"/> the list makes way for a drop-down, so the panel keeps its room.</summary>
    internal void AdminPage_SizeChanged(object sender, SizeChangedEventArgs e) => ShowAdminNavFor(e.NewSize.Width);

    internal void ShowAdminNavFor(double pageWidth)
    {
        var dropDown = AdminNavLogic.UsesDropDown(pageWidth);
        AdminNavSide.Visibility = VisibleWhen(!dropDown);
        AdminNavDrop.Visibility = VisibleWhen(dropDown);
    }

    /// <summary>Puts each item's figure up to date from what the app already holds. It never asks the bus.</summary>
    private void ShowAdminFigures()
    {
        var (hosts, needingALook) = AdminNavLogic.HostCounts(_adminHostsLoaded, _adminHosts);
        AdminNavLogic.Show(_adminNavItems, new AdminFacts(
            ActiveAgents: AdminNavLogic.ActiveAgents(_adminLoaded, _adminAgentRows),
            Devices: AdminNavLogic.Listed(_adminLoaded, _adminLegacy, _adminDevices.Count),
            ServicePrincipals: AdminNavLogic.Listed(_adminLoaded, _adminLegacy, _adminServicePrincipals.Count),
            Hosts: hosts,
            HostsNeedingALook: needingALook,
            Coordinators: _fleetCoordinators,
            SigningKeys: FleetPublishLogic.Signers(HostSigners.Text).Count,
            Frozen: _freezeKnown ? _isFrozen : null,
            ActivePeople: ActivePeople,
            BusVersion: KnownBusVersion));
    }

    /// <summary>Notes whether agent access is frozen, as the live feed last said.</summary>
    private void NoteFreezeForAdmin()
    {
        _freezeKnown = true;
        ShowAdminFigures();
    }
}
