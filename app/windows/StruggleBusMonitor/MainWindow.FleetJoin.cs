using System.IO;
using System.Text;
using System.Windows;

namespace StruggleBusMonitor;

/// <summary>
/// Admin, Worker hosts: step 10 of Add a host. The operator compares the confirmation code, and
/// only on a match is the next fleet document composed and saved for a hardware key to sign.
/// </summary>
public partial class MainWindow
{
    /// <summary>The last document composed in this run and the host it added, so that publishing can say it is the same bytes.</summary>
    private byte[]? _composedFleet;
    private string? _composedFor;

    internal async void HostJoin_Click(object sender, RoutedEventArgs e)
    {
        if (TagOf<HostRow>(sender) is { Join: { } join }) await RunBusy(() => JoinFleetAsync(join), sender);
    }

    /// <summary>
    /// The comparison comes first and decides everything: a No never composes, and a Yes composes
    /// from the bus's current document only after that document's own signature has verified.
    /// </summary>
    private async Task JoinFleetAsync(HostJoin join)
    {
        if (!_api.HasOperatorGrant()) throw new InvalidOperationException(AdminFlow.GrantNeeded);
        if (!_platform.Confirm(this, FleetJoinLogic.CompareText(join), FleetJoinLogic.CompareCaption))
        {
            await RefuseHostAsync(join);
            return;
        }

        var current = await ReadCurrentFleetAsync();
        var text = Encoding.UTF8.GetString(current.Fleet.Body);
        var removing = FleetJoinLogic.RetiredOnSameMachine(join, FleetCompose.Agents(text), await ManagedAgentsOrNoneAsync());
        var next = FleetCompose.Next(text, join.AgentName, join.AgentId, current.BusSerial, ReportedFleetSerials(), removing);
        var change = FleetJoinLogic.Change(join, removing);
        var result = SigningKeyHere() is { } key
            ? await SignAndPublishAsync(new UTF8Encoding(encoderShouldEmitUTF8Identifier: false).GetBytes(next), change, key)
            : await SaveForSigningAsync(join, current, next, removing);
        ShowFleetResult(result ?? FleetJoinLogic.NothingChanged);
    }

    /// <summary>The key the app can ask to sign on this PC, or null when it has to hand the document over for signing elsewhere.</summary>
    private SigningKey? SigningKeyHere() => _platform.HardwareSigningTool is null
        ? null
        : KeyToUseHere();

    /// <summary>The signer whose key file is on this PC, the chosen one first. Key files are found as well as remembered; see <see cref="FleetSignLogic.KeyFilesHere"/>.</summary>
    private SigningKey? KeyToUseHere()
    {
        var signers = FleetPublishLogic.Signers(HostSigners.Text);
        return FleetSignLogic.KeyToUse(signers, KeyFilesHere(signers), _settings.SigningKey, _platform.FileExists);
    }

    private IReadOnlyDictionary<string, string> KeyFilesHere(IReadOnlyList<SiteSigner> signers) =>
        FleetSignLogic.KeyFilesHere(signers, _settings.SignerKeyFiles, _platform.PublicKeyFiles(), _platform.FileExists);

    /// <summary>Lists the signers, each with the short name of its key file on this PC.</summary>
    private void ShowSigners()
    {
        var signers = FleetPublishLogic.Signers(HostSigners.Text);
        SignersList.ItemsSource = FleetSignLogic.Rows(signers, KeyFilesHere(signers));
        ShowAdminFigures();
    }

