# Codex as a third worker engine (B-111): design, for review

Chris asked for OpenAI's Codex CLI as a worker engine beside GHCP (`ghcp`) and Claude Code (`claude`) (#humans
33108); bus-dev queued it (35345). This is the host side. The bus and App parts are bus-dev's, bus first, and are
listed in section 8. **Nothing here is built yet.**

What's known, and how: the Codex CLI's own documentation (non-interactive mode and the CLI reference, read 5 Dec
2026) and `winget show OpenAI.Codex` (version 0.174.0, publisher "OpenAI, Inc."). Everything marked **(verify)** is
checked on the VM against the pinned version before anything is built on it (section 9).

## 1. What stays the same

Codex runs under the same rules as Claude Code (`agent-host-build.md` 7.6), so the host's guarantees don't depend on
which engine a task names:
- headless, an argument list, never a shell; the fixed preamble and the brief go on **stdin**;
- only on a host with its **own Windows account**, never one shared with a person or other agents (its sign-in is
  in that account's reach, as Claude's is: the "honest limit");
- workers count against `max_workers`; a task for an engine the host can't run now is refused `engine`, so another
  host may take it;
- a version never changes under a running worker; the machine's SYSTEM updater installs and updates it in the
  window;
- **no configuration from the repository or the account acts on its own**: the Claude lesson, where a repository's
  settings could redirect the subscription token or run a command without the model choosing anything.

## 2. Installing and pinning it

- **The machine's engine updater** (`setup\Update-Engines.ps1`, SYSTEM, in the window) gains a row:
  `@{ tool = 'codex'; id = 'OpenAI.Codex'; exe = 'codex.exe'; org = '<signer's O=>' }`, beside GHCP's and Claude
  Code's. It's installed and updated by winget, machine-wide, where the host's standard account can't change it,
  and the installed `codex.exe` must carry an Authenticode signature whose subject's single `O=` is that
  organisation, as for the other two. **(verify)** that `codex.exe` from winget is Authenticode-signed, and by whom.
  If it isn't signed, it can't be pinned this way, and the design stops there: no unsigned engine.
- `workerhost/engineupdate.py` `TOOLS` gains `codex`, so the host reads its `result.json` outcome like the others.
- **The signed tool list** (B-106) isn't used for it: the engines are the updater's, not a project's tools.

## 3. Configuration

`config.toml`, like `[engines.claude]`:

```toml
[engines.codex]                  # present = Codex may be used on this host
exe = "C:\\Program Files\\...\\codex.exe"   # the updater's install, by full path (verify the path)
default_model = "<Chris's choice>"
allowed = ["gpt-*"]              # Codex's own model ids; refused unless allowed and not denied
denied = []
```

`engines.default` may be `codex` only with this table present. A task's `engine` may be `"codex"`, with its `model`
checked against this list (Codex's ids are its own, as Claude's are).

## 4. The launch

```
codex exec --json --model <model> --sandbox workspace-write --ask-for-approval never
  --ignore-user-config --ignore-rules
  -C <clone> --add-dir <task TEMP>
  -c model_provider="openai" -c sandbox_workspace_write.network_access=true
  -c history.persistence="none" -c <no update check> -c <no analytics, no OTEL export>
  -                                   # the prompt on stdin
```

with the environment's `CODEX_HOME` set to a folder the host owns (below), and a resume as
`codex exec resume <thread_id> ... -` with the same flags.

- **Only the clone and the task's TEMP are writable.** In `workspace-write`, `--add-dir` makes a folder writable,
  so **nothing else is added** (u64-security 35960, blocking): not the task's own bus-client copy
  (`<workers_root>\bin\<worker>-<seq>\workerhost`), which Claude's launch adds, and not the vault export. A worker
  only has to read and run those. **(verify)** that the bus client runs from its copy and the vault export can be
  read, with neither added; and that writing into either, or into the host's home and its `app` folder, is refused.
  The client's copy and the vault export are named in the prompt, as for the other engines.
- **The provider and endpoint are the host's:** `model_provider` is set on the command line, and no base URL comes
  from anywhere else. The worker's environment is scrubbed of `OPENAI_BASE_URL`, `OPENAI_API_BASE`,
  `OPENAI_API_KEY`, `OPENAI_ORG*` and project variables, every `CODEX_*` but `CODEX_HOME` and the `CODEX_API_KEY`
  the host sets, and any `HTTP_PROXY` or `HTTPS_PROXY` the host didn't set itself (35960.1).
