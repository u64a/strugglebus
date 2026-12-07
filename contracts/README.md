# Contracts

Files that more than one part of StruggleBus must agree on, byte for byte. Each
part's tests read them from here, so there is one copy and a change to a
contract is one pull request that every side's tests have to pass.

| Folder | What it pins | Written by | Read by |
|---|---|---|---|
| `app-update/` | `signed-files.psd1`, a file list signed with the project's real code-signing certificate and timestamped, so the App's signature reader is tested against the real thing; and `bootstrap-signed.ps1`, the worker host's installer signed the same way by `worker-host/tools/sign-bootstrap.ps1` | the release script (`app/windows/release-signed.ps1`) | the Windows App (`UpdateTrust.cs`) |
| `host-enrol/` | `sbhost-enrol.json`, the data file a worker host's installer reads | the Windows App | the worker host's installer |
| `host-command/` | signed host commands (pause, resume, drain, update; the bus carries them unread, so a new verb such as `stop-worker` is the App's and the host's alone): good and bad documents with their SSHSIG signatures, the test signer, and `expected.json` with the result for each, in order. `cmd-offboard.json` and `offboard-composed.json` (B-30 part 2b): the `offboard` document the App writes, with its one field `record`, **document only** (the set's signer is a throwaway nobody holds), so the host's test signs it at test time with an in-memory hardware-shaped key and checks it's accepted | the Windows App (signs) | the worker host (`worker-host/workerhost/commands.py`) |
| `host-status/` | the Hosts dashboard's status (v2): `snapshot-v2.json` (what a host POSTs to `/api/hosts/status`), `snapshot-v2-device.json` (what a device without the operator grant gets for it) `sample-v2.json` (its 12-hour history sample), `snapshot-v2-command-seq.json` (the same with `last_command.command_seq`, the bus's number for the message that carried the command), `snapshot-v2-limits.json` (the same with `limits`, the limits the host is using, which only an operator is given; read by the bus alone until the worker host sends it), and `snapshot-v2-copilot-signin.json` (the same with `copilot_auth`, `device`, `token` or `none`, which sign-in the host's Copilot uses, which only an operator is given; read by the bus alone until the worker host sends it), and `snapshot-v2-running-tasks.json` (the same with three rows in `workers.running`, two carrying `task_id`, `worker` and `launched_at`, which task each worker runs, its name and when it started, and one without them; those three keys only an operator is given; read by the bus alone until the worker host sends them), and `snapshot-v2-tools.json` (the same with `tools`, the tools the host's updater installed from the site's signed tool list and those it could not, which only an operator is given; read by the bus alone until the worker host sends it). Spec: `worker-host/docs/app-host-integration.md` 1a | the worker host (`worker-host/workerhost/hoststatus.py`) | the bus (stores, filters, samples) and the Windows App (Hosts page) |
| `host-events/` | host events for the bus's event log: `batch-good.json` (stored) and one batch for each refusal (`batch-unknown-type`, `batch-unknown-field`, `batch-free-text`, `batch-wrong-agent`, `batch-21-events`), with `expected.json` giving each status and reason. Each batch below is stored. **The worker host sends these types today:** `batch-command-refused.json` (two `command-refused` events, one at the highest `command_seq`, 2^53 - 1) and `batch-command-refused-no-seq.json` (two without `command_seq`); `batch-limits-cannot-admit.json` (two `limits-cannot-admit` events, `reason` `ram` and `commit`); `batch-copilot-signin.json` (a `github-token-stored` event, then a `copilot-auth` event with `code` `device`); `batch-clone-unsafe-config.json` (two `clone-unsafe-config` events, `worker` `w01` with `reason` `fsmonitor`, then `w02` with `include`); `batch-worker-stopped.json` (two `worker-stopped` events, `worker` `w01` with `reason` `operator` and `command_seq` 31001, then `Worker_7` with `reason` `coordinator` and `command_seq` 31002); `batch-self-check-failed.json` (two `self-check-failed` events, `reason` `tree-mismatch`, then `signature-invalid`); and `batch-host-offboarded.json` (two `host-offboarded` events, B-30 part 2b: a clean one with `signed_out` 4, then one with an unconfirmed agent, two unchecked folders and `sign_out_failed` `copilot`; neither carries `sign_outs`, which is optional, and which the host sends from serial 36). **Read by the bus alone until the worker host sends those types:** `batch-app-restored.json` (two `app-restored` events, `count` 1 and 2, with a `self-check-failed` of reason `restored` between them) `batch-release-rings.json` (a `held-by-test-ring` event and a `clock-behind-release` event, B-108); and `batch-browser-started.json` (two `browser-started` events, `w01` with `code` `msedge`, then `w02` with `other-chromium`; 7 Dec 2026). Spec: `worker-host/docs/app-host-integration.md` 1b | the worker host (`worker-host/workerhost/hostevents.py`) | the bus (checks and stores them) |
| `bus-events/` | the bus's own security events for a host's removal (B-30): `offboarding.json`, cases of `offboarding-started`, `offboarding-step` (with the `local-removal` sub-steps, the `unsaved-work` summary and its `source`, the `ca-revoked` checks, and the `proof` a `done` needs on the steps other agents perform) and `offboarding-finished`, each with `accept` or the exact reason the bus refuses it, and the fields `retired-identity-used` keeps (a name, and the source only when it is an IP). SHA-256 `ca2b0e4fdaa5892ebf9a872118fa06f7661b87eac094072f32d59baef8aeda83`, pinned in `bus/tests/test_offboarding.py`. Spec: `worker-host/docs/host-offboarding.md` 2, 3 and 5; `bus/docs/DESIGN.md` 28 | the Windows App (the Remove screen, B-30b) | the bus (`bus/src/strugglebus/offboarding.py` checks and stores them) |
| `bus-status/` | what `GET /api/mobile/admin/bus-status` answers an enrolled device (B-140a): `sample.json` (an Ansible install whose updater answered: version, release, start, database schema, freeze state, and its updates with the maintenance window) and `sample-updates-null.json` (the same bus when it could not read its updater: `updates` null and `updates_unavailable` one of `updater-unreachable`, `not-self-updating` or `timeout`). Every value is a version, a time, a number or a short code, never the updater's text. Served byte for byte; SHA-256 pinned in `bus/tests/test_bus_events.py` | the bus (`bus/src/strugglebus/routes/mobile_admin.py`) | the Windows App (Admin, bus status, B-140b) |
| `fleet/` | the signed fleet document: a good one, one changed byte, one signed in the wrong namespace, the test signer, and `expected.json`. **`fleet/compose/`:** the App's step 10, adding one host: the exact bytes it must write, each refusal (an unknown key, a duplicate agent, the host already listed, a serial line missing or twice, a host reporting a higher serial), and the signature flags it requires (0x05). **`coordinators.json`:** the coordinator allow list (authorise or remove a coordinator, remove a host), with its exact bytes, the confirm-screen warnings and every refusal. **`not-a-fleet.json`:** a release and a bus release statement that the strict reader must refuse, so the App never puts a release in front of the YubiKey as a fleet | the Windows App (composes and publishes) | the worker host (`worker-host/workerhost/fleet.py`; the reference is `worker-host/tests/test_fleet_compose_vectors.py`) |

| `repo-urls/` | `repo-url-cases.json`: repository addresses, each with its one folded (lower-case) form or a refusal, and whether it sits under a prefix. Owner and repository compare without regard to case (the owner, 30 Nov 2026), ASCII only, no percent-encoding, whole path segments (u64-security, #humans 29733) | the worker host (`worker-host/workerhost/urls.py`) | the Windows App (what the operator types for locations and repositories) and the worker host |
| `signers/` | signers documents (B-121 phase 3, keys per human): each case's document, its `.sig` (one or more SSHSIG blocks in `strugglebus-signers`), the PC's state before it, and `expected.json` with the outcome (`apply`, `pending` with `apply_at`, `cancelled`, `contested`, or the refusal). Spec: `design/B-121-phase3-keys-per-human.md` section 4 (notes repo) and `signers/README.md`; the reference is `worker-host/tests/signers_reference.py` | the Windows App (composes and signs, phase 3c); today `worker-host/tests/make_signers_vectors.py` | the worker host now (its SYSTEM updater, `Update-Engines.ps1`, phase 3a); the bus (phase 3b) and the Windows App (phase 3c) later |
| `sealed-signin/` | `vector.json`: a Claude setup token sealed to a host (X25519, HKDF-SHA256, AES-256-GCM), every input fixed, so the App's sealing and the host's opening make and accept the exact `epk` and `ct`. `vector-github.json`: a GitHub token for `sign-in-github-token`, the same inputs with the GitHub info text, so the same `epk` and a different `ct` (the ephemeral key and nonce are fixed only because these are test inputs). Spec: `worker-host/docs/app-host-integration.md` 4a | the Windows App (seals) | the worker host (`worker-host/workerhost/sealed.py`, opens) |

The worker host's tests pin every file here by SHA-256 (`worker-host/tests/vectors.py`).

**The signatures in `fleet/` and `host-command/` are hardware-key-shaped** (re-signed 4 Dec 2026, u64-security
34440, bus-dev 34441), as the owner's hardware key makes the real ones. They were made by throwaway keys that existed
only in memory, so nobody holds them. A test checks these fingerprints appear nowhere a real key is pinned:

- `owner`: `sk-ssh-ed25519@openssh.com`, `SHA256:ItrO+l9R0hDmcWDM8+tN1RAUmYvG36A0YO6lnYJucMY`, signs every
  ordinary vector with flags 0x05 (touch and PIN);
- `owner-ecdsa`: `sk-ecdsa-sha2-nistp256@openssh.com`, `SHA256:2+u7k/9x716m7o5J5ZtUEUqvv+oLS3iMNT45RCd3wXE`;
- `owner-plain`: `ssh-ed25519`, `SHA256:4/PDwM24p/qwQCcGtMrX3Rgy61qKN7dcDWNYupam37g`, a plain key.

**The keys in `signers/`** are made the same way (8 Dec 2026, `worker-host/tests/make_signers_vectors.py`), all
`sk-ssh-ed25519@openssh.com` signing with flags 0x05, and the same test checks them (with the plain key and the 29
fillers in `too-many-signers`):

- `alice`: `SHA256:g5Cn41asn3e+uYEYFCOKZSamEQ52OrGw9lzuDhzDQJE` and `SHA256:NsrExrSH0TdaDwDw/Fncq9qDo2yqduLQIw31Vt0PVfs`;
- `bob`: `SHA256:G5ZVBX6gJl0Bagcypepmk/j8tSqgOVzSzcYsof/+uBk`;
- `carol`: `SHA256:K1yrz6pPpb7xJ5Thp8sUKHmAoqBk1sKSQp12/roGftA`, cooling in most states;
- `dave` (the key most documents add): `SHA256:LFutAbgXhPjfpJD/DFDGYiro4/WqiUw15u7HOdQz8Go`;
- `mallory` (a thief's): `SHA256:dVQI4ED3M3Qs8gI/U1QL1PEeIwp5KWK3sba8CiZkLcE`;
- `release` (refused): `SHA256:boM21QoCkHJEwvJSZ4476AMcGZ2mvc2iNLWP2NHjTZw`.

**The rule every verifier applies** (the worker host's Python and PowerShell, and the Windows App): the signature
verifies, its key is `sk-ssh-ed25519` (the one hardware key type the App signs with and adds as a signer, and
the release keys' type: not `sk-ecdsa-sha2-nistp256`, a plain key or `webauthn-sk-ecdsa`), and
its flags have **both** the touch (0x01) and the PIN (0x04): `(flags & 0x05) == 0x05`. Other bits are allowed
(an authenticator may set them). The vectors pin each case: touch only, PIN only, extra bits (0x85, accepted), a
plain key, sk-ecdsa, webauthn (each of those three a signature `ssh-keygen` itself accepts, so the refusal is the
rule's) and a signature cut before its counter.

## Rules

- **Nothing here is reformatted.** `.gitattributes` marks the folder `-text`, so
  git never changes a line ending. Do not run a formatter over it.
- **Tests pin the hash.** A test that reads a contract file checks its SHA-256
  first, so a file changed by accident fails loudly instead of quietly
  agreeing with itself.
- **A contract changes on every side at once.** Change the file, the code that
  writes it and the code that reads it in the same pull request.
- **No secrets.** Keys here are test keys whose private halves were discarded.
  A signer line holds a public key.