    /// <summary>
    /// One journey: read what will be signed, touch the key, Windows Hello, published. The bytes
    /// must read strictly as a fleet before the key is asked for anything, and the signature that
    /// comes back gets every check a signature made elsewhere gets. Null when the operator says no.
    /// </summary>
    private async Task<string?> SignAndPublishAsync(byte[] document, string change, SigningKey key)
    {
        var serial = FleetSignLogic.RequireFleet(document);
        var tool = _platform.HardwareSigningTool ?? throw new InvalidOperationException(FleetSignLogic.NoTool);
        if (!await ReviewAsync(SignReview.SignFleet(serial, change, document, key))) return null;

        var fleet = await VerifiedAsync(document, await TouchAsync(tool, key, document));
        var stored = (await _api.GetSiteDocumentAsync(FleetPublishLogic.DocumentName, CancellationToken.None))?.Serial;
        if (FleetPublishLogic.SerialProblem(fleet.Serial, stored) is { } stale) throw new InvalidOperationException(stale);
        await RequireHelloAsync(FleetPublishLogic.HelloPrompt(fleet.Serial));
        var published = await _api.PublishSiteDocumentAsync(
            FleetPublishLogic.DocumentName, fleet.Serial, fleet.Body, fleet.Signature, fleet.Signer.Fingerprint,
            FleetSignLogic.SignedReason(fleet.Serial, change), CancellationToken.None);
        return FleetSignLogic.PublishedText(fleet, change, published.StoredAt);
    }

    /// <summary>Asks the hardware key to sign, for the fleet namespace and nothing else, and puts its failures into words.</summary>
    private Task<string> TouchAsync(string tool, SigningKey key, byte[] document) =>
        TouchAsync(tool, key, document, FleetSignLogic.Namespace, FleetSignLogic.NotSigned, FleetSignLogic.Changed);

    /// <summary>
    /// The same for any purpose the app signs for. The purpose is always one of the app's own
    /// constants; <see cref="SshKeygen.RequireSignablePurpose"/> refuses any other.
    /// </summary>
    private async Task<string> TouchAsync(string tool, SigningKey key, byte[] document, string purpose, string notSigned, string changed)
    {
        try
        {
            return await _platform.SignWithHardwareKeyAsync(tool, key.KeyFile, purpose, document);
        }
        catch (SshSigningException error)
        {
            var text = FleetSignLogic.NotSignedText(key, error.Message, notSigned);
            throw SignReview.IsCancelOrTimeout(error.Message) ? new StepCancelledException(text) : new InvalidOperationException(text);
        }
        catch (InvalidDataException)
        {
            throw new InvalidOperationException(changed);
        }
    }

    /// <summary>The checks every signature gets, whoever made it: a held hardware key, touch and PIN, and Windows' own ssh-keygen on the exact bytes.</summary>
    private async Task<SignedFleet> VerifiedAsync(byte[] document, string signature)
    {
        var fleet = FleetPublishLogic.Check(document, signature, FleetPublishLogic.Signers(HostSigners.Text));
        await RequireVerifiedAsync(fleet.Body, fleet.Signature, fleet.Signer, FleetPublishLogic.Fleet);
        return fleet;
    }

    /// <summary>
    /// The signer that made a signature for <paramref name="purpose"/>, once the same checks a fleet
    /// signature gets have passed: a held signer listed for that purpose, a hardware key, touch and
    /// PIN, and Windows' own ssh-keygen on the exact bytes.
    /// </summary>
    private async Task<SiteSigner> VerifiedSignerAsync(byte[] document, string signature, SignaturePurpose purpose)
    {
        var signer = FleetPublishLogic.SignerOf(signature, FleetPublishLogic.Signers(HostSigners.Text), purpose);
        await RequireVerifiedAsync(document, signature.Replace("\r\n", "\n"), signer, purpose);
        return signer;
    }

    /// <summary>Windows' own ssh-keygen on the exact bytes, for the purpose's namespace. Throws with the purpose's words unless it verifies.</summary>
    private async Task RequireVerifiedAsync(byte[] document, string signature, SiteSigner signer, SignaturePurpose purpose)
    {
        var verdict = await _platform.VerifySshSignatureAsync(document, signature, signer.Line, signer.Principal, purpose.Namespace);
        if (FleetPublishLogic.VerdictProblem(verdict, purpose) is { } problem) throw new InvalidOperationException(problem);
    }