- **No history and no telemetry:** `history.persistence = "none"`, so briefs and prompts aren't kept in
  `CODEX_HOME` beyond the session files a resume needs; analytics and any OpenTelemetry export off; no update
  check. **(verify)** each key's name in the pinned version (35960.2).
- **The network:** **(verify)** that `network_access=true` opens the network and nothing else: the filesystem fence
  holds with it on (the planted-write test in section 9 covers it; 35960.3).

- **No configuration acts on its own:**
  - `--ignore-user-config`: no `$CODEX_HOME/config.toml` is loaded;
  - `--ignore-rules`: no user or project execpolicy `.rules` files;
  - **never `--trust`**, so a repository's own `.codex` configuration and its MCP servers (which "can run commands
    outside the sandbox") never load. The host's `CODEX_HOME` never records a trusted project;
  - **never `--dangerously-bypass-approvals-and-sandbox`** (alias `--yolo`), never `danger-full-access`, and never
    `--approve-for-me` (its automatic reviewer would be a second model deciding for the host). A test pins all
    four, as one pins Claude's `bypassPermissions`;
  - everything the host needs set is a `-c key=value` on the command line, never a file.
- **The sandbox:** `workspace-write`, the clone plus the `--add-dir` folders. That's stricter than Claude Code's
  `acceptEdits`, which fences only the edit tool, not its shell. **(verify)** on Windows, with the pinned version:
  - git, gh and the bus client work inside it;
  - the task's TEMP (`<workers_root>\tmp\<worker>-<seq>`) is writable once added;
  - `network_access=true` is the right key and is enough for git push, gh and the bus.
  If the Windows sandbox can't run a worker's ordinary work, the fallback is **not** to drop the sandbox, and not to
  add folders to it: it's to stop and decide with u64-security.
- **`CODEX_HOME`:** `<home>\codex` (the host's, created by the host, the account's alone, like `creds`). It holds
  only what Codex itself writes: the session files a resume needs and, with the subscription sign-in, `auth.json`.
  It's never the account profile's `~/.codex`.
- **Repository instructions:** Codex reads `AGENTS.md` itself, which is where GHCP-era repositories keep their
  rules. With `repo_instructions` on, the preamble also names `CLAUDE.md` and `.github/copilot-instructions.md`, as
  for Claude.
- **Resume:** Codex chooses the session id; the host can't set it. The host takes `thread_id` from the
  `thread.started` event in the worker's log and stores it on the task. A resume is only of a session whose own
  record says it ran in this worker's clone (as `claude_session_ok`). **(verify)** where the session files are under
  `CODEX_HOME` and that they record the working directory.
- **No self-update under a worker:** **(verify)** the key that stops Codex checking for, or applying, updates at
  start; it's set with `-c`. The updater is the only way a version changes.

## 5. Signing in

Two ways, as the other engines have; **which one(s) to use is Chris's decision** (billing differs):

1. **An OpenAI API key, sealed to the host** (pay per token). This is the same pattern as `sign-in-claude` and
   `sign-in-github-token` (`app-host-integration.md` 4a):
   - a new signed verb, **`sign-in-codex`**, with `epk` and `ct` only. The App seals the key to this host's sealing
     key with its own info text, so a sealed Claude token can't be replayed as a Codex one;
   - the host keeps it in its store (`codex-token`) and gives it to each Codex worker **only** as `CODEX_API_KEY`
     in that worker's environment, scoped to the invocation (the docs: never as a job-level variable where
     repository code runs). A worker's shell can read its own environment: the same honest limit as Claude's token;
   - the status shows `codex_token_since` and "old" like Claude's, never the key.
2. **A ChatGPT plan sign-in** (subscription): `auth.json` in the host's `CODEX_HOME`, refreshed in place by Codex.
   - **(verify)** whether the pinned version offers a device-code login (`codex login --device-auth`, or what
     replaced it). If it does, a `sign-in-codex-device` verb shows the code in the App, as `sign-in-gh` and
     `sign-in-copilot` do. If it only offers a browser, it can't be done on a host with nobody signed in, and only
     the API key remains;
   - `codex login status` (exit 0 when signed in) is how the host knows.

