# Host tools from the App (B-106)

Status: **built.** Stage 1 (the host carries the list; PR 226) and stage 2 (the machine's SYSTEM updater installs from
it; this change), to u64-security's conditions (31891, 32432, 33185, 33207). This first cut gets **Pester 5 and
Darkstar's Python packages** onto a host **with nobody at an elevated prompt**, once the machine has the updater and the
`strugglebus-tools` namespace is pinned (section 10). Configuring and retiring a host from the App come after.

## 1. The shape

The owner keeps one **signed tool list** (`tools.toml`), edited in the App and signed with his hardware key, exactly as
`fleet.toml` is. Each dedicated host's machine already runs the **engine updater**: a SYSTEM scheduled task
(`setup\Update-Engines.ps1`) that updates Copilot and Claude from verified sources and reads nothing the host
account can write. That task also installs the list's tools system-wide. Workers still install nothing.

```
App (edit, sign: strugglebus-tools)  ->  bus (stores the signed document)  ->  host (fetches it, as for the fleet)
     ->  engine updater, as SYSTEM (verifies the signature itself, downloads, checks each hash, installs)
     ->  result.json (admin-only)  ->  host status `tools` and events  ->  App shows what each host has
```

**The host only carries the document; it never vouches for it.** The updater verifies the signature against the
machine's admin-only `C:\ProgramData\strugglebus\allowed_signers`, in the `strugglebus-tools` namespace, and refuses
a serial lower than the last one it applied (kept in its own admin-only state). A host that lies can only withhold
the list, never change it.

## 2. The list (`tools.toml`)

```toml
serial = 1

[[tool]]
kind = "psgallery"                  # a PowerShell Gallery module
name = "Pester"
version = "5.7.1"
sha256 = "<sha256 of the exact .nupkg>"
publisher = "<Authenticode O= of its signed files>"  # optional; checked when given (Pester is signed)
hosts = ["surface", "desktop-5nevpi5"]               # optional; every host when absent

[[tool]]
kind = "wheel"                      # a Python wheel for the machine's Python
python = "3.12"                     # which one: C:\Program Files\Python312
name = "PyYAML"
version = "6.0.2"
file = "PyYAML-6.0.2-cp312-cp312-win_amd64.whl"
sha256 = "<sha256 of that exact wheel>"
```

- **Pinned by hash** (u64-security 31891.1): every entry names the exact artifact and its sha256. Nothing is
  resolved at install time: there's no "latest" and no version range.
- **Wheels only** (31891.1): a `.whl` file, never an sdist, so no build script ever runs as SYSTEM. **Dependencies are
  listed as entries of their own** (the App resolves them when the owner adds a package). The updater installs with
  `--no-deps --no-index --only-binary=:all: --require-hashes` from the files it downloaded, so pip never reaches the
  network and never picks anything itself.
- **`kind` is one of two words** in this cut: `psgallery` and `wheel`. Anything else refuses the whole list.

## 3. Sources: a fixed allowlist (31891.2)

| kind | Downloaded from (https only, built by the updater, never read from the list) |
|---|---|
| `psgallery` | `https://www.powershellgallery.com/api/v2/package/<name>/<version>` |
| `wheel` | `https://files.pythonhosted.org/…`: the URL PyPI's JSON API (`https://pypi.org/pypi/<name>/<version>/json`) gives for that exact `file` |

The list can't name a URL, a path or a command.

**Redirects (u64-security 32432):** the PowerShell Gallery answers its package URL with a `302` to its CDN. The updater follows **exactly one** redirect, and only from `https://www.powershellgallery.com/api/v2/package/<name>/<version>` to `https://cdn.powershellgallery.com/packages/<name>.<version>.nupkg` (the same name and version, lower-cased as the Gallery serves them). Any other redirect, a second one, or one for `wheel` is refused `source-refused`. Integrity still rests on the pinned sha256, checked after the download.

## 4. Where they land (31891.3)

System-wide, in folders only Administrators and SYSTEM can write, never in the worker account's profile:

- **`psgallery`:** `C:\Program Files\PowerShell\Modules\<name>\<version>` (PowerShell 7's machine module path; Windows
  PowerShell's inbox Pester 3.4.0 is left alone). The files are checked after extraction: the hash of the `.nupkg`
  before, and the Authenticode publisher of its signed `.psd1`/`.psm1` files when `publisher` is given.
- **`wheel`:** the machine Python's own `site-packages` (`C:\Program Files\Python312\Lib\site-packages`), installed
  as `python -I -s -m pip install …` so no user site and no environment variable is read.

**Removal:** an entry dropped from a newer list is uninstalled, but only if this updater installed it (it keeps its
own admin-only record). Something installed by hand is never touched.

## 5. When

The same rules as the engines, and the same task:
- only while every host on the PC is idle;
- under the same `updating.json` marker, so hosts admit nothing while a tool is being changed;
- in the engines' weekly window (Sunday 04:00 to 06:00, B-119), **and** within the hour after the host fetches a new
  serial (the task's existing hourly trigger). So a new list is in effect the same day, not the next Sunday.

## 6. What the host reports (31891.5, bus first)

- **Status field `tools`, operator-only:** `{"serial": 1, "installed": [{"kind", "name", "version", "sha256": first
  16 hex}], "failed": [{"name", "reason"}]}`. It's read from the updater's admin-only `result.json`, so the App
  shows drift per host. This is a **new status field: bus first.**
- **Events: no new types.** The existing `tool-updated` (`code` = the tool's name, `tool_version`) and
  `tool-update-failed` (`code`, `reason`) carry them. Reasons are fixed words: `hash-mismatch`, `publisher-mismatch`,
  `source-refused`, `signature-invalid`, `serial-old`, `install-failed`. The SIEM's existing rule for a failed hash
  or signature (100867) applies unchanged.

## 7. The signature namespace (31891.4)

`strugglebus-tools`, new. **Every host's `allowed_signers` needs it added**, the same kind of re-pin as the Surface's
`strugglebus-host-command` on 1 Dec: an elevated edit of one file, Chris's OK, u64-security reading the exact lines.
New hosts get it from the bootstrap.

## 8. Who builds what

| Part | Owner | Bus first? |
|---|---|---|
| Store and serve the signed `tools.toml` (as the fleet: a site document, its history, the operator's publish) | **bus** | yes |
| Status field `tools` (operator-only, stripped for devices, as `limits`) | **bus** | yes |
| Edit the list: add a module or a package, resolve exact versions, artifact hashes and wheel dependencies; sign in `strugglebus-tools`; publish; show `tools` per host | **App** | after the bus |
| Fetch the document as the fleet is fetched; pass it to the updater; read `result.json` into `tools` and the events | **host** (me) | after the bus |
| Verify, download, check, install and remove, in `Update-Engines.ps1`'s task | **host** (me) | |
| Add `strugglebus-tools` to each host's `allowed_signers` (re-pin), and to the bootstrap | **host** (me) + Chris | before first use |

## 9. Not in this cut

Per-project tool sets (the list is per site, with `hosts` to narrow it); anything but PowerShell Gallery modules and
Python wheels (no MSI, no winget package, no npm); a Python the machine doesn't already have.

## 10. As built (stage 2), and switching it on per machine

**The updater's own files,** all in the admin-only `C:\ProgramData\strugglebus\engine-update\`:
- `settings.json`, written by an administrator: `{"tools_dry_run": false, "host_homes": ["<an owner-account host's home>"]}`.
  **Missing, unreadable or anything but `false`: a dry run** (verify, download, check; install nothing; the result shows
  what it would do). So a machine's first runs install nothing until an administrator has seen them (33207.10).
  `host_homes` adds an owner-account host (the Surface's `devtest` host) to the hosts this task serves and checks for
  busy, beside every dedicated host under `ProgramData\strugglebus\host\`.
- `tools-installed.json`: the last serial applied and what THIS task installed (kind, name, version, sha256). Only what
  is recorded there is ever removed; a module folder it didn't make is never overwritten (`exists-not-ours`).
- `staging\`: this run's own folder, SYSTEM and Administrators only, made fresh and removed after.
- `result.json` gains `tools` (the status field's serial, installed and failed rows), `tool_events` (per tool:
  `installed`, `failed` with its reason, or `would-install`) and `tools_dry_run`. The host reports `tools` and logs each
  event once: `tool-updated`, `tool-update-failed` (its reason a fixed code: 100869), or `tool-dry-run` (log only).

**When:** the engines in the weekly window, Sunday 04:00 to 06:00 (B-119; it was nightly until serial 38); the tools
with them, and at the hourly trigger whenever a served host carries a higher serial than the one last applied. Always under the marker, and
only when every served host is idle.

**Reasons:** `hash-mismatch`, `publisher-mismatch`, `source-refused` (an address, redirect, tag or file outside the
rules), `unsafe-content` (an archive entry outside its folder or past the caps; a wheel with a `.pth`,
`sitecustomize.py`/`usercustomize.py`, scripts or console/GUI entry points, or files outside its own top-level names),
`signature-invalid`, `serial-old`, `python-missing`, `exists-not-ours`, `not-ours`, `install-failed`.

**Machine-wide only:** the host name comes from Windows (`[Environment]::MachineName`), every path from
`GetFolderPath`, pip runs `-I -s --isolated`; nothing reads or writes an account's profile, HKCU, its Python, modules or
npm (a test reads the code for it). On the DevBox, `C:\Program Files\Python312` is also the agents' own interpreter:
what is installed there is imported by them too, which is why every wheel's content is read before pip runs.

**Publisher names** are compared ordinally after NFC normalization (u64-security 33599): Pester's signer is
`Jakub Jareš`, and a culture-aware compare would also pass a name with an ignorable character added.

**Per machine, the steps for Chris** (u64-security reads each first). One command does the first two, on a PC that
already has a host: `bootstrap.ps1 -EngineUpdater` (sbworkerhost-project 33596; u64-security 33599).
1. In his own clone at the signed release, compare `Get-FileHash -Algorithm SHA256 worker-host\tools\bootstrap.ps1`
   with the release's signed `bootstrap_sha256`. Never a copy from a host's own folder.
2. From an elevated prompt:
   `powershell -NoProfile -ExecutionPolicy Bypass -File .\worker-host\tools\bootstrap.ps1 -EngineUpdater`, adding
   `-HostHome <the host's home>` for an owner-account host (the Surface's `devtest` host). It:
   - verifies the signed release into an admin-only work folder, as an install does, and refuses unless the staged
     `Update-Engines.ps1` is exactly the signed bytes;
   - shows the task it will register (program, arguments, SYSTEM), the script's sha256, and each pinned key that will
     also sign the tool list (`strugglebus-tools` added to every key that signs the fleet; no key added or removed),
     with its fingerprint to compare with the App's site keys;
   - waits for Enter; then installs or refreshes `StrugglebusEngineUpdate`, checks the copied script's bytes again,
     re-pins `allowed_signers` (the previous file kept beside it), and with `-HostHome` adds that home to
     `settings.json` `host_homes`;
   - touches nothing else: no account, enrolment, sign-in, host file or `tools_dry_run`.
3. Let a dry run happen and read its `result.json` with u64-security; then write `settings.json` with
   `"tools_dry_run": false`.

New hosts get all of this from the ordinary install: the data file's signer lines may carry `strugglebus-tools`
(the App adds it, bus-dev 33598).