    /// <summary>The bus's current fleet, once its signature has verified against the signer lines this PC holds.</summary>
    private async Task<(SignedFleet Fleet, long BusSerial)> ReadCurrentFleetAsync()
    {
        var stored = await _api.GetSiteDocumentAsync(FleetPublishLogic.DocumentName, CancellationToken.None)
            ?? throw new InvalidOperationException(FleetJoinLogic.NoFleetYet);
        var fleet = FleetPublishLogic.Check(stored.Body, stored.Signature, FleetPublishLogic.Signers(HostSigners.Text));
        var verdict = await _platform.VerifySshSignatureAsync(fleet.Body, fleet.Signature, fleet.Signer.Line, fleet.Signer.Principal, FleetPublishLogic.Namespace);
        return FleetPublishLogic.VerdictProblem(verdict) is { } problem
            ? throw new InvalidOperationException("The fleet the bus holds: " + problem)
            : (fleet, stored.Serial);
    }

    /// <summary>The fleet serial every listed host says it runs.</summary>
    private IEnumerable<long> ReportedFleetSerials() => _adminHosts.Select(row => row.FleetSerial).OfType<long>();

    /// <summary>Shows what will be signed, asks where to save, and saves. Null when the operator stops at either question.</summary>
    private async Task<string?> SaveForSigningAsync(HostJoin join, (SignedFleet Fleet, long BusSerial) current, string next, IReadOnlyList<string> removing)
    {
        var question = FleetJoinLogic.SignText(join, current.BusSerial, current.Fleet.Signer, removing.Select(name => FleetAllowList.TableText(Encoding.UTF8.GetString(current.Fleet.Body), "host", name)).ToList());
        if (!await ReviewAsync(SignReview.ChangeFleet(FleetJoinLogic.SignCaption, current.BusSerial + 1, FleetJoinLogic.Change(join, removing), question))) return null;
        if (_platform.PickFleetSavePath(this) is not { } path) return null;

        var bytes = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false).GetBytes(next);
        await File.WriteAllBytesAsync(path, bytes);
        await File.WriteAllTextAsync(FleetJoinLogic.SignersPath(path), FleetJoinLogic.SignersFile(FleetPublishLogic.Signers(HostSigners.Text)));
        _composedFleet = bytes;
        _composedFor = FleetJoinLogic.Change(join, removing);
        return FleetJoinLogic.SavedText(path, current.BusSerial + 1, join, removing);
    }

    /// <summary>
    /// After a No: asks whether to shut out whoever redeemed the code. Only a Yes and Windows Hello
    /// revoke the service principal and retire the agent. The fleet is never touched here.
    /// </summary>
    private async Task RefuseHostAsync(HostJoin join)
    {
        if (!_platform.Confirm(this, FleetJoinLogic.NoMatchText(join), FleetJoinLogic.NoMatchCaption))
        {
            ShowFleetResult(FleetJoinLogic.NothingChanged);
            return;
        }

        await RequireHelloAsync(FleetJoinLogic.RetireHelloPrompt(join));
        var reason = FleetJoinLogic.RetireReason(join);
        var revoked = await RevokePrincipalAsync(join, reason);
        var retired = await RetireAgentAsync(join, reason);
        ShowFleetResult(FleetJoinLogic.RetiredText(join, revoked, retired));
        await LoadHostsAsync();
    }

    private async Task<bool> RevokePrincipalAsync(HostJoin join, string reason)
    {
        var principal = join.Principal;
        if (FleetJoinLogic.Offered(principal.Actions, FleetJoinLogic.RevokeAction) is null) return false;
        await _api.ControlServicePrincipalAsync(principal.Id, principal.Name, principal.Version, FleetJoinLogic.RevokeAction, reason, CancellationToken.None);
        return true;
    }

    private async Task<bool> RetireAgentAsync(HostJoin join, string reason)
    {
        var agents = await _api.GetManagedAgentsAsync(includeRetired: false, CancellationToken.None);
        if (agents.FirstOrDefault(candidate => candidate.Id == join.AgentId) is not { } agent) return false;
        if (FleetJoinLogic.Offered(agent.Actions, FleetJoinLogic.RetireAction) is null) return false;
        await _api.ControlAgentAsync(agent.Id, agent.Name, agent.CredentialEpoch, FleetJoinLogic.RetireAction, reason, CancellationToken.None);
        return true;
    }

    private void ShowFleetResult(string text)
    {
        NoteReviewResult(text);
        FleetResult.Text = text;
        FleetResultPanel.Visibility = Visibility.Visible;
    }
}