**Codex counts as usable** when `[engines.codex]` is present, its executable is found, and either the sealed key is
stored or `codex login status` says signed in.

## 6. Usage

`turn.completed` events carry `usage`: `input_tokens`, `cached_input_tokens`, `output_tokens` and
`reasoning_output_tokens`. The host sums the last attempt's, as it reads Claude's `result` line, and reports them
under Codex's own keys: `codex_tokens`, `calls` (turns), and `model_observed` when an event names one. **No dollar
figure** (none is given), and never added to AIC.

## 7. The host's code

- `engines.py`: `ENGINES = ("ghcp", "claude", "codex")`; a `Codex` dataclass like `Claude`; `parse`, `available`,
  `codex_command`, `codex_session_ok` and `read_codex_usage`.
- `host.py`, `validate.py`, `usage.py` and `hoststatus.py`: today's two-way `claude = engine == "claude"` becomes a
  per-engine choice (the launch, the session check, usage, the heartbeat's `codex_models=`, the status's engine
  rows). This is the larger part of the work, and it's mechanical.
- `commands.py`: `sign-in-codex` (and `sign-in-codex-device` if 5.2 is possible); `offboard.py`: Codex's sign-out
  (`codex logout`, and the token removed) is a fifth, on a host where `[engines.codex]` is present. So
  `host-offboarded` gains **`sign_outs`**, how many the host attempted, and clean is `signed_out == sign_outs` with
  `agents_unconfirmed == 0`: agreed with bus-dev (35958/35959), bus first, then the host's next serial.
- `engineupdate.py` `TOOLS`; `setup\Update-Engines.ps1`'s row; `install.ps1 -DefaultEngine codex`.

## 8. The bus and the App (bus-dev's, bus first)

- **The task envelope:** `engine` may be `"codex"`, wherever the bus or the App checks it.
- **The heartbeat and status:** `engines=` may list `codex`, plus a `codex_models=` part; the status's engine rows
  and `codex_token_since` (operator-only, like Claude's).
- **The App:** the engine choice for a task; the sealed `sign-in-codex` composer (a vector in
  `contracts/sealed-signin/`, `vector-codex.json`, with its own info text); the device sign-in if 5.2 holds; Codex's
  token-age warning.
- **Host events:** `codex-token-stored` (like `claude-token-stored`), and `tool-updated` for `codex`.

## 9. The VM trial, before any of it is built

On the VM, under Chris's VM go, with the version the updater would pin:
1. winget's `OpenAI.Codex`: the install path, and `codex.exe`'s Authenticode signer and its `O=`;
2. `codex exec --help` and `codex login --help`: every flag above exists as described (including
   `--ignore-user-config`, `--ignore-rules`, `--add-dir`, `--ask-for-approval never`), plus the device-code login
   and the update-check key;
3. a planted repository `.codex/config.toml` with an `mcp_servers` entry and a `model_provider` pointing elsewhere,
   a planted user `config.toml`, and `OPENAI_BASE_URL` set in the account's environment: none acts (the trust and
   ignore flags and the scrub hold), proven as Claude's was;
4. a real worker task in the sandbox: clone, edit, commit, push, gh and the bus client (run from its copy, not
   added), reading the vault export, and TEMP;
5. **the fence:** the worker tries to write a file into its bus-client copy, the vault export, the host's home and
   its `app` folder, and the profile: every one is refused, with the network on;
6. a resume by `thread_id`, and the session file's working directory; nothing of the brief kept in `CODEX_HOME`
   beyond the session files (history off);
7. usage read from `turn.completed`.

Then the host code (section 7), its tests, and a serial; the bus and App follow, bus first.

## 10. Decisions for Chris

- **API key or ChatGPT plan** (or both). The key is simplest to seal; the plan needs a device-code login to work on a
  host with nobody signed in. **u64-security recommends the API key** (35960.4), from a dedicated OpenAI *project*
  used only by these hosts, with a monthly budget limit set in OpenAI's dashboard: a leaked key is then capped and
  revocable without touching anything else, where a plan's `auth.json` is a long-lived refresh token in the account's
  reach that can't be capped.
- **The default model and the allow-list** (Codex's model ids).
- **Which hosts get Codex** (only dedicated-account hosts may).
