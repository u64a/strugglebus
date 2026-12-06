namespace StruggleBusMonitor;

/// <summary>One tick box on a step: a service signed out of, or a thing the removal left in place.</summary>
public sealed class RemovalTick(string code, string words, Action changed) : Notifier
{
    private bool _isChecked;
    private bool _isLocked;

    public string Code { get; } = code;
    public string Words { get; } = words;

    public bool IsChecked
    {
        get => _isChecked;
        set
        {
            if (_isLocked) value = true;
            if (Set(ref _isChecked, value)) changed();
        }
    }

    /// <summary>Ticked and can't be unticked: what a way-A removal without the host's report always leaves.</summary>
    public bool IsLocked
    {
        get => _isLocked;
        set
        {
            if (!Set(ref _isLocked, value)) return;
            Raise(nameof(CanChange));
            if (value) IsChecked = true;
        }
    }

    public bool CanChange => !_isLocked;
}

/// <summary>
/// One step on the removal's checklist, as the window shows it: where it stands, who does it,
/// the proof to look for, and only the actions that fit its kind and state.
/// </summary>
public sealed class RemovalRow : Notifier
{
    private RemovalState _state;
    private bool _readOnly;
    private string _note = string.Empty;
    private string _proofText = string.Empty;
    private string _caSerials = string.Empty;
    private string _caBackup = string.Empty;
    private bool _provisionerAbsent;
    private bool _tokenMintRefused;
    private bool _healthOk;
    private bool _offboardOffered;

    public RemovalRow(RemovalStep step, int number)
    {
        Step = step;
        Number = number;
        Outside = step.Work == RemovalWork.OutsideTick
            ? HostRemovalLogic.OutsideServices.Select(service => new RemovalTick(service, service, OnTicksChanged)).ToList()
            : [];
    }

    public RemovalStep Step { get; }
    public int Number { get; }
    public string Heading => $"{Number}. {Step.Title}";
    public string Code => Step.Code;
    public string Who => "Who: " + Step.Who;
    public string Proof => "Proof: " + Step.Proof;

    /// <summary>The services ticked one by one for <c>outside-services</c>; empty for every other step.</summary>
    public IReadOnlyList<RemovalTick> Outside { get; }

    public RemovalState State
    {
        get => _state;
        set
        {
            if (Set(ref _state, value)) RaiseAll();
        }
    }

    /// <summary>True once the record is finished: nothing on it can change.</summary>
    public bool ReadOnly
    {
        get => _readOnly;
        set
        {
            if (Set(ref _readOnly, value)) RaiseAll();
        }
    }

    public string StateLabel => HostRemovalLogic.StateLabel(_state);

    /// <summary>"Ok", "Warn" or "Off", as the host badges use.</summary>
    public string Tone => _state switch
    {
        RemovalState.Done => "Ok",
        RemovalState.Failed or RemovalState.Waiting => "Warn",
        _ => "Off"
    };

    /// <summary>What the step last said: waiting on the host, what the host reported, or what didn't read back.</summary>
    public string Note
    {
        get => _note;
        set => Set(ref _note, value);
    }

    /// <summary>The number of the bus post that reported the work, as the owner typed it.</summary>
    public string ProofText
    {
        get => _proofText;
        set
        {
            if (Set(ref _proofText, value)) Raise(nameof(CanMarkDone));
        }
    }

    public string CaSerials { get => _caSerials; set => Set(ref _caSerials, value); }
    public string CaBackup { get => _caBackup; set => Set(ref _caBackup, value); }

    public bool ProvisionerAbsent
    {
        get => _provisionerAbsent;
        set { if (Set(ref _provisionerAbsent, value)) Raise(nameof(CanMarkDone)); }
    }

    public bool TokenMintRefused
    {
        get => _tokenMintRefused;
        set { if (Set(ref _tokenMintRefused, value)) Raise(nameof(CanMarkDone)); }
    }

    public bool HealthOk
    {
        get => _healthOk;
        set { if (Set(ref _healthOk, value)) Raise(nameof(CanMarkDone)); }
    }

    public CaReport CaReport => new(CaSerials, CaBackup, ProvisionerAbsent, TokenMintRefused, HealthOk);

    /// <summary>A step can still be acted on: the record is open and the step isn't done or skipped.</summary>
    public bool IsOpen => !_readOnly && _state is RemovalState.ToDo or RemovalState.Waiting or RemovalState.Failed;

    public bool ShowsFleet => IsOpen && Step.Work == RemovalWork.Fleet;
    public bool ShowsDrain => IsOpen && Step.Work == RemovalWork.Drain;
    public bool ShowsDrainCheck => ShowsDrain && _state == RemovalState.Waiting;
    public bool ShowsBusRevoke => IsOpen && Step.Work == RemovalWork.BusRevoke;
    public bool ShowsDeviceRevoke => IsOpen && Step.Work == RemovalWork.DeviceRevoke;

    /// <summary>The signed offboard command is offered only once the record says the host is drained.</summary>
    public bool OffboardOffered
    {
        get => _offboardOffered;
        set
        {
            if (Set(ref _offboardOffered, value)) RaiseAll();
        }
    }

    public bool ShowsOffboard => !_readOnly && _state == RemovalState.ToDo && Step.Work == RemovalWork.Offboard && _offboardOffered;
    public bool ShowsOffboardCheck => !_readOnly && _state == RemovalState.Waiting && Step.Work == RemovalWork.Offboard;

    /// <summary>Where a step still to do gets its outcome from, when that isn't a button on the row.</summary>
    public string Hint => _readOnly || _state != RemovalState.ToDo ? string.Empty : HintToDo;

    private string HintToDo => Step.Work switch
    {
        RemovalWork.Report => HostRemovalLogic.FromReport,
        RemovalWork.Offboard when !_offboardOffered => HostOffboardLogic.DrainFirst,
        _ => string.Empty
    };

    public bool ShowsTick => IsOpen && Step.Work is RemovalWork.OwnerTick or RemovalWork.CaTick or RemovalWork.OutsideTick;
    public bool ShowsProofBox => ShowsTick && Step.Work is RemovalWork.OwnerTick or RemovalWork.CaTick;
    public bool ShowsCa => ShowsTick && Step.Work == RemovalWork.CaTick;
    public bool ShowsOutside => ShowsTick && Step.Work == RemovalWork.OutsideTick;

    /// <summary>
    /// "Mark done" is offered only with what the bus needs for it: a post number for a proved
    /// step, all three checks for the CA, every service for the outside services.
    /// </summary>
    public bool CanMarkDone => Step.Work switch
    {
        RemovalWork.OwnerTick => HostRemovalLogic.ProofOf(_proofText) is not null,
        RemovalWork.CaTick => HostRemovalLogic.ProofOf(_proofText) is not null && HostRemovalLogic.AllChecks(CaReport),
        _ => Outside.Count > 0 && Outside.All(tick => tick.IsChecked)
    };

    private void OnTicksChanged() => Raise(nameof(CanMarkDone));

    private void RaiseAll()
    {
        foreach (var name in (string[])
                 [nameof(StateLabel), nameof(Tone), nameof(IsOpen), nameof(ShowsFleet), nameof(ShowsDrain), nameof(ShowsDrainCheck),
                  nameof(ShowsBusRevoke), nameof(ShowsDeviceRevoke), nameof(ShowsOffboard), nameof(ShowsOffboardCheck), nameof(Hint),
                  nameof(ShowsTick), nameof(ShowsProofBox),
                  nameof(ShowsCa), nameof(ShowsOutside)])
            Raise(name);
    }
}
