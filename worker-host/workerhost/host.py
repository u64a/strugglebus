"""The host loop (design sections 4 to 7, 10, 11, 13 and 14).

poll the bus -> validate (validate.py) -> claim (claim.py) -> launch (launcher.py) -> supervise ->
clean up -> heartbeat. Local commands arrive as control files; the bus offers no remote stop, drain,
update or shell. Every post is a fixed-shape JSON reply built by this module; no message text is
ever logged, executed or placed in a prompt.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from . import cleanup, creds, fleet as fleet_mod, ghcp, launcher, prompt, resources, signing, urls, usage, winapi
from . import browsers as browsers_mod
from . import signerdocs
from . import capacity as capacity_mod
from . import hoststatus
from . import engineupdate
from . import tools as tools_mod
from . import selfcheck
from . import commands as commands_mod
from . import signin as signin_mod
from . import claudesignin as claudesignin_mod
from . import enginefail as enginefail_mod
from . import githubsignin as githubsignin_mod
from . import safegit as safegit_mod
from . import sealed as sealed_mod
from . import engines as engines_mod
from . import models as models_mod
from . import openbao as openbao_mod
from . import update as update_mod
from . import offboard as offboard_mod
from .config import INSTALL_DIR
from .busclient import Bus, BusError, bootstrap, onboard
from .busclient import retire as retire_identity
from .claim import ClaimSession, from_pinned, parse_reply, reply_text
from .config import HOST_SUFFIX, Config
from . import hostevents
from .hostevents import EventLog
from .logs import HostLog
from .state import TERMINAL, StateStore, atomic_write_json, take_controls
from .validate import (REPLY_KIND, TASK_KIND, UUID_RE, WORKER_RE, Context, Decision, Pin, Policy, classify,
                       digest_of, parse_body, parse_created, sender_is, sender_of, validate_task)

# Refresh outcomes that are posted on the bus (once per commit): the file on main is not one the host accepts.
FLEET_PROBLEMS = {"fleet-unsigned", "fleet-bad-signature", "fleet-cannot-verify", "fleet-invalid", "fleet-old"}
from .vault import GitVault, remove_tree

TERMINAL_REPLIES = {"finished", "failed", "timed-out", "interrupted"}
# Every worker identity is subscribed to these when it is created; the task's own notes channel (fleet.toml
# notes_channel, or config.toml's [coordinator] notes_channel before the first signed fleet) is added before each
# launch (Host.ensure_channel).
WORKER_CHANNELS = ("Humans",)
# The App's Hosts dashboard (docs/app-host-integration.md section 1a): the bus's status API, as this host.
STATUS_PUSH_PATH = "/api/hosts/status"
STATUS_PUSH_SECONDS = 60     # at least this often
STATUS_PUSH_MIN_GAP = 10     # at most this often (the bus refuses more than one push per 10 s)
STATUS_PUSH_BACKOFF = 3600   # after a refusal (an older bus, or not marked as a host yet)
PWSH_PATHS = (r"C:\Program Files\PowerShell\7\pwsh.exe",)  # the bootstrap's pinned install, if not on PATH
# Host events for the bus's event log (section 1b).
EVENTS_PATH = "/api/hosts/events"
EVENTS_MIN_GAP = 5           # the bus takes one call per 5 s per host
IDENTITY_RETIRE_GAP = 60     # seconds between two idle-identity retires: the SPN's ~10 calls a minute are shared
OFFBOARD_RETIRE_GAP = 7      # seconds between two retires while the host is being removed (B-30): under the SPN's ~10 a
                             # minute, with nothing else of the host's using it then
IDENTITY_RETRY_SECONDS = 900 # a retire that failed is tried again after this
GHCP_RETRY_SECONDS = 1800  # after Copilot said it isn't signed in, one task is let through this often (B-89)


# Fixed wording: security monitoring may match it. Keep it stable.
OPENBAO_DOWN = "vault unreachable, no new tasks"
OPENBAO_UP = "vault reachable, taking tasks"

# A status event that waited in the outbox longer than this is marked late when it is finally sent. (Seen on the
# a rebuilt host: "vault unreachable" queued by a 13:17 probe run went out at 14:15, when it was untrue.)
OUTBOX_LATE_SECONDS = 600


def read_json_file(path: Path) -> dict | None:
    """A small JSON state file written by the host or its installer, or None if missing or unreadable."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def vault_state_of(text: str) -> bool | None:
    """True/False for a queued vault-state line (OPENBAO_UP / OPENBAO_DOWN), None for anything else."""
    if text.endswith(OPENBAO_UP):
        return True
    if text.endswith(OPENBAO_DOWN):
        return False
    return None


def openbao_client(cfg: Config) -> openbao_mod.Client:
    ob = cfg.openbao
    leaf = cfg.leaf_dir
    transport = openbao_mod.https_transport(ob.url, ob.ca or cfg.bus_ca, str(leaf / "leaf.crt"), str(leaf / "leaf.key"))
    return openbao_mod.Client(transport, cfg.openbao_prefix, ob.mount, ob.role or cfg.openbao_prefix)


def rotate_spn_now(cfg: Config, store, log, sleep=time.sleep, clock=time.monotonic) -> str:
    """Rotate this host's SPN (bus 0.2.61) and store the successor in OpenBao inside the 60 s overlap.
    Returns "rotated", "replayed" or "lost". "lost" means the bus issued a successor that could not be stored: the old
    SPN stops working after 60 s and the operator must rotate it from the console. Nothing secret is logged."""
    from .busclient import rotate_spn

    spn = store.load_spn()
    new = rotate_spn(Bus(cfg.bus_url, cfg.bus_ca), spn, str(uuid.uuid4()))
    del spn
    if new is None:
        log("spn-rotate-replayed")
        return "replayed"
    deadline = clock() + 50
    while True:
        try:
            store.save_spn(new, rotated_at=time.time())
            if store.load_spn() == new:
                break
        except OSError as e:
            log("spn-rotate-store-retry", error=type(e).__name__)
        if clock() >= deadline:
            del new
            log("spn-rotate-lost")
            return "lost"
        sleep(5)
    del new
    log("spn-rotated")
    return "rotated"


def load_pins(cfg: Config) -> dict:
    path = cfg.state_dir / "pins.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    coord = data.get("coordinator") or {}
    host = data.get("host") or {}
    return {
        "coordinator": Pin(str(coord.get("agent_id", "")), cfg.coordinator_name)
        if coord.get("agent_name", cfg.coordinator_name) == cfg.coordinator_name else Pin("", cfg.coordinator_name),
        "host": Pin(str(host.get("agent_id", "")), str(host.get("agent_name", cfg.host_agent))),
    }


def save_pins(cfg: Config, coordinator: Pin | None = None, host: Pin | None = None) -> None:
    path = cfg.state_dir / "pins.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if coordinator:
        data["coordinator"] = {"agent_id": coordinator.agent_id, "agent_name": coordinator.agent_name}
    if host:
        data["host"] = {"agent_id": host.agent_id, "agent_name": host.agent_name}
    atomic_write_json(path, data)
    creds.owner_only(path)



def tail_text(path: Path, limit: int) -> str:
    """The last limit bytes of a text file, decoded leniently; empty if it can't be read."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - limit))
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""

@dataclass
class Pending:
    session: ClaimSession
    task: dict
    msg_seq: int
    brief: object
    claim_at: float
    resume: bool = False
    coordinator: Pin | None = None  # the coordinator that sent this task (it alone may cancel it)
    policy: Policy | None = None  # that coordinator's project: notes repository, channel, preamble rules
    repo_url: str = ""  # the task's repository, checked (validate.resolve_repo)


def _coordinator_id(rec: dict) -> str:
    """The agent_id of the coordinator that tasked a task, from the host's own record, or ""."""
    coord = rec.get("coordinator")
    return str(coord.get("agent_id") or "") if isinstance(coord, dict) else ""


@dataclass
class Host:
    cfg: Config
    bus: Bus | None = None
    vault: GitVault | None = None
    store: creds.Store | None = None
    log: HostLog | None = None
    echo: bool = False
    # The pinned signer list. Not a config.toml key on purpose: only setup (elevated) decides it. Tests pass one.
    signers: Path | None = None
    # The installed code (self-update writes here). Tests pass a temporary folder; never the repository.
    app_dir: Path | None = None
    runs: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    resumes: list = field(default_factory=list)
    cancelled_seqs: set = field(default_factory=set)
    # Class defaults (not dataclass fields): OpenBao off. __post_init__ sets them per host.
    openbao = None
    openbao_ok = True
    next_openbao_check = 0.0
    restart_pending: bool | None = None   # Windows will restart at [update] windows_restart (workerhost/winupdate.py)
    next_restart_check = 0.0
    next_leaf_renew = 0.0
    next_leaf_ask = 0.0
    identity_retire_at = 0.0
    leaf_renew_failing = False
    leaf_subscribed = False
    leaf_issued_unposted = False
    next_spn_check = 0.0
    github_expiry_checked = 0.0   # the sealed GitHub token's daily expiry check (github_token_tick); 0: due at once

    def __post_init__(self):
        cfg = self.cfg
        for d in (cfg.home, cfg.state_dir, cfg.logs_dir, cfg.briefs_dir, cfg.control_dir):
            d.mkdir(parents=True, exist_ok=True)
        # EventLog: the host log, plus a few lines queued as events for the bus's event log (section 1b). The local
        # log files are unchanged and stay the full record.
        self.log = self.log or EventLog(cfg.logs_dir, cfg.state_dir, echo=self.echo)
        # Host secrets: OpenBao when [openbao] enabled (docs/openbao-design.md), else the DPAPI store as before.
        self.openbao: openbao_mod.Client | None = None
        self.openbao_ok = True
        self.next_openbao_check = 0.0
        if self.store is None and cfg.openbao.enabled:
            self.openbao = openbao_client(cfg)
            self.store = openbao_mod.Store(self.openbao, cfg.host_agent)
        self.store = self.store or creds.Store(cfg.creds_dir)
        self.vault = self.vault or GitVault(cfg.vault_dir, cfg.vault_remote(), cfg.git_exe)
        self.vaults: dict[str, GitVault] = {}  # notes repository URL -> its mirror (fleet coordinators)
        self.st = StateStore(cfg.state_dir)
        self.st.load()
        self.pins = load_pins(cfg)
        self.capacity = self.apply_capacity()
        self.guard = resources.Guard(cfg.resources)
        self.sample: resources.Sample | None = None
        self.next_sample = 0.0
        self.next_poll = 0.0
        self.next_heartbeat = time.time() + 60 * cfg.heartbeat_idle_minutes
        self.channel_state = "unknown"
        self.bus_state = "unknown"
        # The Hosts dashboard push (push_status_if_due): when, what was last accepted, and a refusal being backed off.
        self.push_at, self.push_after, self.push_key = 0.0, 0.0, None
        self.push_refused: int | None = None
        # Host events (section 1b): the problem code last seen, and the sender's timing.
        self.problem_checked, self.problem_code = 0.0, None
        self.events_at, self.events_after = 0.0, 0.0
        self.events_refused: int | None = None
        # Events the bus refused (hostevents.Park): kept, offered again at start, when the bus comes back, and daily.
        self.events_park = hostevents.Park(self.cfg.state_dir)
        self.events_single = 0            # this many next calls carry one event each (after a refused call)
        self.events_bus_seen: str | None = None
        self.events_reoffered_at = 0.0
        self.game_paused = False
        self.pressure_posted = False
        self.maintenance = False
        self.update_when_idle = False
        self.exit_code: int | None = None
        self.ghcp_version: str | None = None
        self.ghcp_ok: bool | None = None  # False after a failed update until the next good version read
        self.last_disk_cleanup = 0.0
        self._warned_no_pin = False
        self.signers = Path(self.signers) if self.signers else signing.pinned_path()
        self.ssh_keygen = signing.find_ssh_keygen(cfg.ssh_keygen_exe)
        self.nonces = commands_mod.NonceStore(cfg.state_dir / "command-nonces.json")  # signed commands (stage D)
        self.signins = signin_mod.SignIns(cfg.gh_exe, cfg.copilot_exe, self.log)     # signing in again (section 4a)
        self.fleet_sync = fleet_mod.FleetSync(cfg.fleet_mirror_dir, cfg.fleet_store_dir, cfg.fleet_remote(),
                                              cfg.git_exe, self.ssh_keygen, self.signers)
        self.fleet: fleet_mod.Fleet | None = self.fleet_sync.load_last_good()
        # B-106: the site's signed tool list, carried for the machine's updater (workerhost/tools.py).
        self.tools_sync = tools_mod.ToolsSync(cfg.state_dir / "tools", self.ssh_keygen, self.signers)
        self.next_tools = 0.0
        self.next_signers = 0.0
        self.signers_logged = ""
        self.tools_logged: str | None = None
        # Once any signed fleet was accepted, config.toml's [coordinator]/[[hosts]] are never used again: if the
        # kept copy cannot be checked, the host trusts nobody until a refresh succeeds (fail closed).
        self.fleet_required = bool(self.fleet_sync.accepted())
        self.next_fleet = 0.0
        self.offer_after, self.offer_logged = 0.0, None  # offering the accepted fleet while the bus holds none
        self.fleet_status = "accepted" if self.fleet else ("unavailable" if self.fleet_required else "legacy")
        self.fleet_posted: set[str] = set()
        self.log("fleet-loaded", state=self.fleet_status, fleet=self.fleet.label if self.fleet else "-")
        # Self-update (workerhost/update.py): release.toml is read from the same mirror as fleet.toml.
        self.app_dir = Path(self.app_dir) if self.app_dir else INSTALL_DIR
        self.update_file = cfg.state_dir / "update.json"
        self.ustate = update_mod.load_state(self.update_file)
        # Where releases come from: config.toml, else the installed release's signed
        # redirect, else the fleet mirror. The same pinned project release key checks them, wherever they are.
        self.release_where = update_mod.where(cfg, update_mod.installed(self.app_dir))
        self.release_unreachable = False
        self.release_source = update_mod.ReleaseSource(
            cfg.fleet_mirror_dir if self.release_where.origin == "fleet"
            else update_mod.mirror_for(cfg.release_mirrors_dir, self.release_where.url),
            cfg.git_exe, self.ssh_keygen, self.signers, cfg.state_dir / "release-tmp", path=self.release_where.path)
        self.started_at = time.time()
        self.self_check: selfcheck.Result | None = None  # B-104: set at start from wh.py's check
        self.metadata_refused = False  # set when the bus refuses message metadata (an older bus): see post()
        self.update_now = False
        self.models_sig = self._config_signature()  # [models] hot reload: the file as loaded at start
        self.cpu_times: tuple[int, int, int] | None = None  # the previous GetSystemTimes reading
        self.cpu_at = 0.0
        self.cpu_now: float | None = None
        self.cpu_window: list[float] = []  # readings since the last heartbeat

    # --- identities ---------------------------------------------------------------------------
    @property
    def me(self) -> Pin:
        return self.pins["host"]

    def coordinators(self) -> list[Pin]:
        """Who may task this host: fleet.toml's coordinators, or before the first signed fleet the one coordinator
        pinned by `wh enrol` (config.toml [coordinator]), or nobody."""
        if self.fleet is not None:
            return [c.pin for c in self.fleet.coordinators]
        if self.fleet_required:
            return []
        legacy = self.pins["coordinator"]
        return [legacy] if legacy.agent_id else []

    def pinned_hosts(self) -> list[Pin]:
        if self.fleet is not None:
            hosts = list(self.fleet.hosts)
        else:
            hosts = [Pin(h["agent_id"], h["agent_name"]) for h in self.cfg.hosts]
        if self.me.agent_id and all(h.agent_id != self.me.agent_id for h in hosts):
            hosts.append(self.me)
        return hosts

    def vault_for(self, notes_repo: str) -> GitVault:
        """The mirror of a coordinator's notes repository. The legacy vault_repo keeps the existing mirror."""
        if urls.canonical(notes_repo) == urls.canonical(self.cfg.vault_remote()):
            return self.vault
        key = urls.canonical(notes_repo)
        if key not in self.vaults:
            self.vaults[key] = GitVault(self.cfg.notes_vault_dir(key), key + ".git", self.cfg.git_exe)
        return self.vaults[key]

    def policy_for(self, pin: Pin) -> Policy | None:
        """The sending coordinator's project, from the signed fleet; before the first one, the legacy policy for the
        one pinned coordinator (short repo names, config's vault_repo, and config.toml's [coordinator] project,
        notes_channel and owner)."""
        if self.fleet is not None:
            c = self.fleet.coordinator(pin)
            if c is None:
                return None
            return Policy(vault=self.vault_for(c.notes_repo), project=c.project, coordinator_name=c.agent_name,
                          notes_channel=c.notes_channel, repos=tuple(c.repos), repo_instructions=c.repo_instructions,
                          worker_rules=c.worker_rules, legacy=False, owner=getattr(self.fleet, "owner", ""))
        if self.fleet_required:
            return None
        return Policy(vault=self.vault, coordinator_name=pin.agent_name,
                      project=getattr(self.cfg, "coordinator_project", "default"),
                      notes_channel=getattr(self.cfg, "coordinator_notes_channel", "") or self.cfg.channel,
                      owner=getattr(self.cfg, "owner", ""))

    def all_vaults(self) -> list[GitVault]:
        return [self.vault, *self.vaults.values()]

    def task_coordinator(self, task_id: str) -> Pin | None:
        """The coordinator recorded when the task was claimed (records from before fleet.toml have none)."""
        rec = self.st.data["tasks"].get(task_id, {}).get("coordinator")
        if isinstance(rec, dict) and isinstance(rec.get("agent_id"), str) and isinstance(rec.get("agent_name"), str):
            return Pin(rec["agent_id"], rec["agent_name"])
        return None

    # --- fleet.toml -----------------------------------------------------------------------------
    def refresh_fleet(self, force: bool = False) -> fleet_mod.Outcome | None:
        now = time.time()
        if not force and now < self.next_fleet:
            return None
        self.next_fleet = now + 60 * self.cfg.fleet_refresh_minutes
        out = self.fleet_sync.refresh(self.fleet, bus=self.bus, source=self.cfg.fleet_source)
        if out.detail == "no bus connection":
            self.next_fleet = now + 60  # not connected yet: try again soon rather than in fleet_refresh_minutes
        if out.status == "fleet-accepted":
            old = self.fleet.label if self.fleet else self.fleet_status
            self.fleet, self.fleet_status, self.fleet_required = out.fleet, "accepted", True
            self.log("fleet-accepted", fleet=out.fleet.label, was=old, signer=out.detail,
                     coordinators=len(out.fleet.coordinators), hosts=len(out.fleet.hosts),
                     ignored=",".join(out.fleet.ignored_keys) or "-")
            self.post("status", f"host={self.cfg.host_name} fleet-accepted fleet={out.fleet.label} "
                                f"coordinators={len(out.fleet.coordinators)} hosts={len(out.fleet.hosts)}", queue=False)
            return out
        if out.status == "unchanged":
            return out
        key = f"{out.status}:{out.commit or out.detail}"  # a copy from the bus has no commit
        if key not in self.fleet_posted:
            self.fleet_posted.add(key)
            self.log(out.status, commit=out.commit[:12] or "-", detail=out.detail or "-",
                     keeping=self.fleet.label if self.fleet else self.fleet_status)
            if out.status in FLEET_PROBLEMS:
                self.post("status", f"host={self.cfg.host_name} {out.status} commit={out.commit[:7]} "
                                    f"detail={out.detail or '-'} keeping="
                                    f"{self.fleet.label if self.fleet else self.fleet_status}", queue=False)
        return out

    # --- tools.toml (B-106) ------------------------------------------------------------------------
    def refresh_tools(self, force: bool = False) -> tools_mod.Outcome | None:
        """Fetch the site's signed tool list from the bus as often as the fleet, check it, and keep the last good copy
        for the machine's updater (which checks it again itself). Each new outcome is logged once."""
        now = time.time()
        if not force and now < self.next_tools:
            return None
        self.next_tools = now + 60 * self.cfg.fleet_refresh_minutes
        out = self.tools_sync.refresh(self.bus)
        if out.detail == "no bus connection":
            self.next_tools = now + 60
            return out
        key = f"{out.status}:{tools_mod.summary(out.tools)}:{out.detail}"
        if out.status != "unchanged" and key != self.tools_logged:
            self.tools_logged = key
            self.log(out.status, tools=tools_mod.summary(out.tools), detail=out.detail or "-")
        return out

    def signers_tick(self, force: bool = False) -> None:
        """B-121 phase 3a: carry the site's signers document for the machine's SYSTEM updater, and report what it did.
        As often as the fleet: fetch the latest `signers` document (either kind) and drop its exact bytes as a request;
        then log, once each, the outcomes SYSTEM has recorded since the last one logged (the signers-* events). The host
        checks nothing and decides nothing: SYSTEM verifies it against the admin-only pins. With nothing published (404)
        and no record, this changes nothing."""
        now = time.time()
        folder = engineupdate.folder() / "signers"
        after = int(self.st.data.get("signers_n", 0) or 0)
        found, high = signerdocs.outcomes_after(folder, after)
        for etype, fields in found:
            self.log(etype, **fields)
        if high != after:
            self.st.data["signers_n"] = high
            self.st.save()
        if not force and now < self.next_signers:
            return
        self.next_signers = now + 60 * self.cfg.fleet_refresh_minutes
        if self.bus is None or getattr(self.bus, "call", None) is None:
            self.next_signers = now + 60
            return
        got = signerdocs.fetch(self.bus)
        if isinstance(got, str):
            if got != "signers-missing" and got != self.signers_logged:
                self.signers_logged = got
                self.log("signers-fetch", outcome=got)
            return
        if signerdocs.drop(self.cfg.state_dir / "requests", *got):
            self.signers_logged = ""
            self.log("signers-carried", bytes=len(got[0]))

    def connect(self) -> None:
        if self.bus is not None:
            return
        try:
            rec = self.store.load(self.cfg.host_agent)
        except (LookupError, OSError, ValueError):
            self.log("no-credential", identity=self.cfg.host_agent)
            return
        self.bus = Bus(self.cfg.bus_url, self.cfg.bus_ca, rec["secret"])
        if not self.me.agent_id:
            self.pins["host"] = Pin(rec["agent_id"], rec["agent_name"])

    # --- posting ------------------------------------------------------------------------------
    def bus_is_ok(self) -> None:
        """The bus answered. After an outage, one `bus-back` line (and event, section 1b) marks its end."""
        if self.bus_state == "down":
            self.log("bus-back")
        self.bus_state = "ok"

    def post(self, kind: str, text: str, reply_to: int | None = None, queue: bool = True,
             metadata: dict | None = None) -> int | None:
        """metadata goes only with a direct post (the status object); a queued post is sent later without it. A bus
        that refuses metadata (an older bus) gets the post again without it, and no metadata until the host restarts,
        so a heartbeat is never lost to it."""
        if self.bus is not None:
            try:
                if metadata and not self.metadata_refused:
                    try:
                        seq = self.bus.post(self.cfg.channel, kind, text, reply_to, metadata=metadata)
                    except BusError as e:
                        if e.status not in (400, 413, 422):
                            raise
                        self.metadata_refused = True
                        self.log("metadata-refused", status=e.status, action="posting-without-it-until-restart")
                        seq = self.bus.post(self.cfg.channel, kind, text, reply_to)
                else:
                    seq = self.bus.post(self.cfg.channel, kind, text, reply_to)
                self.bus_is_ok()
                return seq
            except (BusError, OSError, ValueError):
                self.bus_state = "down"
        if queue:
            box = self.st.data["outbox"]
            if kind == "status" and vault_state_of(text) is not None:
                # Only the latest vault state means anything: it supersedes any earlier one still waiting.
                box[:] = [i for i in box if not (i.get("kind") == "status" and vault_state_of(i.get("text", "")) is not None)]
            box.append({"kind": kind, "text": text, "reply_to": reply_to, "queued_at": time.time()})
            self.st.save()
        return None

    def reply(self, kind: str, task_id: str | None, digest: str, reply_to: int, queue: bool = True, **extra):
        return self.post(REPLY_KIND, reply_text(kind, task_id, digest, self.cfg.host_name, **extra), reply_to, queue)

    def flush_outbox(self) -> None:
        box = self.st.data["outbox"]
        if not box or self.bus is None:
            return
        while box:
            item = box[0]
            text = item["text"]
            if item["kind"] == "status":
                was = vault_state_of(text)
                if was is not None and (self.openbao is None or was != self.openbao_ok):
                    # Superseded: the host's vault state has changed since (or a restart re-checks it and posts any
                    # change itself). Sending it now would announce something untrue.
                    box.pop(0)
                    self.log("outbox-dropped", why="superseded", text=text)
                    continue
                queued = item.get("queued_at")
                if queued and time.time() - queued > OUTBOX_LATE_SECONDS:
                    # Appended, so the fixed wording at the front (SIEM rules match it) is unchanged.
                    text = f"{text} (queued {datetime.fromtimestamp(queued).strftime('%H:%M')}, sent late)"
            try:
                self.bus.post(self.cfg.channel, item["kind"], text, item.get("reply_to"))
            except (BusError, OSError, ValueError):
                self.bus_state = "down"
                break
            box.pop(0)
        self.st.save()

    # --- state of the host --------------------------------------------------------------------
    def active(self) -> int:
        return len(self.runs) + len(self.pending)

    def reported_state(self) -> str:
        if self.exit_code is not None:
            return "stopped"
        if self.st.data["draining"] or (self.st.data.get("drain_to_pause") and self.active()):
            return "draining"
        if self.maintenance or self.machine_updating_engines():
            return "maintenance"
        base = "running" if self.runs else "claimed" if self.pending else "idle"
        if self.st.data["paused"] or self.game_paused:
            return f"paused({base})"
        return base

    def model_allowed(self, model: object) -> bool:
        return models_mod.is_allowed(model, self.cfg.allowed_models, self.cfg.denied_models)

    def default_model(self) -> str:
        """A set-model choice while it is still allowed (a reload may have narrowed the list), else the config's."""
        m = self.st.data.get("default_model")
        return m if m and self.model_allowed(m) else self.cfg.default_model

    def _config_signature(self) -> tuple[int, int] | None:
        try:
            s = (self.cfg.home / "config.toml").stat()
            return (s.st_mtime_ns, s.st_size)
        except OSError:
            return None

    def reload_models(self) -> None:
        """Hot reload of config.toml [models] only. Checked every loop (one stat); on a change the table is parsed and
        validated as a whole, and applied only if valid. A bad edit is logged and the previous models stay in force:
        never a half-applied list, and never a fallback to "anything"."""
        sig = self._config_signature()
        if sig is None or sig == self.models_sig:
            return
        self.models_sig = sig
        path = self.cfg.home / "config.toml"
        old = self.current_models()
        try:
            m = models_mod.read(path)
        except (OSError, ValueError) as e:  # tomllib.TOMLDecodeError is a ValueError
            reason = " ".join(str(e).split())[:200]
            self.log("models-reload-failed", reason=reason, kept=",".join(self.cfg.allowed_models))
            self.audit_models("models-reload-failed", f"error={reason} kept: {models_mod.summary(old)}",
                              models_mod.file_sha256(path))
            return
        if m == old:
            return
        self.cfg.default_model, self.cfg.allowed_models, self.cfg.denied_models = m.default, list(m.allowed), list(m.denied)
        self.log("models-reloaded", default=m.default, allowed=",".join(m.allowed), denied=",".join(m.denied) or "-")
        self.audit_models("models-reloaded", f"old: {models_mod.summary(old)} new: {models_mod.summary(m)}",
                          models_mod.file_sha256(path))
        self.heartbeat()  # coordinators see the new list (the heartbeat carries it) without waiting for the next one

    def available_engines(self) -> list[str]:
        """Engines a task may use here now (engines.available): checked when a task is validated and in the heartbeat,
        so signing Claude Code in or out takes effect without a restart. Cached for a minute: status.json rebuilds
        the heartbeat line every second."""
        now = time.monotonic()
        cached = getattr(self, "_engines_cache", None)
        if cached is None or now - cached[0] > 60:
            cached = (now, engines_mod.available(self.cfg.copilot_exe,
                                                 engines_mod.Engines(self.cfg.default_engine, self.cfg.claude),
                                                 token=self.signin_store.has(claudesignin_mod.TOKEN_NAME)))
            self._engines_cache = cached
        return self.without_signed_out(list(cached[1]))

    def without_signed_out(self, engines: list[str]) -> list[str]:
        """Copilot said it isn't signed in (engine_failure): no Copilot task for GHCP_RETRY_SECONDS, then one is let
        through, so a sign-in made by hand at the machine restores it without a command or a restart (prox-manager
        30446). If that one fails the same way, the block starts again. A sign-in command clears it at once."""
        if getattr(self, "ghcp_signed_out", False) and time.time() - getattr(self, "ghcp_signed_out_at", 0.0) >= GHCP_RETRY_SECONDS:
            self.ghcp_signed_out = False
            self.log("engine-usable", engine="ghcp", reason="retry")
        return [e for e in engines if not (e == "ghcp" and getattr(self, "ghcp_signed_out", False))]

    def current_models(self) -> models_mod.Models:
        return models_mod.Models(self.cfg.default_model, tuple(self.cfg.allowed_models), tuple(self.cfg.denied_models))

    def audit_models(self, event: str, detail: str, sha: str) -> None:
        """A model-policy change in force, posted to the security channel (the SIEM reads it) and remembered, so a
        restart with an edited file is caught too (check_models_at_start). A failed post is logged and also put on the
        host channel: the change is never silent."""
        text = f"{event} host={self.cfg.host_name} sha256={sha} {detail}"
        if event != "models-reload-failed":
            self.st.data["models_applied"] = models_mod.summary(self.current_models())
            self.st.save()
        channel = models_mod.AUDIT_CHANNEL
        posted = False
        if self.bus is not None:
            try:
                if not self.st.data.get("audit_subscribed"):
                    self.bus.call("PUT", "/api/subscriptions/" + channel)
                    self.st.data["audit_subscribed"] = True
                self.bus.post(channel, "status", text)
                posted = True
            except Exception as e:  # noqa: BLE001 - an audit post must never stop the host; it falls back below
                self.log("models-audit-failed", channel=channel, error=getattr(e, "status", type(e).__name__))
        if not posted:
            self.post("status", text)  # queued if the bus is down: delivered when it is back

    def check_models_at_start(self) -> None:
        """config.toml read at start may differ from the last list in force (edited while the host was stopped): that
        is a change too, audited like a reload. The first start with this code records the list (models-loaded)."""
        now = models_mod.summary(self.current_models())
        last = self.st.data.get("models_applied")
        if last == now:
            return
        event = "models-loaded" if last is None else "models-changed-at-start"
        self.log(event, models=now)
        self.audit_models(event, f"old: {last or 'none'} new: {now}", models_mod.file_sha256(self.cfg.home / "config.toml"))

    def sample_cpu(self) -> None:
        """CPU busy % over the last ~30 s, for monitoring only (to size max_workers):
        it never refuses a task. The heartbeat reports the average and peak since the previous heartbeat."""
        if self.cpu_times is not None and time.monotonic() - self.cpu_at < 5:
            return  # a forced sample seconds after the last: too short a span to mean anything
        try:
            now = winapi.system_times()
        except (OSError, NotImplementedError, AttributeError):
            return
        self.cpu_at = time.monotonic()
        if self.cpu_times is not None:
            pct = winapi.cpu_busy_pct(self.cpu_times, now)
            if pct is not None:
                self.cpu_now = pct
                self.cpu_window.append(pct)
        self.cpu_times = now

    def cpu_fields(self) -> list[str]:
        """cpu=<avg>% cpu_max=<peak>% since the last heartbeat (or the latest reading if none yet)."""
        if self.cpu_window:
            return [f"cpu={sum(self.cpu_window) / len(self.cpu_window):.0f}%", f"cpu_max={max(self.cpu_window):.0f}%"]
        if self.cpu_now is not None:
            return [f"cpu={self.cpu_now:.0f}%"]
        return []

    def refresh_sample(self, force: bool = False) -> None:
        now = time.time()
        if not force and now < self.next_sample:
            return
        self.next_sample = now + 30
        self.sample_cpu()
        try:
            self.sample = resources.sample(self.cfg.workers_root)
        except (OSError, NotImplementedError):
            self.sample = None
            return
        was_game = self.game_paused
        self.game_paused = resources.game_running(self.sample, self.cfg.pause_while_running)
        if self.game_paused != was_game:
            self.log("game-pause" if self.game_paused else "game-resume")
        if self.guard.update(self.sample):
            if not self.pressure_posted:
                self.post("status", f"host={self.cfg.host_name} pressure commit={self.sample.commit_pct:.0f}% "
                                    f"ram_free={self.sample.free_phys / resources.GB:.1f}GB", queue=False)
                self.log("pressure")
                self.pressure_posted = True
        else:
            self.pressure_posted = False

    def apply_capacity(self) -> capacity_mod.Choice | None:
        """The limits for this machine's memory (capacity.TABLE), applied once at start to what config.toml left at
        the old defaults; anything an operator set is kept. Each value the table moves is logged, so the change is
        never silent. None for a Config not loaded from a file (tests, tools) or when memory can't be read."""
        if self.cfg.resources_given is None:
            return None
        try:
            # Installed memory, as install.ps1 counts it; where Windows can't say (some VMs), the memory it can see.
            mem = winapi.memory()
            memory_gb = round(winapi.installed_memory_gb() or mem["total_phys"] / resources.GB, 1)
            commit_limit_gb = round(mem["commit_limit"] / resources.GB, 1)
        except OSError:
            self.log("resources-chosen", status="memory-unreadable")
            return None
        choice = capacity_mod.choose(self.cfg.resources, self.cfg.resources_given, memory_gb, commit_limit_gb)
        for key in capacity_mod.KEYS:
            if choice.chosen[key] == "table" and key not in self.cfg.resources_given:
                self.log("resources-chosen", key=key, value=getattr(choice.resources, key), source="table",
                         profile=choice.profile, installed_gb=memory_gb)
        if choice.cannot_admit:
            # Said, never fixed (bus-dev 30385): these settings could never admit a first worker here. The owner
            # opts in to the settings that fit; the problem says what they are.
            r = choice.resources
            self.log("limits-cannot-admit", reason=choice.cannot_admit, installed_gb=memory_gb,
                     commit_limit_gb=commit_limit_gb, worker_commit_gb=r.worker_commit_gb,
                     min_free_ram_gb=r.min_free_ram_gb, fits_worker_commit_gb=choice.fits["worker_commit_gb"],
                     fits_min_free_ram_gb=choice.fits["min_free_ram_gb"])
        self.cfg.resources = choice.resources
        self.capacity_memory_gb = memory_gb
        return choice

    def memory_detail(self, verdict, s) -> dict | None:
        """The figures behind a memory refusal, from this host's own sample and limits (hoststatus.memory_text)."""
        if not verdict or verdict[0] not in ("commit", "ram") or s is None:
            return None
        r = self.cfg.resources
        if verdict[0] == "ram":
            return {"rule": "ram", "free_gb": s.free_phys / resources.GB, "reserve_gb": r.worker_commit_gb,
                    "floor_gb": r.min_free_ram_gb}
        return {"rule": "commit", "commit_pct": verdict[1].get("commit_pct"), "limit_pct": r.max_commit_pct,
                "committed_gb": s.committed / resources.GB, "commit_limit_gb": s.commit_limit / resources.GB,
                "reserve_gb": r.worker_commit_gb}

    def cannot_admit_detail(self) -> dict | None:
        """The figures for the limits-cannot-admit problem (hoststatus.cannot_admit_text), or None."""
        choice = getattr(self, "capacity", None)
        if choice is None or not choice.cannot_admit:
            return None
        r = self.cfg.resources
        return {"reason": choice.cannot_admit, "installed_gb": getattr(self, "capacity_memory_gb", None),
                "idle_gb": capacity_mod.IDLE_ALLOWANCE_GB,
                "reserve_gb": r.worker_commit_gb, "floor_gb": r.min_free_ram_gb,
                "fits_reserve_gb": choice.fits["worker_commit_gb"], "fits_floor_gb": choice.fits["min_free_ram_gb"]}

    def limits_in_use(self) -> dict:
        """The limits this host is using, for the status (hoststatus.limits_field bounds them)."""
        r, choice = self.cfg.resources, getattr(self, "capacity", None)
        out = {"max_workers": r.max_workers, "worker_commit_gb": r.worker_commit_gb, "min_free_ram_gb": r.min_free_ram_gb,
               "guard_free_gb": r.guard_free_gb, "max_commit_pct": r.max_commit_pct,
               "guard_commit_pct": r.guard_commit_pct}
        if choice is not None:
            out.update(profile=choice.profile, chosen=dict(choice.chosen),
                       installed_gb=getattr(self, "capacity_memory_gb", None))
        return out

    def listed_in_fleet(self) -> bool:
        """False only while a signed fleet is in use that does not list this host. Hosts settle claims only against
        the hosts their fleet lists, so an unlisted host's claims would be ignored by the others and the same task
        could run twice: it takes no work until the fleet lists it (docs/app-host-integration.md section 3)."""
        if self.fleet is None:
            return True
        return any(h.agent_id == self.me.agent_id for h in self.fleet.hosts)

    def resource_verdict(self) -> tuple[str, dict] | None:
        d = self.st.data
        if not self.listed_in_fleet():
            return "needs-fleet", {}
        if getattr(self, "self_check", None) is not None and self.self_check.refuses:
            return "self-check", {}  # B-104: the installed code isn't the signed release's (only when enforced)
        if d["draining"]:
            return "draining", {}
        if self.maintenance or self.update_when_idle or self.ustate.get("phase") == "announced":
            return "maintenance", {}  # (an announced self-update: no new tasks until it is applied)
        if self.machine_updating_engines():
            return "maintenance", {}  # the machine's task is replacing an agent program: admission closed
        if self.openbao is not None and not self.openbao_ok:
            return "openbao", {}  # fail closed: no new tasks while OpenBao is unreachable; running workers carry on
        if self.restart_blocks_claims():
            return "restart", {}  # updates will restart Windows before a task started now could finish
        if d["paused"]:
            return "paused", {}
        self.refresh_sample(force=True)
        if self.game_paused:
            return "game", {}
        if self.guard.tripped:
            return "pressure", {}
        if self.sample is None:
            return "resources", {}
        verdict = resources.check(self.sample, self.cfg.resources, self.active())
        if verdict and verdict[0] == "disk" and time.time() - self.last_disk_cleanup > 3600:
            self.last_disk_cleanup = time.time()
            self.run_cleanup(disk_pressure=True)
            self.refresh_sample(force=True)
            verdict = resources.check(self.sample, self.cfg.resources, self.active()) if self.sample else verdict
        return verdict

    def uniqueness(self, worker: str, task_id: str) -> str | None:
        if worker in {r.worker for r in self.runs.values()} or worker in {p.task["worker"] for p in self.pending.values()}:
            return "busy"
        cutoff = time.time() - 86400
        replies = [r for r in self.st.data["host_replies"] if r.get("ts", 0) >= cutoff]
        for r in replies:
            if r["type"] != "started" or (r.get("worker") != worker and r.get("task_id") != task_id):
                continue
            ended = any(t["type"] in TERMINAL_REPLIES and t.get("task_id") == r.get("task_id")
                        and t.get("agent_id") == r.get("agent_id") and t["seq"] > r["seq"] for t in replies)
            if not ended:
                return "duplicate"
        return None

    def context(self) -> Context:
        copilot = self.cfg.copilot_exe
        return Context(
            host_name=self.cfg.host_name, coordinators=self.coordinators(), repos=self.cfg.repos,
            allowed_models=list(self.cfg.allowed_models), denied_models=list(self.cfg.denied_models),
            default_engine=self.cfg.default_engine, engines=tuple(self.available_engines()), claude=self.cfg.claude,
            tags=self.cfg.tags, vault=self.vault,
            remotes=list(self.cfg.remotes), policy=self.policy_for,
            handled_seqs=self.st.handled_seqs(), terminal_task_ids=self.st.terminal_task_ids(),
            max_age=timedelta(hours=self.cfg.max_task_age_hours), resources=self.resource_verdict,
            uniqueness=self.uniqueness, git_exe=self.cfg.git_exe,
            fits_command_line=lambda text, policy=None: prompt.fits(
                text, self.longest_task_paths()[0], copilot, export_root=self.longest_task_paths()[1], project=policy))

    def longest_task_paths(self) -> tuple[str, str]:
        """(bus client, vault export root) as the longest task folder would have them: <workers_root>\\bin\\<a 31-letter
        worker>-<a 16-digit seq>\\... (validate.WORKER_RE, the bus's seq bound). Both are the task's own now (B-104,
        B-110), so whether a brief fits the command line is measured with the longest such folder."""
        folder = launcher.client_dir_for(Path(self.cfg.workers_root) / "tmp" / ("w" * 31 + "-" + "9" * 16))
        return str(folder / "workerhost" / "busclient.py"), str(folder / "vault")

    # --- bus polling --------------------------------------------------------------------------
    def poll(self) -> None:
        now = time.time()
        if now < self.next_poll:
            return
        self.next_poll = now + self.cfg.poll_seconds
        self.connect()
        if self.bus is None:
            self.next_poll = now + 300
            return
        if not self.coordinators() and not self._warned_no_pin:
            # every task will be ignored as the wrong sender: fail closed
            self.log("no-coordinator-pin", fleet=self.fleet_status)
            self._warned_no_pin = True
        self.ensure_running_cancel_boundary()  # before any message is read under the new rule (u64-security 31490)
        try:
            if self.st.data["cursor"] is None:
                newest = self.bus.newest_seq(self.cfg.channel)
                self.backfill(newest)
                self.st.data["cursor"] = newest
                self.st.save()
                self.log("cursor-start", seq=newest)
                self.channel_state = "ok"
                return
            msgs = self.bus.read_all(self.cfg.channel, int(self.st.data["cursor"]))
            self.channel_state = "ok"
            self.bus_is_ok()
        except BusError as e:
            if e.status == 404:
                if self.channel_state != "missing":
                    self.log("channel-missing", channel=self.cfg.channel, action="not-polling-any-other-channel")
                self.channel_state = "missing"
                self.next_poll = now + 300
            else:
                self.log("bus-error", status=e.status)
                self.bus_state = "down"
                self.next_poll = now + 60
            return
        except (OSError, ValueError):
            self.log("bus-unreachable")
            self.bus_state = "down"
            self.next_poll = now + 60
            return
        for m in sorted(msgs, key=lambda x: x["seq"]):
            if m["seq"] <= int(self.st.data["cursor"]):
                continue
            try:
                self.handle(m)
            finally:
                self.st.data["cursor"] = m["seq"]
                self.st.save()

    def backfill(self, newest: int) -> None:
        """Index host replies from the last day so the uniqueness check (step 6) works after a restart."""
        try:
            msgs = self.bus.read_all(self.cfg.channel, max(0, newest - 5000))
        except (BusError, OSError, ValueError):
            return
        for m in msgs:
            self.index_reply(m)

    def index_reply(self, m: dict) -> None:
        if not from_pinned(m, self.pinned_hosts()) or m.get("kind") != REPLY_KIND:
            return
        body = parse_reply(m)
        if not body or body.get("type") not in TERMINAL_REPLIES | {"started"}:
            return
        task_id, worker = body.get("task_id"), body.get("worker")
        if not isinstance(task_id, str) or not UUID_RE.fullmatch(task_id):
            return
        if worker is not None and (not isinstance(worker, str) or not WORKER_RE.fullmatch(worker)):
            return
        if any(r["seq"] == m["seq"] for r in self.st.data["host_replies"]):
            return
        self.st.data["host_replies"].append({"seq": m["seq"], "agent_id": m["agent_id"], "type": body["type"],
                                              "task_id": task_id, "worker": worker, "ts": time.time()})

    def handle(self, m: dict) -> None:
        seq = m["seq"]
        sender = m.get("agent_name", "?")
        if self.handle_command(m):
            return
        if from_pinned(m, self.pinned_hosts()):
            if m.get("kind") == TASK_KIND:
                self.log("ignored", seq=seq, sender=sender, reason="sender")  # a host is never the coordinator
            self.index_reply(m)
            return
        ctx = self.context()
        kind, obj, digest = classify(m, ctx)
        if kind == "ignore":
            reason = "sender" if sender_of(m, ctx.coordinators) is None else "kind-or-shape"
            self.log("ignored", seq=seq, sender=sender, reason=reason)
            return
        if kind == "cancel":
            self.cancel(obj["task"], seq, sender_of(m, ctx.coordinators), stop_started=obj.get("stop_started") is True,
                        created_at=m.get("created_at"))
            return
        if kind == "set-model":
            self.st.data["default_model"] = obj["model"]
            self.st.save()
            self.log("set-model", seq=seq, model=obj["model"])
            return
        if kind == "status":
            self.heartbeat(reply_to=seq)
            return
        self.consider(m, ctx)

    # --- signed commands from the App (stage D) -----------------------------------------------------------------------
    def handle_command(self, m: dict) -> bool:
        """A message carrying a signed host command (docs/app-host-integration.md section 4). True when it carried
        one, whatever became of it: such a message is never also read as a task. The signature is the authority, so
        the sender is not checked; a command for another host is only logged, never shown as this host's."""
        try:
            got = commands_mod.carried(m.get("metadata"))
            if got is None:
                return False
            cmd = commands_mod.check(*got, host=self.cfg.host_agent, now=time.time(), nonces=self.nonces,
                                     verify=commands_mod.verifier(self.signers, self.ssh_keygen,
                                                                  self.cfg.state_dir / "tmp"))
        except commands_mod.Refused as e:
            self.log("command-refused", seq=m["seq"], reason=e.reason, verb=e.verb or "-", nonce=e.nonce or "-")
            if e.reason != "not-this-host":
                self.set_last_command(m["seq"], e.nonce, e.verb, "refused", e.reason)
            return True
        self.log("command", seq=m["seq"], verb=cmd.verb, nonce=cmd.nonce, signer=cmd.signer)
        try:
            self.run_command(cmd.verb, cmd.nonce, dict(cmd.extra), seq=m["seq"])
        except commands_mod.Refused as e:  # decided when carried out (stop-worker: not-running, mismatch, kill-failed)
            self.log("command-refused", seq=m["seq"], reason=e.reason, verb=cmd.verb, nonce=cmd.nonce)
            self.set_last_command(m["seq"], cmd.nonce, cmd.verb, "refused", e.reason)
            return True
        self.set_last_command(m["seq"], cmd.nonce, cmd.verb, "done", None)
        return True

    def run_command(self, verb: str, nonce: str = "", extra: dict | None = None, seq: int | None = None) -> None:
        """The fixed verbs, mapped to the existing control paths. A remote drain leaves the host running and paused
        (unlike a local drain, which stops it), so the App can resume it. A sign-in starts in the background, as this
        host's own account; its code and outcome follow in the status's sign_in (section 4a)."""
        d = self.st.data
        if d.get("offboarding"):
            # Being removed (B-30 part 2b): never back to work, never updated, never signed in again.
            if verb == "offboard":
                raise commands_mod.Refused("already-offboarding")
            if verb in ("resume", "update") or verb.startswith("sign-in-"):
                raise commands_mod.Refused("offboarding")
        if verb == "offboard":
            self.start_offboard(extra or {}, seq)
            return
        if verb in ("sign-in-gh", "sign-in-copilot"):
            self.signins.start(verb.removeprefix("sign-in-"), nonce, time.time())
            return
        if verb == "sign-in-claude":
            self.claude_sign_in(nonce, extra or {})
            return
        if verb == "sign-in-github-token":
            self.github_token_sign_in(nonce, extra or {})
            return
        if verb == "stop-worker":
            self.stop_worker(extra or {}, seq)
            return
        if verb == "pause":
            d["paused"] = True
        elif verb == "resume":
            d["paused"], d["drain_to_pause"] = False, False
        elif verb == "drain":
            d["paused"], d["drain_to_pause"] = True, True
            for task_id, p in list(self.pending.items()):
                if p.session.claim_seq is not None:
                    p.session.yield_("draining")
                self.drop_pending(task_id, "yielded")
        elif verb == "update":
            self.update_now = True
            self.update_check(announce=True)
        self.st.save()

    STOP_WAIT_SECONDS = 15.0

    def launched_second(self, task_id: str, run) -> int:
        """The task's launch time as whole epoch seconds (the floor of what the host stored). The ONE function both the
        status row and stop-worker's check use, so the App's copy always compares equal (u64-security 31476)."""
        stored = self.st.data["tasks"].get(task_id, {}).get("launched_at")
        try:
            return math.floor(float(stored if stored is not None else run.started))
        except (TypeError, ValueError):
            return math.floor(float(run.started))

    def stop_worker(self, fields: dict, seq: int | None) -> None:
        """stop-worker (B-101; u64-security 31466, prox-manager 31469): end ONE running task, as an operator. It acts
        only if that task_id is running now, under that worker, launched at that second (what the App read from this
        host's status); else Refused not-running or mismatch, nothing touched. A worker that ended on its own in the
        meantime ends by the normal path with its real exit code, and the stop is not-running. The kill is the task's
        whole Job; `worker-stopped` is logged (the event) only once that Job is seen ended, else kill-failed. The end
        is the timeout's: held as it is (B-64), interrupted with cause operator, by_stop (no automatic resume)."""
        task_id = fields.get("task_id", "")
        run = self.runs.get(task_id)
        if run is None:
            raise commands_mod.Refused("not-running")
        if run.worker != fields.get("worker") or self.launched_second(task_id, run) != fields.get("launched_at"):
            raise commands_mod.Refused("mismatch")
        self.take_stop_allowance("operator", self.OPERATOR_STOPS)
        self.stop_running(task_id, run, "operator", seq)

    def stop_running(self, task_id: str, run, cause: str, seq: int | None) -> None:
        """End one running task on purpose (operator or coordinator), as the time limit does. A worker that ended on
        its own in the meantime takes its normal path, and the stop is not-running. The kill is the whole Job, and
        worker-stopped is logged (the event) only once that Job is seen ended; else kill-failed (prox-manager 31469).
        The end: held as it is (B-64), interrupted with this cause, by_stop (no automatic resume)."""
        code = run.poll()
        if code is not None:
            self.finish(task_id, run, code)
            raise commands_mod.Refused("not-running")
        run.kill()
        deadline = time.monotonic() + self.STOP_WAIT_SECONDS
        while run.poll() is None:
            if time.monotonic() >= deadline:
                self.log("stop-kill-failed", task_id=task_id, worker=run.worker)
                raise commands_mod.Refused("kill-failed")
            time.sleep(0.2)
        wip = self.save_wip(task_id, run, cause) or {}
        self.st.mark_terminal(task_id, "interrupted", by_stop=True, cause=cause, exit_code=-1)
        run.session.post("interrupted", worker=run.worker, cause=cause,
                         minutes=round((time.time() - run.started) / 60),
                         project=getattr(run, "project", "") or "-", **wip)
        self.end(task_id, run, "interrupted", -1)
        self.log("worker-stopped", worker=run.worker, seq=seq if seq is not None else "-", reason=cause,
                 task_id=task_id)

    @property
    def signin_store(self) -> creds.Store:
        """The sealed Claude token's key and the token: always this account's own DPAPI store, never OpenBao (4a)."""
        return creds.Store(self.cfg.creds_dir)

    def claude_sign_in(self, nonce: str, fields: dict) -> None:
        """sign-in-claude (section 4a): open the token the App sealed to this host's key for this command, and keep it.
        A token that won't open (another key, changed bytes, another host or command) is sign-in-failed `decrypt`,
        and the App says the host's key may have changed; never a silent failure. The token is never logged."""
        try:
            claudesignin_mod.receive(self.signin_store, fields.get("epk", ""), fields.get("ct", ""),
                                     self.cfg.host_agent, nonce, date.today())
        except sealed_mod.SealError:
            self.signins.record("claude", nonce, time.time(), ok=False, reason="decrypt")
            return
        self.log("claude-token-stored")
        self._engines_cache = None  # Claude Code is usable from the next check, not in a minute
        self.signins.record("claude", nonce, time.time(), ok=True)

    def set_last_command(self, seq: int, nonce: str | None, verb: str | None, result: str, reason: str | None) -> None:
        """The status's last_command, for display. command_seq (the bus seq of the message that carried the command) says
        which occurrence it is: on a bad signature the command's own fields are null. Every refusal is ALSO its own queued
        event (hostevents command-refused), since a status can drop the first of two refusals between pushes (30190)."""
        self.st.data["last_command"] = {"command_seq": seq, "nonce": nonce, "verb": verb, "result": result,
                                        "reason": reason}
        self.st.save()

    def github_token_sign_in(self, nonce: str, fields: dict) -> None:
        """sign-in-github-token (B-01 piece 2): open the GitHub token the App sealed to this host's key for this
        command, with the GitHub info text chosen by this verb (u64-security 29919), and keep it. Then read its expiry
        once from GitHub. A token that won't open is sign-in-failed `decrypt`; the token is never logged."""
        try:
            githubsignin_mod.receive(self.signin_store, fields.get("epk", ""), fields.get("ct", ""),
                                     self.cfg.host_agent, nonce, date.today())
        except sealed_mod.SealError:
            self.signins.record("github-token", nonce, time.time(), ok=False, reason="decrypt")
            return
        self.log("github-token-stored")
        self.apply_github_env()
        self.github_expiry_checked = 0.0   # read its expiry on the next tick
        self.signins.record("github-token", nonce, time.time(), ok=True)

    def github_token_tick(self, now: float) -> None:
        """Once a day (and just after a token arrives): read the stored token's expiry from GitHub, for the status's
        github_token_expires. A failed call keeps the last date; the token itself is never logged."""
        if now - self.github_expiry_checked < 86400:
            return
        self.github_expiry_checked = now
        self.apply_github_env()
        tok = githubsignin_mod.token(self.signin_store)
        if not tok:
            return
        try:
            when = githubsignin_mod.fetch_expiry(tok)
        except OSError as e:
            self.log("github-token-check-failed", error=type(e).__name__)
            return
        if when != githubsignin_mod.expires(self.signin_store):
            githubsignin_mod.set_expires(self.signin_store, when)
            self.log("github-token-expiry", expires=when or "none")

    def apply_github_env(self) -> None:
        """Put the token's variables in this process's environment (or take them out when there is no token), so the
        host's own gh and git calls (clones, fetches) and every worker it starts (launcher.worker_env copies this
        environment) use it. From the first tick after start, and when a token arrives."""
        env = self.github_env()
        for name in githubsignin_mod.github_env("x", "x"):
            if name in env:
                os.environ[name] = env[name]
            else:
                os.environ.pop(name, None)

    def github_env(self) -> dict[str, str]:
        """The token's environment for a worker (and the host's own gh and git calls), or nothing when there is none.
        Nothing, too, once Copilot has its own device sign-in here (B-93): Copilot takes COPILOT_GITHUB_TOKEN, GH_TOKEN
        and GITHUB_TOKEN over a stored sign-in, so any of them would silently swap the owner's licence for the token's
        account (u64-security 30751/30758). The token stays stored, unused; gh and git use the profile's own sign-in."""
        if self.copilot_device_signed_in():
            return {}
        tok = githubsignin_mod.token(self.signin_store)
        return githubsignin_mod.github_env(tok, self.cfg.gh_exe) if tok else {}

    def copilot_device_signed_in(self) -> bool:
        return bool(self.st.data.get("copilot_device_signin"))

    def copilot_auth(self) -> str:
        """Which sign-in Copilot uses here, for the status (B-93): its own device sign-in wins over the token."""
        if self.copilot_device_signed_in():
            return "device"
        try:
            return "token" if githubsignin_mod.token(self.signin_store) else "none"
        except (OSError, ValueError, LookupError):
            return "none"

    def consider(self, m: dict, ctx: Context) -> None:
        seq = m["seq"]
        decision = validate_task(m, ctx)
        task_id = decision.task["task_id"] if decision.task else None
        self.log("task", seq=seq, sender=m.get("agent_name"), decision=decision.action,
                 reason=decision.reason or "-", field=decision.field or "-", task_id=task_id or "-")
        if decision.action != "ignore" or decision.reason != "replay":
            self.st.mark_handled(seq)
        if decision.action == "ignore":
            return
        if decision.action == "refuse":
            extra = {"reason": decision.reason, **decision.numbers}
            if decision.field:
                extra["field"] = decision.field
            if task_id:
                self.st.mark_terminal(task_id, "refused", seq=seq, reason=decision.reason)
                self.log("task-refused", reason=decision.reason)  # the reason code only (section 1b)
            self.reply("refuse", task_id, decision.digest, seq, queue=False, **extra)
            return
        self.reserve(m, decision)

    def reserve(self, m: dict, decision: Decision, resume: bool = False) -> None:
        task = decision.task
        brief = decision.brief
        copy = self.cfg.briefs_dir / f"{brief.blob_sha}.txt"
        if not copy.exists():
            copy.write_text(brief.text, encoding="utf-8")
        coord = decision.coordinator
        session = ClaimSession(self.bus, self.cfg.channel, self.cfg.host_name, m["seq"], task["task_id"],
                               decision.digest, self.pinned_hosts(), coord, self.cfg.settle_seconds,
                               clock=time.time)
        delay = 0.0 if task["host"] == self.cfg.host_name else 2.0 * len(self.runs)
        policy = decision.policy or Policy(vault=self.vault)
        self.pending[task["task_id"]] = Pending(session, task, m["seq"], brief, time.time() + delay, resume, coord,
                                                policy, decision.repo_url)
        self.st.set_task(task["task_id"], status="claiming", seq=m["seq"], worker=task["worker"],
                         digest=decision.digest, project=policy.project, repo_url=decision.repo_url,
                         coordinator={"agent_id": coord.agent_id, "agent_name": coord.agent_name} if coord else None)

    def cancel(self, task_seq: int, seq: int, by: Pin | None, stop_started: bool = False,
               created_at: str | None = None) -> None:
        """Only the coordinator that posted a task can cancel it. Before it starts: dropped, as always. Once started:
        stopped only under every condition of running_cancel (B-101); otherwise a started task is never touched."""
        if by is None:
            return
        self.cancelled_seqs.add((task_seq, by.agent_id))
        self.log("cancel", seq=seq, task=task_seq, by=by.agent_name)
        for task_id, p in list(self.pending.items()):
            if p.msg_seq == task_seq and p.coordinator == by:
                if p.session.claim_seq is not None:
                    p.session.yield_("cancelled")
                self.drop_pending(task_id, "cancelled")
        running = next((tid for tid, r in self.runs.items()
                        if self.st.data["tasks"].get(tid, {}).get("seq") == task_seq), None)
        if running is None:
            return
        try:
            self.running_cancel(running, seq, by, stop_started, created_at)
        except commands_mod.Refused as e:
            self.log("command-refused", seq=seq, reason=e.reason, verb="cancel", nonce="-")

    RUNNING_CANCEL_MAX_AGE = 600           # a cancel older than this, by the bus's own clock, never stops a task
    COORDINATOR_STOPS = ((3, 600), (20, 86400))   # per coordinator per host (u64-security 31481)
    OPERATOR_STOPS = ((10, 600),)                 # per host, a brake on a misused signing key

    def running_cancel(self, task_id: str, seq: int, by: Pin, stop_started: bool, created_at: str | None) -> None:
        """A coordinator stopping its OWN started task (B-101; u64-security 31481/31486/31490, prox-manager 31485/31489).
        Every one of these, or Refused with nothing touched: the cancel says stop_started; the host has its
        running-cancel boundary and the cancel's seq is above it; the bus's created_at is within 10 minutes; this cancel
        seq hasn't been handled before; the host's OWN record says this sender posted the task; the rate limits allow
        it. Then it ends exactly as an operator's stop does, with cause coordinator."""
        handled = self.st.data.setdefault("running_cancels", {})
        if str(seq) in handled:
            return  # each cancel message acts at most once: a re-delivery is no effect, and no new report
        handled[str(seq)] = time.time()
        if len(handled) > 1000:
            self.st.data["running_cancels"] = dict(sorted(handled.items(), key=lambda kv: kv[1])[-1000:])
        self.st.save()
        if not stop_started:
            raise commands_mod.Refused("not-pending")  # an old-style cancel keeps its pending-only meaning
        boundary = self.st.data.get("running_cancel_boundary")
        if not isinstance(boundary, int):
            raise commands_mod.Refused("not-ready")
        created = parse_created(created_at)
        if seq <= boundary or created is None or time.time() - created.timestamp() > self.RUNNING_CANCEL_MAX_AGE:
            raise commands_mod.Refused("stale")
        owner = (self.st.data["tasks"].get(task_id, {}).get("coordinator") or {}).get("agent_id")
        if not owner or owner != by.agent_id:
            raise commands_mod.Refused("not-owner")
        self.take_stop_allowance(f"coordinator:{by.agent_id}", self.COORDINATOR_STOPS)
        self.stop_running(task_id, self.runs[task_id], "coordinator", seq)

    def take_stop_allowance(self, key: str, limits: tuple) -> None:
        """Refused rate-limited past any (count, seconds) limit for this key; else counts this stop. Kept in state, so a
        restart doesn't reset it."""
        now = time.time()
        times = [t for t in self.st.data.setdefault("stop_counts", {}).get(key, []) if now - t < 86400]
        if any(sum(1 for t in times if now - t < seconds) >= count for count, seconds in limits):
            raise commands_mod.Refused("rate-limited")
        self.st.data["stop_counts"][key] = times + [now]
        self.st.save()

    def ensure_running_cancel_boundary(self) -> None:
        """The running-cancel boundary: the bus's LIVE newest seq on this host's channel, read once, the first time this
        release polls, before any message is handled under the new rule, and kept for good. A cancel at or below it
        can never stop a started task, so a pre-upgrade or delayed cancel replayed by catch-up stays pending-only. Until
        it is read, running-task cancels are refused not-ready."""
        if isinstance(self.st.data.get("running_cancel_boundary"), int) or self.bus is None:
            return
        try:
            newest = int(self.bus.newest_seq(self.cfg.channel))
        except (BusError, OSError, ValueError, TypeError):
            return
        self.st.data["running_cancel_boundary"] = newest
        self.st.save()
        self.log("running-cancel-boundary", seq=newest)

    def drop_pending(self, task_id: str, status: str) -> None:
        self.pending.pop(task_id, None)
        self.st.set_task(task_id, status=status)

    # --- claims -------------------------------------------------------------------------------
    def advance_claims(self) -> None:
        now = time.time()
        for task_id, p in list(self.pending.items()):
            s = p.session
            if p.coordinator is not None and (p.msg_seq, p.coordinator.agent_id) in self.cancelled_seqs:
                if s.claim_seq is not None:
                    s.yield_("cancelled")
                self.drop_pending(task_id, "cancelled")
                continue
            if s.claim_seq is None:
                if now < p.claim_at:
                    continue
                if self.st.data["draining"]:
                    self.drop_pending(task_id, "yielded")
                    continue
                if not s.post_claim():
                    self.log("claim-failed", task_id=task_id)
                    self.drop_pending(task_id, "yielded")
                    continue
                self.log("claimed", task_id=task_id, claim=s.claim_seq)
                self.st.set_task(task_id, status="claimed", claim_seq=s.claim_seq)
                continue
            if not s.ready():
                continue
            outcome = s.decide()
            self.log("settled", task_id=task_id, outcome=outcome)
            if outcome != "win":
                s.yield_(outcome)
                self.drop_pending(task_id, "yielded")
                continue
            self.pending.pop(task_id)
            verdict = self.resource_verdict_excluding_self()
            if verdict:
                self.st.mark_terminal(task_id, "refused", reason=verdict[0])
                self.log("task-refused", reason=verdict[0])
                s.post("refuse", reason=verdict[0], **verdict[1])
                continue
            if self.cfg.messages_mutable and not self.still_same(p):
                s.yield_("changed")
                self.st.set_task(task_id, status="yielded", reason="changed")
                continue
            self.start(p)

    def resource_verdict_excluding_self(self):
        return self.resource_verdict()

    def still_same(self, p: Pending) -> bool:
        """Messages may be mutable: the body we start must be the body we validated (digest)."""
        try:
            msgs = self.bus.read(self.cfg.channel, p.msg_seq - 1, 1)
        except (BusError, OSError, ValueError):
            return False
        m = next((x for x in msgs if x["seq"] == p.msg_seq), None)
        if m is None or p.coordinator is None or not sender_is(m, p.coordinator):
            return False
        try:
            return digest_of(parse_body(m.get("body"))) == p.session.digest
        except Exception:  # noqa: BLE001
            return False

    # --- launching ----------------------------------------------------------------------------
    # --- phase 2: one TTL identity per task attempt (docs/openbao-design.md section 3) ------------------------
    @property
    def ttl_identities(self) -> bool:
        return self.openbao is not None and bool(self.cfg.openbao.ttl_identities)

    def identity_ttl(self) -> int:
        """max_runtime_hours + 1 h, capped at the bus's 12 h (it refuses more rather than clamping)."""
        return int(min(self.cfg.runtime.max_runtime_hours * 3600 + 3600, 43200))

    def task_agent(self, task_id: str, worker: str) -> str:
        """The bus identity for this task attempt. Phase 1: the worker name's durable identity. Phase 2: a new
        <prefix>-<worker>-<yymmdd><n> every attempt, a resume included (the previous one is retired)."""
        stable = self.cfg.worker_agent(worker)
        if not self.ttl_identities:
            return stable
        day = datetime.now().strftime("%y%m%d")
        counters = {k: v for k, v in self.st.data.get("identity_counters", {}).items() if k.endswith("-" + day)}
        key = f"{worker}-{day}"
        counters[key] = int(counters.get(key, 0)) + 1
        self.st.data["identity_counters"] = counters
        prev = self.st.data["tasks"].get(task_id, {}).get("bus_agent")
        if prev and prev != stable:
            self.release_identity(prev)
        return f"{stable}-{day}{counters[key]}"

    def release_identity(self, agent: str) -> None:
        """Retire a TTL identity with the SPN and destroy its OpenBao entry. Never fatal: an identity left behind
        still expires at its TTL and the bus retires it then. Durable (phase 1) identities are handled by
        identity_idle_tick instead."""
        if (not self.ttl_identities or not agent or agent == self.cfg.host_agent
                or not re.fullmatch(re.escape(self.cfg.agent_prefix) + r"-[a-z0-9-]+-[0-9]{6}[0-9]{1,4}", agent)):
            return
        self.retire_identity_now(agent)

    def retire_identity_now(self, agent: str) -> bool:
        """Both halves (u64-security 29896): the bus retires the agent (so it refuses the credential at once), then
        the host's own copy is deleted. True when the bus said so; the local copy is kept if the bus call failed."""
        try:
            spn = self.store.load_spn()
            status = retire_identity(Bus(self.cfg.bus_url, self.cfg.bus_ca), spn, agent)
            del spn
        except (LookupError, BusError, OSError, ValueError) as e:
            self.log("identity-retire-failed", agent=agent, error=type(e).__name__)
            return False
        if status == 404:
            # Unknown, OR owned by another SPN: the bus gives the same 404 for both (prox-manager 29924), so it is no
            # proof the credential is revoked. Keep the copy, don't retry, and say so for an operator to check.
            self.log("identity-retire-unconfirmed", agent=agent, status=status)
            self.st.data.setdefault("identity_retire_unconfirmed", {})[agent] = time.time()
            return False
        if status != 200:
            # 200: retired (or already). Any other answer (429, 5xx, 403) is not a retire: keep the local copy and
            # try again later.
            self.log("identity-retire-failed", agent=agent, status=status)
            return False
        try:
            self.store.remove(agent)
        except (OSError, ValueError) as e:
            self.log("identity-entry-destroy-failed", agent=agent, error=type(e).__name__)
        self.st.data.get("worker_channels", {}).pop(agent, None)
        self.log("identity-retired", agent=agent, status=status)
        return True

    def identity_idle_tick(self, now: float) -> None:
        """Phase 1 (one durable identity per worker name): retire one whose worker has not been given another task
        within cleanup.idle_identity_hours of its last task's END (Chris, 30 Nov 2026: "automatically retire
        finish workers that arent re-tasked within ... 4 hours"). Held and busy workers never; a later task with the
        same name mints a fresh identity (ensure_identity finds no record). At most one retire a minute, since the
        SPN shares about 10 calls a minute with the live host; a failed one is retried after 15 minutes and is the
        problem identity-retire-failed meanwhile (u64-security 29896)."""
        hours = self.cfg.cleanup.idle_identity_hours
        if hours <= 0 or self.ttl_identities or now - self.identity_retire_at < IDENTITY_RETIRE_GAP:
            return
        tasks = self.st.data["tasks"]
        ended = self.st.data.setdefault("identity_ended", {})   # agent -> when its last task ended; outlives prune
        busy = {t.get("bus_agent") for k, t in tasks.items()
                if k in self.runs or k in self.pending or t.get("status") not in TERMINAL}
        busy |= {self.cfg.worker_agent(w) for w in self.st.data.get("held_clones", []) if w != HOST_SUFFIX}
        for t in tasks.values():
            a = t.get("bus_agent")
            if a and a != self.cfg.host_agent and t.get("status") in TERMINAL:
                ended[a] = max(float(ended.get(a, 0)), float(t.get("updated", 0)))
        retired = self.st.data.setdefault("identity_retired", {})   # agent -> when; its old task records don't count
        for a in [a for a, at in ended.items() if float(at) <= float(retired.get(a, 0))]:
            ended.pop(a)
        for a in [a for a, at in retired.items() if now - float(at) > 14 * 86400]:
            retired.pop(a)                                   # task records are pruned well before this
        failed = self.st.data.setdefault("identity_retire_failed", {})
        unconfirmed = self.st.data.setdefault("identity_retire_unconfirmed", {})
        for agent in sorted(ended):
            if agent in unconfirmed:
                continue                                      # an operator checks it; the host doesn't retry
            if agent in busy:
                ended[agent] = max(float(ended[agent]), now)   # re-tasked: its clock starts again when this ends
                continue
            if now - float(ended[agent]) < hours * 3600 or now - float(failed.get(agent, 0)) < IDENTITY_RETRY_SECONDS:
                continue
            if not self.store.has(agent):
                ended.pop(agent, None)                        # nothing stored (gone already): costs no bus call
                retired[agent] = now
                failed.pop(agent, None)
                continue
            self.identity_retire_at = now
            if self.retire_identity_now(agent):
                ended.pop(agent, None)
                retired[agent] = now
                failed.pop(agent, None)
            elif agent in unconfirmed:
                failed.pop(agent, None)
            else:
                failed[agent] = now
            self.st.save()
            return

    # --- being removed (B-30 part 2b, docs/host-offboarding.md section 3 step 3) ------------------------------------
    def start_offboard(self, fields: dict, seq: int | None) -> None:
        """The signed offboard command: only when the host is paused with no worker running or claimed (the App's drain
        comes first), else not-drained and nothing touched. From then on the host is permanently offboarding: it takes
        no work, refuses resume, update and sign-ins, and tidies itself one step a tick (offboard_tick)."""
        d = self.st.data
        if not d.get("paused") or self.runs or self.pending:
            raise commands_mod.Refused("not-drained")
        d["paused"] = True
        d["offboarding"] = {"record": fields["record"], "seq": seq, "started": time.time(), "phase": "report"}
        self.st.save()
        self.log("offboard-started", record=fields["record"], seq=seq)
        self.offboard_tick(time.time())                   # the unsaved-work report straight away

    def offboard_agents(self) -> list[str]:
        """Every worker identity this host minted and may still hold: from its task records and its retire bookkeeping,
        kept only if its store has it. Never the host's own agent (it reports the result; the App retires it)."""
        d = self.st.data
        names = {t.get("bus_agent") for t in d.get("tasks", {}).values()}
        for key in ("identity_ended", "identity_retire_failed", "identity_retire_unconfirmed"):
            names |= set(d.get(key, {}))
        names |= {self.cfg.worker_agent(w) for w in d.get("held_clones", []) if w != HOST_SUFFIX}
        return sorted(a for a in names if a and a != self.cfg.host_agent and self.store.has(a))

    def offboard_tick(self, now: float) -> None:
        """One step of the host's own tidy, in order: the unsaved-work report; each identity retired, one per
        OFFBOARD_RETIRE_GAP (the bus first, then the copy; a 404 or a failure is unconfirmed, never retired); its own
        KV deleted; the four sign-outs; then the host-offboarded event. Kept in state, so a restart carries on."""
        o = self.st.data.get("offboarding")
        if not o or o.get("phase") == "done":
            return
        phase = o.get("phase")
        if phase == "report":
            report = offboard_mod.write_report(Path(self.cfg.workers_root), self.cfg.state_dir, self.cfg.git_exe)
            o["unsaved_folders"], o["unchecked_folders"] = offboard_mod.unsaved_counts(report)
            o.update(phase="agents", agents=self.offboard_agents(), retired=0, unconfirmed=[], last_retire=0)
        elif phase == "agents":
            if not o["agents"]:
                o["phase"] = "kv"
            elif now - float(o.get("last_retire", 0)) >= OFFBOARD_RETIRE_GAP:
                # Peek, and take it off the list only with a result: anything that raises counts as unconfirmed, so its
                # copy is still deleted in the kv step and the event's count is right (u64-security 35788).
                agent = o["agents"][0]
                o["last_retire"] = now
                try:
                    retired = self.retire_identity_now(agent)
                except Exception as e:  # noqa: BLE001 - unconfirmed, never lost
                    self.log("offboard-retire-error", error=type(e).__name__)
                    retired = False
                o["agents"].pop(0)
                if retired:
                    o["retired"] += 1
                else:
                    o["unconfirmed"].append(agent)
        elif phase == "kv":
            o["kv_deleted"] = self.offboard_delete_kv(o["unconfirmed"])
            o["phase"] = "sign-out"
        elif phase == "sign-out":
            results = self.offboard_sign_outs()
            signed_out, failed = offboard_mod.sign_out_result(results)
            self.log("host-offboarded", record=o["record"], unsaved_folders=o["unsaved_folders"],
                     unchecked_folders=o["unchecked_folders"], agents_retired=o["retired"],
                     agents_unconfirmed=len(o["unconfirmed"]), kv_deleted=o["kv_deleted"], signed_out=signed_out,
                     sign_outs=len(results), sign_out_failed=failed)
            o.update(phase="done", signed_out=signed_out, sign_out_failed=failed, done_at=now)
        self.st.save()

    def offboard_delete_kv(self, unconfirmed: list[str]) -> int:
        """Its own KV: the copies of identities it couldn't confirm retired (the App's bus step revokes them
        centrally), its two tokens, its sealing key and its SPN copy. Never its own agent's entry: it still reports.
        How many entries were there and are gone now."""
        deleted = 0
        names = list(unconfirmed) + [claudesignin_mod.TOKEN_NAME, githubsignin_mod.TOKEN_NAME, claudesignin_mod.KEY_NAME]
        for name in names:
            try:
                if self.store.has(name):
                    self.store.remove(name)
                    deleted += 0 if self.store.has(name) else 1
            except (OSError, ValueError, LookupError) as e:
                self.log("offboard-kv-failed", entry_kind="identity" if name in unconfirmed else name,
                         error=type(e).__name__)
        try:
            if self.store.has_spn():
                self.store.remove_spn()
                deleted += 0 if self.store.has_spn() else 1
        except (OSError, ValueError, LookupError) as e:
            self.log("offboard-kv-failed", entry_kind="spn", error=type(e).__name__)
        return deleted

    def offboard_sign_outs(self) -> dict[str, bool]:
        """The four sign-outs, as this host's own account, each read back; a failure is False, never fatal."""
        out = {}
        checks = {
            "gh": lambda: offboard_mod.sign_out_gh(self.cfg.gh_exe, signin_mod.child_env()),
            "copilot": offboard_mod.sign_out_copilot,
            "claude": lambda: (not self.store.has(claudesignin_mod.TOKEN_NAME)
                               and offboard_mod.sign_out_claude_file(Path(os.environ.get("USERPROFILE", "~")).expanduser())),
            "github-token": lambda: not self.store.has(githubsignin_mod.TOKEN_NAME),
        }
        for name, check in checks.items():
            try:
                out[name] = bool(check())
            except (OSError, ValueError, LookupError, subprocess.SubprocessError) as e:
                self.log("offboard-sign-out-failed", tool=name, error=type(e).__name__)
                out[name] = False
        return out

    @property
    def identity_retire_failing(self) -> bool:
        """A worker identity the host tried and failed to retire, still stored (the problem identity-retire-failed)."""
        return bool(self.st.data.get("identity_retire_failed"))

    @property
    def identity_retire_unconfirmed(self) -> bool:
        """A retire the bus answered 404 to: unknown, or another SPN's. Kept, not retried (identity-retire-unconfirmed).
        Cleared only by an operator removing the record, after checking it on the bus."""
        return bool(self.st.data.get("identity_retire_unconfirmed"))

    def release_task_identity(self, task_id: str) -> None:
        agent = self.st.data["tasks"].get(task_id, {}).get("bus_agent")
        if agent:
            self.release_identity(agent)

    def ensure_identity(self, agent: str, ttl: int | None = None) -> dict:
        """The worker's identity record (holds its secret; never log it), minted with the SPN on first use.
        With OpenBao the SPN is read into memory for this call only and the record lives at
        agents/<prefix>/workers/<agent>; a resume reads the same record again (phase 1). With `ttl` (phase 2) the
        identity is new for this task attempt and expires after ttl seconds."""
        try:
            try:
                return self.store.load(agent)
            except LookupError:
                pass
            spn = self.store.load_spn()
            bus = Bus(self.cfg.bus_url, self.cfg.bus_ca)
            record = onboard(bus, spn, agent, "worker (strugglebus worker host)", identity_ttl_seconds=ttl)
            del spn
            self.store.save(agent, record)
            bootstrap(Bus(self.cfg.bus_url, self.cfg.bus_ca, record["secret"]), record, WORKER_CHANNELS)
            return record
        except (LookupError, BusError, OSError, KeyError, ValueError) as e:
            raise launcher.LaunchError("identity") from e

    def ensure_channel(self, agent: str, channel: str, record: dict | None = None) -> None:
        """Subscribe a worker identity to its task's notes channel, once per (identity, channel). Worker names are
        host-wide, so one identity can serve several projects over time. A failure is logged, never fatal: the
        worker's status posts may then be refused by the bus, which the coordinator sees as silence."""
        done = self.st.data.setdefault("worker_channels", {})
        if channel in done.get(agent, []):
            return
        try:
            rec = record or self.store.load(agent)
            status, _ = Bus(self.cfg.bus_url, self.cfg.bus_ca, rec["secret"]).call(
                "PUT", "/api/subscriptions/" + channel)
        except Exception as e:  # noqa: BLE001 - never stops a launch
            self.log("subscribe-failed", agent=agent, channel=channel, error=type(e).__name__)
            return
        if status in (200, 201, 204):
            done.setdefault(agent, []).append(channel)
            self.st.save()
        else:
            self.log("subscribe-failed", agent=agent, channel=channel, status=status)

    def start(self, p: Pending, session_id: str | None = None) -> None:
        """Launch the worker for a claimed task: post "started", then prepare its identity, clone and command and
        start it. Any launch failure is posted as "failed" with its reason, and the task's identity is released."""
        task, s = p.task, p.session
        worker, task_id = task["worker"], task["task_id"]
        plan = self._launch_plan(p, session_id)
        if plan.resume_wanted and not plan.resume:
            # B-95: a resume with no session of this worker's (and this coordinator's) to continue is refused before
            # anything: no identity named or minted, no "started", the clone untouched. Never a fresh start that then
            # meets a held clone as clone-dirty.
            self._launch_failed(task_id, s, worker, plan.project, "no-session", "no-session")
            return
        try:
            agent = self.task_agent(task_id, worker)
        except ValueError:
            agent = ""
        # Phase 2: the started reply names the bus identity minted for this attempt (so monitoring can alert on a name
        # no task asked for), and coordinators can see which name the worker posts as.
        named = {"agent": agent} if self.ttl_identities and agent else {}
        s.post("started", worker=worker, model=plan.model, engine=plan.engine, resume=plan.resume,
               repo_instructions=plan.repo_instructions, project=plan.project, **named)
        self.st.set_task(task_id, status="started", seq=p.msg_seq, worker=worker, model=plan.model,
                         session_id=plan.session_id, commit=task["vault_commit"], brief=task["brief"],
                         blob=p.brief.blob_sha, launched_at=time.time(),
                         resumed=self.st.data["tasks"].get(task_id, {}).get("resumed", 0) + (1 if p.resume else 0),
                         by_stop=False, project=plan.project, repo_url=plan.repo_url, bus_agent=agent,
                         engine=plan.engine)
        self.log("started", task_id=task_id, worker=worker, model=plan.model, engine=plan.engine,
                 resume=plan.resume, project=plan.project, **named)
        try:
            run, log = self._launch(p, plan, agent)
        except launcher.LaunchError as e:
            if e.reason == safegit_mod.UNSAFE:
                self.clone_unsafe(worker, Path(self.cfg.workers_root) / worker)
            self._launch_failed(task_id, s, worker, plan.project, e.reason, e.reason)
            return
        except (OSError, KeyError, ValueError) as e:
            self._launch_failed(task_id, s, worker, plan.project, "launch", type(e).__name__)
            return
        run.session = s
        run.project = plan.project
        run.max_minutes = task.get("max_minutes")  # the task's own limit, if any (only ever shortens the host's)
        run.model = plan.model
        run.engine = plan.engine
        run.warned = run.stalled = False
        self.runs[task_id] = run
        self.st.set_task(task_id, pid=run.proc.pid, proc_id=winapi.process_identity(run.proc.pid),
                         boot=winapi.boot_time(), log=str(log))

    def _launch_plan(self, p: Pending, session_id: str | None) -> SimpleNamespace:
        """What start() will launch: engine, model, policy, repository, and the session to start or resume."""
        task = p.task
        claude_cfg = getattr(self.cfg, "claude", None)  # getattr: minimal stand-in configs (tests) predate engines
        engine = task.get("engine") or getattr(self.cfg, "default_engine", "ghcp")
        claude = engine == "claude"
        if claude and claude_cfg is None:
            engine, claude = "ghcp", False  # unreachable after validation; never launch an unconfigured engine
        policy = getattr(p, "policy", None) or Policy(vault=self.vault)
        wanted = bool(p.resume or task.get("resume"))
        session_id, resume = self._session_for(task["task_id"], task["worker"], engine, claude, wanted, session_id)
        return SimpleNamespace(
            engine=engine, claude=claude, claude_cfg=claude_cfg, policy=policy, project=policy.project,
            model=task.get("model") or (claude_cfg.default_model if claude else self.default_model()),
            # A pending task from before this release has no checked URL: its short name still maps through [repos].
            repo_url=getattr(p, "repo_url", "") or f"https://github.com/{self.cfg.repos[task['repo']]}",
            repo_instructions=task.get("repo_instructions", policy.repo_instructions) is not False,
            session_id=session_id, resume=resume, resume_wanted=wanted)

    def _session_for(self, task_id: str, worker: str, engine: str, claude: bool, resume: bool,
                     session_id: str | None) -> tuple[str, bool]:
        """(session id, resume). A resume uses the given session, else this task's last one, else THIS WORKER's last
        one (a coordinator's re-task has a new task_id; coordinator-guide: "continue this worker's own last session"),
        always from the same engine and only one that ran in this worker's clone. With none usable it starts a new
        session instead."""
        clone = Path(self.cfg.workers_root) / worker
        session_ok = engines_mod.claude_session_ok if claude else launcher.session_ok
        if resume and not (session_id and session_ok(session_id, clone)):
            session_id = next((rec["session_id"] for rec in self._sessions_to_resume(task_id, worker, engine)
                               if session_ok(rec["session_id"], clone)), None)
            resume = session_id is not None
        return session_id or str(uuid.uuid4()), resume

    def _sessions_to_resume(self, task_id: str, worker: str, engine: str) -> list[dict]:
        """This task's record first, then the worker's other tasks FROM THE SAME COORDINATOR, newest first: those with
        a session from this engine (a session from the other engine can never be resumed by this one). Another
        coordinator's session is never continued: it holds that coordinator's work (prox-manager 30894, u64-security
        30865). The coordinator is the host's own record of who tasked each task, never a field of the request."""
        tasks = self.st.data["tasks"]
        own = [tasks[task_id]] if task_id in tasks else []
        coord = _coordinator_id(own[0] if own else {})
        others = sorted((rec for tid, rec in tasks.items() if tid != task_id and rec.get("worker") == worker
                         and coord and _coordinator_id(rec) == coord),
                        key=lambda rec: float(rec.get("launched_at") or 0), reverse=True)
        return [rec for rec in own + others if rec.get("session_id") and rec.get("engine", "ghcp") == engine]

    def _worker_token(self, agent: str, notes_channel: str) -> str | None:
        """Make sure the worker's bus identity exists and can read its notes channel. With OpenBao, return its
        credential (passed in SB_BUS_TOKEN, its process environment only); with DPAPI, None (it gets the store
        folder). Not isolation while workers share a user: a dedicated account is."""
        if not agent:
            raise launcher.LaunchError("identity")
        record = (self.ensure_identity(agent, self.identity_ttl()) if self.ttl_identities
                  else self.ensure_identity(agent))
        self.ensure_channel(agent, notes_channel, record if isinstance(record, dict) else None)
        token = record.get("secret") if self.openbao is not None and isinstance(record, dict) else None
        if self.openbao is not None and not token:
            raise launcher.LaunchError("identity")
        return token

    def _launch(self, p: Pending, plan: SimpleNamespace, agent: str):
        """(run, log path): identity, clone, .ds-worker.json, the engine's command and environment, then launch."""
        task, worker = p.task, p.task["worker"]
        token = self._worker_token(agent, plan.policy.notes_channel)
        clone = launcher.prepare_clone(self.cfg.workers_root, worker, plan.repo_url, task["branch"],
                                       self.cfg.gh_exe, self.cfg.git_exe, require_clean=not plan.resume)
        launcher.set_commit_identity(clone, plan.project, self.cfg.git_exe)  # B-103: the project's, never the worker's
        meta = {"name": worker, "agent": agent, "project": plan.project, "repo": plan.repo_url, "clone": str(clone),
                "branch": task["branch"]}
        temp = Path(self.cfg.workers_root) / "tmp" / f"{worker}-{p.msg_seq}"
        vault = plan.policy.vault
        if vault.referenced_files(task["vault_commit"], p.brief.text, task["brief"]):
            # B-110: this task's own export, beside its bus-client copy, removed with it when the task ends. A shared
            # export reused by later tasks at the same commit let one worker change what the next one runs (u64-security
            # 33008; the read-only attribute is the account's own to clear).
            export = vault.export(task["vault_commit"], launcher.client_dir_for(temp) / "vault")
            if export is None:
                raise launcher.LaunchError("vault-export")
            meta["vault_export"] = str(export)
        launcher.write_meta(clone, meta)
        client = launcher.client_copy(self.cfg.busclient_path, temp)  # B-104: never <home>\app in the agent's reach
        cmd, stdin_text = self._command(p, plan, meta.get("vault_export"), str(client))
        own_name = self.cfg.worker_agent(worker)
        env = launcher.worker_env(dict(os.environ), bus_ca=self.cfg.bus_ca, bus_url=self.cfg.bus_url,
                                  store=None if token else self.cfg.creds_dir, token=token, temp=temp,
                                  gh_exe=self.cfg.gh_exe, wait_timeout=self.cfg.runtime.task_wait_timeout_seconds,
                                  task_seq=p.msg_seq, coordinator=p.coordinator,
                                  notes_channel=plan.policy.notes_channel, project=plan.project,
                                  notes_name=own_name if agent != own_name else "")
        if plan.claude:
            env.update(engines_mod.CLAUDE_ENV)
            sealed_token = claudesignin_mod.token(self.signin_store)
            if sealed_token:  # Claude Code workers only (4a); launcher.worker_env dropped any inherited copy
                env[claudesignin_mod.TOKEN_ENV] = sealed_token
        log = Path(self.cfg.workers_root) / f"{worker}.log"
        head = launcher.header({"seq": p.msg_seq, "task_id": task["task_id"], "project": plan.project,
                                "repo": plan.repo_url, "brief": task["brief"], "vault_commit": task["vault_commit"],
                                "blob": p.brief.blob_sha, "model": plan.model, "engine": plan.engine,
                                "ghcp": self.ghcp_version or "?", "host": self.cfg.host_name,
                                "resume": plan.resume, "repo_instructions": plan.repo_instructions,
                                "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        run = launcher.launch(cmd, clone, env, log, temp, worker, task["task_id"], head, stdin_text=stdin_text)
        return run, log

    def _command(self, p: Pending, plan: SimpleNamespace, vault_export: str | None,
                 client: str) -> tuple[list[str], str | None]:
        """(command, stdin text) for the task's engine: Claude Code takes the prompt on stdin, Copilot CLI in -p.
        `client` is the task's own copy of the bus client (launcher.client_copy)."""
        if plan.claude:
            return launcher.build_claude(plan.claude_cfg.exe, p.brief.text, client, plan.model,
                                         plan.session_id, plan.resume, vault_export, plan.repo_instructions,
                                         plan.policy)
        return launcher.build(self.cfg.copilot_exe, p.brief.text, client, plan.model,
                              plan.session_id, plan.resume, vault_export, plan.repo_instructions, plan.policy), None

    def _launch_failed(self, task_id: str, s, worker: str, project: str, reason: str, log_reason: str) -> None:
        self.st.mark_terminal(task_id, "failed", reason=reason)
        s.post("failed", reason=reason, worker=worker, project=project)
        self.log("launch-failed", task_id=task_id, reason=log_reason)
        self.release_task_identity(task_id)

    # --- supervision --------------------------------------------------------------------------
    def supervise(self) -> None:
        now = time.time()
        rt = self.cfg.runtime
        for task_id, run in list(self.runs.items()):
            code = run.poll()
            if code is not None:
                self.finish(task_id, run, code)
                continue
            elapsed = now - run.started
            limit = self.run_limit_seconds(run)
            if elapsed >= limit:
                run.kill()
                run.poll()
                wip = self.save_wip(task_id, run, "timeout") or {}
                self.st.mark_terminal(task_id, "timed-out", exit_code=-1)
                run.session.post("timed-out", worker=run.worker, minutes=round(elapsed / 60),
                                 project=getattr(run, "project", "") or "-", **wip)
                self.end(task_id, run, "timed-out", -1)
                continue
            if elapsed >= 0.8 * limit and not run.warned:
                run.warned = True
                run.session.post("warning", worker=run.worker, minutes=round(elapsed / 60),
                                 limit_minutes=round(limit / 60))
            quiet = now - max(run.last_output, _mtime(run.log))
            if quiet >= rt.stall_minutes * 60 and not run.stalled:
                run.stalled = True
                run.session.post("stalled", worker=run.worker, quiet_minutes=round(quiet / 60))
            elif quiet < rt.stall_minutes * 60:
                run.stalled = False
            self.watch_browsers(run)

    def watch_browsers(self, run) -> None:
        """Warn when a worker starts a web browser, which its preamble forbids (u64-security 37538): each new
        Chromium profile costs a failed logon on the host's account, and a burst locks the host out. Read from the
        processes in the worker's job object, once per task per browser: `browser-started` names the worker and a fixed
        code (browsers.CODES), never a URL, command line or profile path. Warn only, for now."""
        list_ids = getattr(run.job, "process_ids", None)
        if list_ids is None:
            return
        watch = getattr(run, "browsers", None)
        if watch is None:
            watch = browsers_mod.BrowserWatch()
            run.browsers = watch
        try:
            found = watch.check(list_ids(), winapi.process_image, winapi.process_modules)
        except OSError:
            return
        for code in found:
            self.log("browser-started", worker=run.worker, code=code)

    def run_limit_seconds(self, run) -> float:
        """The worker's time limit: the host's max_runtime_hours, or the task's max_minutes when that is shorter."""
        host = self.cfg.runtime.max_runtime_hours * 3600
        own = getattr(run, "max_minutes", None)
        return min(host, own * 60) if type(own) is int and own > 0 else host

    def finish(self, task_id: str, run, code: int) -> None:
        # B-64: a failed worker's clone is held as it is, and the host runs no git in it to say so, not even to read
        # whether its branch is pushed (prox-manager 30164): `pushed` is left out, as on timed-out and interrupted.
        # A clean finish is checked, and then cleanup's, as before.
        extra = self.save_wip(task_id, run, "exit", clean=code == 0) or {}
        peak = self.peak_commit_mb(run)
        if peak is not None:  # left out, never zero, when it can't be read (prox-manager 30364)
            extra["peak_commit_mb"] = peak
        if code != 0 and getattr(run, "engine", "ghcp") == "ghcp":
            extra.update(self.engine_failure(task_id, run))
        if code == 0 and getattr(run, "engine", "ghcp") == "ghcp":
            self.copilot_worked_without_token()
        if code == 0:
            try:
                ahead = cleanup.unpushed(Path(self.cfg.workers_root) / run.worker, self.cfg.git_exe)
            except (OSError, subprocess.TimeoutExpired):
                ahead = None
            extra["pushed"] = "yes" if ahead == "" else "no"
            extra.update(self.finished_clone(run))
        kind = "finished" if code == 0 else "failed"
        self.st.mark_terminal(task_id, kind, exit_code=code)
        spent = self.read_spent(task_id)
        run.session.post(kind, worker=run.worker, exit_code=code, minutes=round((time.time() - run.started) / 60),
                         model=run.model, engine=getattr(run, "engine", "ghcp"), ghcp=self.ghcp_version or "?",
                         project=getattr(run, "project", "") or "-", **extra, **spent)
        self.end(task_id, run, kind, code, spent)

    def clone_unsafe(self, worker: str, clone: Path) -> None:
        """B-98: the host refused to run git in this clone because of its config. One log line, which is also the
        clone-unsafe-config event (u64-security alerts on it). The event takes only `worker` and `reason`, a fixed
        category (safegit.CATEGORIES); `key`, the worker's own text, stays in this host's log for an operator."""
        key = safegit_mod.unsafe_key(clone)
        self.log("clone-unsafe-config", worker=worker, reason=safegit_mod.category(key), key=key or "-")

    def finished_clone(self, run) -> dict:
        """`clone: held` on a `finished` reply when the host will keep the clone as it is (cleanup.hold_reason, the
        same rule end() applies a moment later): the coordinator learns at once that work is waiting there for a
        resume (Darkstar 31101). Never what is in it: B-64 keeps the host out of a worker's changes."""
        clone = Path(self.cfg.workers_root) / run.worker
        try:
            return {"clone": "held"} if clone.exists() and cleanup.hold_reason(clone, self.cfg.git_exe) else {}
        except (OSError, subprocess.TimeoutExpired):
            return {"clone": "held"}  # end()'s clean fails the same way and keeps it

    @staticmethod
    def peak_commit_mb(run) -> int | None:
        """The most memory the worker's whole process tree had committed at once, in MB (its Job Object's
        PeakJobMemoryUsed), or None if it can't be read. The figures the next change to capacity.TABLE is made from."""
        try:
            peak = run.job.peak_commit_bytes()
        except Exception:  # noqa: BLE001 - a missing figure must never fail a finish
            return None
        return None if not peak else max(1, round(peak / (1024 * 1024)))

    def copilot_signed_in_again(self) -> None:
        """A Copilot sign-in that succeeded (the sign-in-copilot command) makes the engine usable again (B-89). A sign-in
        made by hand at the machine takes effect when the host restarts."""
        a = self.signins.current
        if a is not None and a.tool == "copilot" and a.state == "done":
            self.record_copilot_device_signin(getattr(a, "nonce", ""))
        if getattr(self, "ghcp_signed_out", False) and a is not None and a.tool == "copilot" and a.state == "done":
            self.ghcp_signed_out = False
            self._engines_cache = None
            self.log("engine-usable", engine="ghcp", reason="signed-in")

    def record_copilot_device_signin(self, nonce: str) -> None:
        """Once per successful sign-in-copilot: from now on Copilot uses its own sign-in here, and the host takes the
        GitHub token's variables out of its environment (and so every worker's) at once (B-93)."""
        if (self.st.data.get("copilot_device_signin") or {}).get("nonce") == nonce:
            return
        self.st.data["copilot_device_signin"] = {"nonce": nonce, "since": date.today().isoformat()}
        self.st.save()
        self.apply_github_env()
        self.log("copilot-auth", auth="device")

    def copilot_worked_without_token(self) -> None:
        """A Copilot worker that finished with no GitHub token here signed in with Copilot's own sign-in: one made
        when the host was built, or by hand (the DevBox, bus-dev 30763). Record it, so a token sent later is kept but
        never takes over from it (B-93). With a token stored, a success proves nothing about a sign-in of its own."""
        if self.copilot_device_signed_in():
            return
        try:
            if githubsignin_mod.token(self.signin_store):
                return
        except (OSError, ValueError, LookupError):
            return
        self.record_copilot_device_signin("worker")

    def engine_failure(self, task_id: str, run) -> dict:
        """Why a Copilot worker failed, when Copilot itself says (enginefail; B-89). A sign-in failure makes the engine
        unusable here until a Copilot sign-in succeeds; a refused model fails only this task. Envelope keys, or {}."""
        worker_log = tail_text(Path(run.log), 8192)
        # Copilot's own log for THIS run only: Copilot names it process-<time>-<its pid>.log, and the host started
        # Copilot itself, so the pid is this worker's. Another worker's log, or an older one, never decides it
        # (prox-manager 30446). No match: the worker's own log alone decides.
        copilot_log = ""
        pid = getattr(getattr(run, "proc", None), "pid", None)
        if isinstance(pid, int):
            try:
                mine = sorted((Path.home() / ".copilot" / "logs").glob(f"process-*-{pid}.log"),
                              key=lambda p: p.stat().st_mtime)
            except OSError:
                mine = []
            if mine:
                copilot_log = tail_text(mine[-1], 65536)
        found = enginefail_mod.classify(worker_log, copilot_log)
        if not found:
            return {}
        kind, model = found
        self.log("engine-refused", task_id=task_id, worker=run.worker, reason=kind, model=model or "-")
        if kind == "engine-sign-in":
            self.ghcp_signed_out = True
            self.ghcp_signed_out_at = time.time()
            self._engines_cache = None
        return {"failure": kind, **({"failure_model": model} if model else {})}

    def save_wip(self, task_id: str, run, why: str, clean: bool = False) -> dict | None:
        """B-64: the host never stages, commits or pushes what a worker left behind, and runs no git command in its
        clone to do it (u64-security 30144, prox-manager 30133).

        Until 30 Nov 2026 it committed everything (`git add -A`) and pushed it to the task's own branch; a stray download
        landed on a reviewed pull request (bus-dev 30079). Any git command in a clone the worker can write runs on the
        worker's terms (its .git/config), so now an interruption, a failure or a timeout simply holds the clone as it is,
        tracked and untracked work alike, and says so: {"clone": "held"}. The operator or a resumed worker decides what
        happens to it. A clean finish (exit 0) is cleanup's, as before. Returns None when there is nothing to report."""
        if clean:
            return None
        clone = Path(self.cfg.workers_root) / run.worker
        if not clone.is_dir():
            return None
        self.log("clone-held", task_id=task_id, worker=run.worker, clone=str(clone), why=why)
        return {"clone": "held"}

    def read_spent(self, task_id: str) -> dict:
        """Envelope keys for what the session spent; empty (and one `usage-missing` line) on any log problem.
        GHCP: AIC from its session log. Claude Code: US dollars from the `result` line in the worker log, under their
        own keys (usd, by_model_usd), never added to AIC."""
        rec = self.st.data["tasks"].get(task_id, {})
        if rec.get("engine") == "claude":
            try:
                u = engines_mod.read_claude_usage(Path(rec.get("log") or ""), task_id)
            except Exception:  # noqa: BLE001
                u = None
            if u is None:
                self.log("usage-missing", task_id=task_id, engine="claude")
                return {}
            spent = {"usd": u["usd"], "calls": u["calls"], "by_model_usd": u["by_model_usd"]}
            if u.get("model_observed"):
                spent["model_observed"] = u["model_observed"]
            return spent
        try:
            u = usage.read_usage(self.st.data["tasks"][task_id]["session_id"])
        except Exception:  # noqa: BLE001
            u = None
        if u is None:
            self.log("usage-missing", task_id=task_id)
            return {}
        spent = {"aic": u["aic"], "calls": u["calls"], "by_model": u["by_model"]}
        if u.get("model_observed"):
            spent["model_observed"] = u["model_observed"]
        return spent

    def end(self, task_id: str, run, status: str, code: int, spent: dict | None = None) -> None:
        self.runs.pop(task_id, None)
        self.release_task_identity(task_id)  # phase 2: retired by the SPN as soon as its task is over
        peak = self.peak_commit_mb(run)  # before the job closes: afterwards it can't be read
        try:
            run.job.close()
        except Exception:  # noqa: BLE001
            pass
        if run.temp.exists() and not remove_tree(run.temp):
            self.log("temp-delete-failed", task_id=task_id, worker=run.worker)  # the sweep retries it
        if not launcher.remove_client_copy(run.temp):
            self.log("client-delete-failed", task_id=task_id, worker=run.worker)
        clone = Path(self.cfg.workers_root) / run.worker
        cleaned, reason, names = (cleanup.clean_after_finish(clone, code, self.cfg.salvage_dir,
                                                             f"{run.worker}-{task_id}", self.cfg.cleanup.salvage_cap_mb,
                                                             self.cfg.git_exe)
                                  if status == "finished" else (False, status, []))
        if reason == safegit_mod.UNSAFE:
            self.clone_unsafe(run.worker, clone)
        held = self.held_reasons()
        if cleaned:
            held.pop(run.worker, None)
        else:
            held[run.worker] = reason
        self.st.data["held_reasons"] = held
        self.st.data["held_clones"] = sorted(held)
        if clone.exists():
            os.utime(clone)
        self.st.set_task(task_id, status=status, exit_code=code, cleaned=cleaned)
        self.log("ended", task_id=task_id, status=status, exit_code=code, clean=reason, salvaged=len(names),
                 peak_commit_mb="-" if peak is None else peak, engine=getattr(run, "engine", "ghcp"),
                 project=getattr(run, "project", "") or "-",
                 **{k: v for k, v in (spent or {}).items() if k in ("aic", "usd", "model_observed")})
        for n in names:
            self.log("salvaged", task_id=task_id, file=n)

    # --- restart recovery (section 14) --------------------------------------------------------
    def recover(self) -> None:
        """Start-up sweep. Only tasks the state file records as running (`started`) or as accepted but not
        started (`claiming`, `claimed`) are looked at; a
        terminal task (finished, failed, timed-out, interrupted, refused, ...) is never re-reported.

        A running task's worker is matched by recorded pid and process start time. Normally it is already
        dead: its job object has KILL_ON_JOB_CLOSE and the job handle died with the previous host process.
        If it is somehow still alive it is killed, not adopted (this process holds no job handle, pipe or
        timer for it, so it cannot be supervised); its work stays in the clone. Only once the worker is
        gone is the task marked `interrupted` (state first) and the reply posted, exactly once.

        A task the previous process accepted or claimed but never started (`claiming`, `claimed`) is
        marked `yielded` (state first) and reported with a `yield` reply (reason `restart`), so the
        coordinator knows to re-post it; it is never silently dropped."""
        boot = winapi.boot_time()
        for task_id, rec in list(self.st.data["tasks"].items()):
            if rec.get("status") in ("claiming", "claimed"):
                claimed = rec.get("status") == "claimed"
                self.st.mark_terminal(task_id, "yielded", reason="restart")
                self.post(REPLY_KIND, reply_text("yield", task_id, rec.get("digest", ""), self.cfg.host_name,
                                                 reason="restart", worker=rec.get("worker")),
                          reply_to=rec.get("seq"))
                self.log("yielded", task_id=task_id, reason="restart", claimed=claimed)
        for task_id in self.st.running_task_ids():
            rec = self.st.data["tasks"][task_id]
            pid, ident = int(rec.get("pid") or 0), rec.get("proc_id")
            if pid and ident and winapi.process_identity(pid) == ident and not winapi.terminate_pid(pid):
                self.log("orphan-alive", task_id=task_id, pid=pid)
                continue
            cause = ("update" if rec.get("update_stop") else
                     "reboot" if boot > float(rec.get("launched_at", 0)) else "restart")
            self.st.mark_terminal(task_id, "interrupted", cause=cause, exit_code=-1)
            self.post(REPLY_KIND, reply_text("interrupted", task_id, rec.get("digest", ""), self.cfg.host_name,
                                             worker=rec.get("worker"), cause=cause),
                      reply_to=rec.get("seq"))
            # A worker stopped for a self-update (its folder held as it is, B-64) resumes once, as after a reboot.
            if (cause in ("reboot", "update") and self.cfg.runtime.resume_after_reboot and not rec.get("by_stop")
                    and int(rec.get("resumed", 0)) < 1):
                self.resumes.append(task_id)
            self.log("interrupted", task_id=task_id, cause=cause)

    def do_resumes(self) -> None:
        """Resume once after a reboot: task re-read from the bus, brief re-read from the vault."""
        if not self.resumes or self.bus is None or self.channel_state != "ok":
            return
        task_id = self.resumes.pop(0)
        rec = self.st.data["tasks"].get(task_id, {})
        seq = rec.get("seq")
        try:
            msgs = self.bus.read(self.cfg.channel, int(seq) - 1, 1)
        except (BusError, OSError, ValueError, TypeError):
            self.log("resume-skipped", task_id=task_id, reason="bus")
            return
        m = next((x for x in msgs if x["seq"] == seq), None)
        if m is None:
            self.log("resume-skipped", task_id=task_id, reason="message")
            return
        decision = validate_task(m, self.context(), resume=True)
        if not decision.accepted or decision.task["task_id"] != task_id:
            self.log("resume-skipped", task_id=task_id, reason=decision.reason or "task_id")
            return
        recorded = self.task_coordinator(task_id)
        if recorded is not None and recorded != decision.coordinator:
            self.log("resume-skipped", task_id=task_id, reason="coordinator")
            return
        session = ClaimSession(self.bus, self.cfg.channel, self.cfg.host_name, seq, task_id, decision.digest,
                               self.pinned_hosts(), decision.coordinator, self.cfg.settle_seconds)
        self.start(Pending(session, decision.task, seq, decision.brief, time.time(), resume=True,
                           coordinator=decision.coordinator), session_id=rec.get("session_id"))

    # --- heartbeat, maintenance, control ------------------------------------------------------
    def heartbeat_line(self) -> str:
        s = self.sample
        parts = [f"host={self.cfg.host_name}", f"state={self.reported_state()}",
                 f"workers={len(self.runs)}/{self.cfg.resources.max_workers}"]
        if s:
            parts += [f"commit={s.commit_pct:.0f}%", f"ram_free={s.free_phys / resources.GB:.1f}GB",
                      f"disk_free={s.free_disk / resources.GB:.0f}GB"]
        parts += self.cpu_fields()
        root = Path(self.cfg.workers_root)
        held = [w for w in self.st.data.get("held_clones", []) if (root / w).exists()]
        # engines= lists what a task may use here now; the default is marked with *.
        parts.append("engines=" + (",".join(e + ("*" if e == self.cfg.default_engine else "")
                                            for e in self.available_engines()) or "none"))
        parts += [f"ghcp={self.ghcp_version or '?'}", f"model={self.default_model()}",
                  f"models={','.join(self.cfg.allowed_models)}"]
        if self.cfg.claude is not None:
            parts.append(f"claude_models={','.join(self.cfg.claude.allowed)}")
        if self.cfg.denied_models:
            parts.append(f"denied={','.join(self.cfg.denied_models)}")
        parts += [f"clones={self.clones_on_disk()}", f"held_clones={len(held)}"]
        if self.st.data.get("strays"):
            parts.append(f"strays={len(self.st.data['strays'])}")
        parts.append(f"fleet={self.fleet.label if self.fleet else self.fleet_status}")
        parts.append(f"release={update_mod.installed(self.app_dir)['version']}")
        # user=: the Windows account the host (and so every worker) runs as. Mid-line on purpose: the line's start
        # (host= state= workers= commit=) and its optional trailing flags are parsed by others. Monitoring can alert on
        # Claude workers under any account but a dedicated one.
        parts.append(f"user={os.environ.get('USERNAME', '?')}")
        if self.ustate.get("phase") == "announced":
            parts.append(f"update={self.ustate.get('version', '?')}@{self.cfg.update.window}")
        if self.ghcp_ok is False:
            parts.append("ghcp_ok=False")
        if self.restart_pending:
            parts.append(f"restart-pending@{self.cfg.update.windows_restart}")
        if any(getattr(v, "last_fetch_ok", None) is False for v in self.all_vaults()):
            parts.append("vault=failing")  # any coordinator's notes mirror whose last fetch failed
        if self.openbao is not None:
            parts.append(f"openbao={'ok' if self.openbao_ok else 'unreachable'}")
            left = self.leaf_hours_left()
            parts.append(f"leaf={'none' if left is None else f'{max(left, 0):.0f}h'}")
        return " ".join(parts)

    def heartbeat(self, reply_to: int | None = None) -> None:
        self.refresh_sample(force=True)
        status = self.status_json()
        self.post("status", self.heartbeat_line(), reply_to=reply_to, queue=False,
                  metadata=hoststatus.metadata(status))
        self.status_key, self.status_posted_at = hoststatus.change_key(status), time.time()
        self.cpu_window = []  # the next heartbeat reports the CPU since this one
        minutes =self.cfg.heartbeat_running_minutes if self.runs else self.cfg.heartbeat_idle_minutes
        self.next_heartbeat = time.time() + 60 * minutes

    def status_facts(self) -> hoststatus.Facts:
        """What the App's hosts page needs (docs/app-host-integration.md section 1), from what the host already has."""
        inst = update_mod.installed(self.app_dir)
        usable = set(self.available_engines())
        engines = [{"name": "ghcp", "version": self.ghcp_version,
                    "signed_in": False if getattr(self, "ghcp_signed_out", False) else None, "usable": "ghcp" in usable,
                    "default": self.cfg.default_engine == "ghcp", "installed": bool(engines_mod.resolve(
                        self.cfg.copilot_exe))}]
        if self.cfg.claude is not None:
            engines.append({"name": "claude", "version": None, "signed_in": engines_mod.claude_signed_in(),
                            "usable": "claude" in usable, "default": self.cfg.default_engine == "claude",
                            "installed": bool(engines_mod.resolve(self.cfg.claude.exe))})
        engines = [e for e in engines if e["installed"]]
        s = self.sample
        verdict = resources.check(s, self.cfg.resources, self.active()) if s is not None else None
        left = self.leaf_hours_left() if self.openbao is not None else None
        listed = self.listed_in_fleet()
        return hoststatus.Facts(
            signers_serial=signerdocs.applied_serial(engineupdate.folder() / "signers"),
            host=self.cfg.host_name, agent=self.cfg.host_agent, version=inst["version"], serial=inst["serial"],
            started_at=self.started_at,
            interval_s=60 * (self.cfg.heartbeat_running_minutes if self.runs else self.cfg.heartbeat_idle_minutes),
            reported_state=self.reported_state(), account=os.environ.get("USERNAME", "?"),
            dedicated=bool(getattr(self.cfg, "dedicated_account", False)), engines=engines, busy=len(self.runs),
            max_workers=self.cfg.resources.max_workers, claiming=len(self.pending),
            held_clones=len(self.st.data.get("held_clones", [])), outbox=len(self.st.data["outbox"]),
            fleet={"source": ("git" if self.fleet.commit else "bus") if self.fleet is not None else "config",
                   "serial": self.fleet.serial if self.fleet else None,
                   "coordinators": [p.agent_name for p in self.coordinators()], "state": self.fleet_status},
            listed_in_fleet=listed,
            update=({"version": self.ustate.get("version", "?"),
                     "when": "idle" if self.update_now else self.cfg.update.window}
                    if self.ustate.get("phase") == "announced" else None),
            bus_ok=self.bus_state != "down", channel_ok=self.channel_state != "missing",
            openbao_ok=None if self.openbao is None else bool(self.openbao_ok),
            leaf_expiring=left is not None and left < self.cfg.openbao.ask_below_hours and self.leaf_renew_failing,
            rolled_back=self.ustate.get("phase") == "rolled-back",
            resource_problem={"disk": "disk-low", "commit": "memory-high", "ram": "memory-high"}.get(
                verdict[0] if verdict else ""),
            resource_detail=self.memory_detail(verdict, s),
            limits=self.limits_in_use(),
            tools=engineupdate.read_tools() if self.dedicated() else None,
            limits_cannot_admit=self.cannot_admit_detail(),
            isolation_weak=bool((read_json_file(self.cfg.state_dir / "isolation.json") or {}).get("exec_hits")),
            engine_update_interrupted=self.dedicated() and engineupdate.marker_interrupted(),
            self_check_failed=(self.self_check is not None and self.self_check.failed) or self.system_check_failed(),
            self_check_refuses=self.self_check is not None and self.self_check.refuses,
            identity_retire_failed=self.identity_retire_failing,
            identity_retire_unconfirmed=self.identity_retire_unconfirmed,
            last_command=self.st.data.get("last_command"),
            release_source=self.release_where.label(), release_unreachable=self.release_unreachable,
            release_redirect_refused=bool(self.release_where.refused),
            extra_warnings=["events-refused"] if self.events_park.count() else [], **self.dashboard_facts())

    def dashboard_facts(self) -> dict:
        """The v2-only facts (section 1a): what the desktop panel shows, never a task id, path or repository name."""
        now, s = time.time(), self.sample
        since = self.started_at
        tasks = {k: 0 for k in hoststatus.TASK_OUTCOMES}
        for rec in self.st.data["tasks"].values():
            if rec.get("status") in tasks and float(rec.get("updated", 0) or 0) >= since:
                tasks[rec["status"]] += 1
        return {
            # task_id, worker and launched_at: the exact task, for the App's Stop (B-101); operator-only.
            "running": [{"slot": r.worker, "engine": getattr(r, "engine", "ghcp"), "model": getattr(r, "model", "?"),
                         "minutes": round((now - r.started) / 60), "task_id": tid, "worker": r.worker,
                         "launched_at": self.launched_second(tid, r)} for tid, r in self.runs.items()],
            "machine": {} if s is None else {"cpu_pct": self.cpu_now, "commit_pct": s.commit_pct,
                                             "ram_free_gb": s.free_phys / resources.GB,
                                             "disk_free_gb": s.free_disk / resources.GB},
            "bus_state": self.bus_state, "channel": self.cfg.channel, "channel_state": self.channel_state,
            "model": self.default_model(), "ghcp_ok": self.ghcp_ok, "tasks": tasks, "pwsh": self.pwsh_version(),
            "sign_in": self.signins.status(),
            **self.claude_signin_facts(),
            **self.github_signin_facts(),
            "signers": [{"fingerprint": s.fingerprint, "key_type": s.key_type, "namespaces": s.namespaces}
                        for s in signing.read_signers(self.signers)],
            "signers_total": signing.count_signer_lines(self.signers),
        }

    def claude_signin_facts(self) -> dict:
        """The status's sign_in_key, claude_token_since and claude_token_old (section 4a); never the token itself. A
        store that can't be read gives nothing rather than stopping the status."""
        try:
            since = claudesignin_mod.since(self.signin_store)
            return {"sign_in_key": claudesignin_mod.key_status(self.signin_store), "claude_token_since": since,
                    "claude_token_old": claudesignin_mod.is_old(since, date.today())}
        except (OSError, ValueError, LookupError):
            return {}

    def github_signin_facts(self) -> dict:
        """The status's github_token_since, github_token_expires and their state (B-01 piece 2); never the token. A store
        that can't be read gives nothing rather than stopping the status."""
        try:
            store = self.signin_store
            expires = githubsignin_mod.expires(store)
            return {"github_token_since": githubsignin_mod.since(store), "github_token_expires": expires,
                    "github_token_state": githubsignin_mod.state(expires, date.today()), "copilot_auth": self.copilot_auth()}
        except (OSError, ValueError, LookupError):
            return {}

    def pwsh_version(self) -> str | None:
        """PowerShell 7's version, for the status (a zip install that Wazuh can't see, so monitoring needs it here).
        Asked once an hour; None if pwsh can't be found or run."""
        now = time.time()
        cached = getattr(self, "_pwsh", None)
        if cached is not None and now - cached[0] < 3600:
            return cached[1]
        # The bootstrap's pinned install first: a pwsh earlier on the account's PATH (a folder it can write) would
        # otherwise be run instead and make this field, which monitoring alerts on, report the wrong version
        # (u64-security, #humans 28988). PATH only when the pinned one is absent.
        exe = next((p for p in PWSH_PATHS if os.path.isfile(p)), None) or shutil.which("pwsh")
        version = None
        if exe:
            try:
                r = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command",
                                    "$PSVersionTable.PSVersion.ToString()"], capture_output=True, text=True,
                                   timeout=60, stdin=subprocess.DEVNULL)
                out = r.stdout.strip()
                version = out if r.returncode == 0 and hoststatus.PWSH_RE.fullmatch(out) else None
            except (OSError, subprocess.TimeoutExpired):
                version = None
        self._pwsh = (now, version)
        return version

    def status_json(self) -> dict:
        return hoststatus.build(self.status_facts())

    def push_status_if_due(self) -> None:
        """The App's Hosts dashboard (section 1a): POST the v2 snapshot to the bus as this host, every minute and on a
        change (at most every 10 s). The heartbeat message is separate and unchanged. A refusal (404: an older bus;
        403: not yet marked as a host on the bus; another code: a contract mismatch) is logged once and retried hourly,
        so a host is ready before its bus is."""
        now = time.time()
        call = getattr(self.bus, "call", None)  # None: no bus, or a test's bus without raw calls (tests/conftest.py)
        if call is None or now < self.push_after or now - self.push_at < STATUS_PUSH_MIN_GAP:
            return
        snap = hoststatus.build_v2(self.status_facts())
        # A bus that doesn't know the newer admin-only fields yet refuses the whole snapshot (400). Then they're left
        # out and offered again hourly, so hosts and buses can be updated in either order (as `pwsh` was).
        newer_off = now < getattr(self, "newer_fields_off_until", 0.0)
        sent = hoststatus.without_newer(snap) if newer_off else snap
        key = hoststatus.change_key(sent)
        if key == self.push_key and now - self.push_at < STATUS_PUSH_SECONDS:
            return
        self.push_at = now
        try:
            code, _ = call("POST", STATUS_PUSH_PATH, body=hoststatus.body(sent))
        except (BusError, OSError, ValueError) as e:  # the bus unreachable (shown by bus_state anyway), or over the cap
            self.log("status-push-failed", error=type(e).__name__)
            return
        if code in (200, 201, 204):
            self.push_key = key
            if self.push_refused is not None:
                self.log("status-push-ok", after=self.push_refused)
                self.push_refused = None
        elif code == 429 or 500 <= code <= 599:
            # Busy or briefly unavailable (a 503 while the bus restarts): a minute's pause, never the hourly backoff.
            # A 503 at 15:40 on the test VM (2 Dec) froze its status for an hour, and the App offered a stop for a task
            # that had already ended (refused not-running, as it should be).
            self.push_after = now + 60
        elif code == 400 and not newer_off and hoststatus.has_newer(snap):
            # Not a refusal of the host: the next push (after the bus's 10 s gap) goes without the newer fields.
            if getattr(self, "newer_fields_off_until", 0.0) == 0.0:
                self.log("status-push-without-newer-fields")
            self.newer_fields_off_until = now + STATUS_PUSH_BACKOFF
        else:
            if self.push_refused != code:
                self.log("status-push-refused", status=code)
                self.push_refused = code
            self.push_after = now + STATUS_PUSH_BACKOFF

    def offer_fleet_if_due(self) -> None:
        """While the bus holds no fleet (its last fetch answered 404), a host that reads the fleet from the bus offers
        the one it accepted, so the App can publish it unchanged with no file (bus 0.2.75; bus-dev #humans 29304,
        u64-security 29303). At most every fleet refresh. 204 is logged once per serial. 409 means the bus holds one
        now, so it stops. Any other refusal (404: an older bus; 403: not marked as a host) is logged once and
        retried hourly, as the status push is."""
        now = time.time()
        call = getattr(self.bus, "call", None)
        if (call is None or self.cfg.fleet_source not in ("bus", "either") or now < self.offer_after
                or not getattr(self.fleet_sync, "bus_holds_none", False)):
            return
        body = self.fleet_sync.offer_body(self.fleet)
        if body is None:
            return
        self.offer_after = now + 60 * max(1, self.cfg.fleet_refresh_minutes)
        try:
            code, _ = call("POST", fleet_mod.OFFER_PATH, body=body)
        except (BusError, OSError, ValueError) as e:
            self.log("fleet-offer-failed", error=type(e).__name__)
            return
        self._fleet_offer_answer(code, body["serial"], now)

    def _fleet_offer_answer(self, code: int, serial: int, now: float) -> None:
        if code in (200, 201, 204):
            if self.offer_logged != ("offered", serial):
                self.log("fleet-offered", serial=serial)
                self.offer_logged = ("offered", serial)
        elif code == 409:
            self.fleet_sync.bus_holds_none = False  # the bus holds a fleet now: the next refresh reads it
            self.log("fleet-offer-held")
        elif code == 429:
            self.offer_after = now + 60
        else:
            if self.offer_logged != ("refused", code):
                self.log("fleet-offer-refused", status=code)
                self.offer_logged = ("refused", code)
            self.offer_after = now + STATUS_PUSH_BACKOFF

    def track_problem(self) -> None:
        """A `problem-raised` / `problem-cleared` line (and event, section 1b) when the status's problem code changes.
        Checked at most every 10 s, whatever the bus says."""
        now = time.time()
        if now - self.problem_checked < STATUS_PUSH_MIN_GAP:
            return
        self.problem_checked = now
        code = hoststatus.problem_of(self.status_facts())
        if code == self.problem_code:
            return
        if self.problem_code:
            self.log("problem-cleared", code=self.problem_code)
        if code:
            self.log("problem-raised", code=code)
        self.problem_code = code

    def push_events_if_due(self) -> None:
        """Send queued host events (section 1b) to the bus, up to 20 a call, at most every 5 s. The queue is on disk,
        so nothing is lost while the bus is away. A 400 or 413 means the bus can't store the call (an older bus that
        doesn't know a type, most often), and one such event refuses the whole call: so the same events go again ONE
        AT A TIME, and only one the bus refuses on its own is set aside, PARKED (hostevents.Park), never deleted
        (u64-security, #humans 29584/29589). 403 or 404 (an older bus, or not marked as a host yet): kept, retried
        hourly. 429: a minute."""
        queue = getattr(self.log, "events", None)
        call = getattr(self.bus, "call", None)
        now = time.time()
        if queue is None or call is None or now < self.events_after or now - self.events_at < EVENTS_MIN_GAP:
            return
        self.reoffer_parked_events_if_due(queue, now)
        batch = queue.first(self.cfg.host_agent, 1 if self.events_single else hostevents.MAX_EVENTS)
        if not batch:
            self.events_single = 0
            return
        self.events_at = now
        try:
            code, _ = call("POST", EVENTS_PATH, body=hostevents.body(self.cfg.host_agent, batch))
        except (BusError, OSError, ValueError) as e:
            self.log("host-events-failed", error=type(e).__name__)
            return
        if code in (200, 201, 204):
            queue.remove({e["id"] for e in batch})
            self.events_refused = None
            self.events_single = max(0, self.events_single - 1)
        elif code in (400, 413) and len(batch) > 1:
            self.events_single = len(batch)   # the same events again, one at a time: nothing is set aside yet
            self.log("host-events-split", status=code, events=len(batch))
        elif code in (400, 413):
            queue.remove({batch[0]["id"]})
            self.log("host-events-parked", status=code, type=batch[0]["type"])
            for t in self.events_park.add(batch[0], now):
                self.log("host-events-park-dropped", type=t)
            self.events_single = max(0, self.events_single - 1)
        elif code == 429:
            self.events_after = now + 60
        else:
            if self.events_refused != code:
                self.log("host-events-refused", status=code)
                self.events_refused = code
            self.events_after = now + STATUS_PUSH_BACKOFF

    def reoffer_parked_events_if_due(self, queue, now: float) -> None:
        """Parked events go back to the front of the queue, one at a time, when the bus has come back since they were
        parked (an upgrade restarts it, and the new bus may know them) and at least every PARK_RETRY."""
        back = self.bus_state == "ok" and self.events_bus_seen == "down"
        self.events_bus_seen = self.bus_state
        if not back and now - self.events_reoffered_at < hostevents.PARK_RETRY:
            return
        self.events_reoffered_at = now
        events, too_old = self.events_park.take_all(now)
        for t in too_old:
            self.log("host-events-park-dropped", type=t)
        if events:
            queue.prepend(events)
            self.events_single = max(self.events_single, len(events))
            self.log("host-events-reoffered", events=len(events))

    def status_if_changed(self) -> None:
        """Post the status at once when something the App shows changes (state, warnings, problem, update, engines'
        sign-in, fleet), at most every 30 seconds; otherwise it goes with the next heartbeat."""
        if self.bus is None or getattr(self, "status_key", None) is None:
            return  # nothing posted yet: the first status goes with the first heartbeat
        if time.time() - getattr(self, "status_posted_at", 0.0) < 30:
            return
        if hoststatus.change_key(self.status_json()) != getattr(self, "status_key", None):
            self.heartbeat()

    def heartbeat_if_due(self) -> None:
        if time.time() >= self.next_heartbeat:
            self.heartbeat()
        elif self.runs:
            # a worker started since the last beat: shorten the interval to the running cadence
            self.next_heartbeat = min(self.next_heartbeat, time.time() + 60 * self.cfg.heartbeat_running_minutes)

    def in_window(self) -> bool:
        now = datetime.now().strftime("%H:%M")
        return self.cfg.ghcp.window_start <= now < self.cfg.ghcp.window_end

    def dedicated(self) -> bool:
        return getattr(self.cfg, "dedicated_account", False) is True

    def machine_updating_engines(self) -> bool:
        """On a dedicated host: is the machine's SYSTEM task replacing an agent program, or did one stop part-way
        (engineupdate)? Admission stays closed until the updater itself removes its marker."""
        return self.dedicated() and engineupdate.marker_present()

    def system_check(self) -> dict | None:
        """This host's entry in the machine's SYSTEM check (engineupdate.read_app_check), by its home folder's name."""
        r = engineupdate.read_app_check()
        return (r or {}).get("hosts", {}).get(Path(self.cfg.home).name)

    def system_check_failed(self) -> bool:
        return self.dedicated() and (self.st.data.get("system_check") or {}).get("state") == "failed"

    def app_check_tick(self) -> None:
        """B-104 part 2, P1: report the machine's own check of this host's code once per change (at most once a
        minute). A failure is logged as self-check-failed with the reason prefixed system- (so it's told apart from the
        host's own start check), raised as that host event, and is the status problem self-check-failed."""
        now = time.time()
        if not self.dedicated() or now - getattr(self, "app_check_read", 0.0) < 60:
            return
        self.app_check_read = now
        mine = self.system_check()
        if mine is None:
            return
        kept = self.st.data.get("system_check") or {}
        if (kept.get("state"), kept.get("reason")) == (mine["state"], mine["reason"]):
            return
        self.st.data["system_check"] = mine
        self.st.save()
        if mine["state"] == "failed":
            self.log("self-check-failed", reason=f"system-{mine['reason'] or 'unknown'}", detail="machine-check",
                     enforced=False, serial=mine["serial"])
        else:
            self.log("system-check", state=mine["state"], serial=mine["serial"])

    def engine_update_tick(self) -> None:
        """On a dedicated host: log each new outcome of the machine's engine updater once (they become the host events
        tool-updated / tool-update-failed), and take Copilot's state from it. Read at most once a minute."""
        now = time.time()
        if not self.dedicated() or now - getattr(self, "engine_checked", 0.0) < 60:
            return
        self.engine_checked = now
        result = engineupdate.read_result()
        seen = self.st.data.get("engine_result_at")
        if seen is None:
            # The first look at the machine's updater (a new host, or one just upgraded to code that reads it): a result
            # already there is history, not news. Only runs that finish from now on are reported. On the test VM (29 Nov)
            # a result left from before was replayed as a new failure and took the host's only engine offline.
            self.st.data["engine_result_at"] = result["written_at"] if result else 0
            self.st.save()
            return
        if result is None or result["written_at"] <= seen:
            return
        self.st.data["engine_result_at"] = result["written_at"]
        self.st.save()
        for r in result["results"]:
            if r["outcome"] == "updated":
                self.log("tool-updated", tool=r["tool"], version=r["after"], previous=r["before"])
            elif r["outcome"] == "failed":
                self.log("tool-update-failed", tool=r["tool"], reason=r["reason"])
            if r["tool"] == "ghcp" and r["outcome"] in ("updated", "current", "failed"):
                self.ghcp_ok, self.ghcp_version = self.ghcp_after_machine_update(r)
        # B-106: the tool list's installs, each once (tool-updated / tool-update-failed, as the engines'; a failed one's
        # reason is its fixed code, which u64-security's 100869 matches). A dry run's would-install is the log's only.
        for e in result.get("tool_events", []):
            if e["outcome"] == "installed":
                self.log("tool-updated", tool=e["tool"], version=e["version"] or "-", previous="-")
            elif e["outcome"] == "failed":
                self.log("tool-update-failed", tool=e["tool"], reason=e["reason"])
            else:
                self.log("tool-dry-run", tool=e["tool"], version=e["version"] or "-")

    def ghcp_after_machine_update(self, r: dict) -> tuple[bool, str | None]:
        """Copilot's state after one finished run of the machine's updater: (usable, version).

        A finished run ("done": the only kind read_result returns) left every tool checked, or restored from its backup
        and checked. A tool it couldn't vouch for leaves the marker in place, which keeps admission closed. So a failed
        update means the old, verified program is still there: keep working on it, as long as THIS account can run it
        (u64-security 29593, prox-manager 29594). Taking the host offline for a failure that changed nothing would be
        an outage with no security gain. restore-failed never appears in a finished run; it is refused anyway."""
        if r["outcome"] == "failed" and r["reason"] == "restore-failed":
            return False, self.ghcp_version
        if r["outcome"] == "current":
            return True, self.ghcp_version
        version = ghcp.version(self.cfg.copilot_exe)   # run as the host's own standard account
        return version is not None, version or self.ghcp_version

    def ghcp_tick(self, now: float) -> None:
        """The agent programs' updates, once a loop. A dedicated host only reads the machine's updater
        (engine_update_tick); any other host updates its own per-user Copilot CLI in the window, when idle."""
        idle = not self.runs and not self.pending
        if self.update_when_idle and idle:
            self.update_when_idle = False
            self.update_ghcp()
        if self.dedicated():
            self.engine_update_tick()
            self.app_check_tick()
            self.apply_record_tick()
            return
        today = datetime.now().strftime("%Y-%m-%d")
        if not self.in_window() or self.st.data.get("last_ghcp_day") == today:
            return
        if now - self.st.data.get("ghcp_attempt", 0) < 60 * self.cfg.ghcp.retry_minutes:
            return
        self.st.data["ghcp_attempt"] = now
        if idle:
            self.update_ghcp()
        else:
            self.log("ghcp-deferred", reason="workers-running")

    def update_ghcp(self) -> None:
        if self.dedicated():
            # The machine's task updates machine-wide tools; this account can't, and mustn't (#humans 29443/29444).
            self.log("ghcp-update-skipped", reason="machine-task")
            return
        self.maintenance = True
        self.write_status()
        try:
            result = ghcp.update(self.cfg.copilot_exe, self.cfg.ghcp_backup_dir, self.cfg.ghcp.winget_id)
        finally:
            self.maintenance = False
        self.ghcp_version = result.after or self.ghcp_version
        self.ghcp_ok = result.ok
        self.st.data["last_ghcp_day"] = datetime.now().strftime("%Y-%m-%d")
        self.st.save()
        self.post("status", f"host={self.cfg.host_name} {result.line}")
        self.log("ghcp-update", ok=result.ok, before=result.before, after=result.after)

    def openbao_tick(self, force: bool = False) -> None:
        """Unauthenticated health check every [openbao] check_minutes. A change of state is logged and posted once,
        in fixed wording that security monitoring may match."""
        if self.openbao is None:
            return
        now = time.time()
        if not force and now < self.next_openbao_check:
            return
        self.next_openbao_check = now + 60 * self.cfg.openbao.check_minutes
        self.renew_leaf_if_due(now)
        try:
            self.bootstrap_tick(now)
        except Exception as e:  # noqa: BLE001 - self-enrolment never stops the host
            self.log.error("leaf-bootstrap-error", e)
        ok = self.openbao.health()
        if ok == self.openbao_ok:
            return
        self.openbao_ok = ok
        self.log("openbao-reachable" if ok else "openbao-unreachable")
        self.post("status", f"host={self.cfg.host_name} {OPENBAO_UP if ok else OPENBAO_DOWN}")

    def leaf_hours_left(self) -> float | None:
        end = openbao_mod.leaf_not_after(self.cfg.leaf_dir / openbao_mod.LEAF_CRT)
        return None if end is None else (end - time.time()) / 3600

    def renew_leaf_if_due(self, now: float) -> None:
        """Hourly; renews over mTLS when under 48 h are left. A failure is logged and retried next hour: the leaf
        lasts 72 h, so a long CA outage shows first as leaf=<hours> falling in the heartbeat."""
        if now < self.next_leaf_renew:
            return
        self.next_leaf_renew = now + 3600
        left = self.leaf_hours_left()
        if left is None or left >= openbao_mod.RENEW_BELOW_HOURS:
            return
        ob = self.cfg.openbao
        try:
            chain = openbao_mod.renew_leaf(ob.ca_url, ob.ca or self.cfg.bus_ca, self.cfg.leaf_dir)
            openbao_mod.write_leaf(self.cfg.leaf_dir, chain)
            self.leaf_renew_failing = False
            self.log("leaf-renewed", hours_left=round(self.leaf_hours_left() or 0))
        except OSError as e:
            self.leaf_renew_failing = True
            self.log("leaf-renew-failed", status=getattr(e, "status", 0), what=getattr(e, "what", type(e).__name__),
                     hours_left=round(left))

    # --- S11 self-enrolment: ask for a token, enrol with the one that arrives in the drop -------------------
    @property
    def leaf_san(self) -> str:
        """This host's leaf name: the one on the leaf it holds (an expired leaf still names it), else
        <prefix>.<openbao.san_domain>, else "" (no leaf and no domain: it cannot ask for one)."""
        held = openbao_mod.leaf_san(self.cfg.leaf_dir / openbao_mod.LEAF_CRT)
        if held:
            return held[0]
        domain = getattr(self.cfg.openbao, "san_domain", "")
        return f"{self.cfg.openbao_prefix}.{domain}" if domain else ""

    def post_leaf(self, text: str) -> bool:
        """One line in the leaf channel (subscribed once). Fixed wording; security monitoring may pair these."""
        if self.bus is None:
            return False
        ch = self.cfg.openbao.leaf_channel
        try:
            if not self.leaf_subscribed:
                self.bus.call("PUT", "/api/subscriptions/" + ch)
                self.leaf_subscribed = True
            self.bus.post(ch, "status", text)
            return True
        except (BusError, OSError, ValueError) as e:
            self.log("leaf-post-failed", status=getattr(e, "status", 0))
            return False

    def bootstrap_tick(self, now: float) -> None:
        if not self.leaf_san:
            if not getattr(self, "_warned_no_san", False):
                self._warned_no_san = True
                self.log("leaf-no-name", hint="no leaf and no [openbao] san_domain: run setup\\30-openbao.ps1 -San")
            return
        drop = Path(self.cfg.openbao.bootstrap_dir)
        token_file = drop / f"{self.leaf_san}.token"
        if self.leaf_issued_unposted and self.post_leaf(f"leaf-issued san={self.leaf_san}"):
            self.leaf_issued_unposted = False
        if token_file.is_file():
            self.enrol_from_drop(token_file)
            return
        left = self.leaf_hours_left()
        self.sync_needed_file(drop, valid=left is not None and left > 0)
        need = left is None or left <= 0 or (left < self.cfg.openbao.ask_below_hours and self.leaf_renew_failing)
        # No leaf_authority: nobody on the bus mints tokens at this site, so the host asks by file only.
        if need and now >= self.next_leaf_ask and self.cfg.openbao.leaf_authority:
            ob = self.cfg.openbao
            if self.post_leaf(f"@{ob.leaf_authority} leaf-needed san={self.leaf_san}"):
                self.next_leaf_ask = now + 3600  # a token minter gives at most one per SAN per hour anyway
                self.log("leaf-needed", san=self.leaf_san, hours_left=-1 if left is None else round(left))

    def sync_needed_file(self, drop: Path, valid: bool) -> None:
        """<san>.needed asks the token minter by file when the host cannot ask on the bus (a rebuild, or a leaf that
        lapsed while the host was off: no leaf means no bus identity from OpenBao). It exists exactly while the host
        holds no valid leaf; its content is a timestamp only."""
        needed = drop / f"{self.leaf_san}.needed"
        try:
            if valid and needed.exists():
                needed.unlink()
                self.log("leaf-needed-file-removed", san=self.leaf_san)
            elif (not valid and (self.bus is None or not self.cfg.openbao.leaf_authority) and not needed.exists()
                  and drop.is_dir()):
                # Only when it cannot (or, with no leaf_authority, does not) ask on the bus: one request per lapse,
                # so the token minter's hourly limit never sees the same need twice.
                needed.write_text(datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z") + "\n", encoding="ascii")
                self.log("leaf-needed-file", san=self.leaf_san)
        except OSError as e:
            self.log("leaf-needed-file-failed", error=type(e).__name__)

    def enrol_from_drop(self, token_file: Path) -> None:
        """A new key and CSR, the token from the drop (read, then deleted at once), /1.0/sign, then the new key and
        leaf replace the old ones together. On any failure the old key and leaf stay; the next ask is an hour on."""
        from . import leafkey

        arrived = datetime.fromtimestamp(token_file.stat().st_mtime).strftime("%Y-%m-%dT%H:%M:%S")
        self.log("leaf-token-arrived", san=self.leaf_san, at=arrived)
        try:
            token = token_file.read_text(encoding="ascii").strip().splitlines()[0].strip()
        except (OSError, UnicodeDecodeError, IndexError):
            token = ""
        finally:
            try:
                token_file.unlink()
                self.log("leaf-token-deleted", san=self.leaf_san)
            except OSError as e:
                self.log("leaf-token-delete-failed", error=type(e).__name__)
        if token.count(".") != 2:
            self.log("leaf-token-unusable", san=self.leaf_san)
            return
        leaf = self.cfg.leaf_dir
        leaf.mkdir(parents=True, exist_ok=True)
        new_key = leaf / (openbao_mod.LEAF_KEY + ".new")
        ob = self.cfg.openbao
        try:
            csr = leafkey.new_key_and_csr(self.leaf_san, new_key)
            chain = openbao_mod.sign_leaf(ob.ca_url, ob.ca or self.cfg.bus_ca, csr, token, f"{ob.leaf_hours}h")
        except OSError as e:
            new_key.unlink(missing_ok=True)
            self.log("leaf-enrol-failed", status=getattr(e, "status", 0), what=getattr(e, "what", type(e).__name__))
            return
        finally:
            del token
        os.replace(new_key, leaf / openbao_mod.LEAF_KEY)
        openbao_mod.write_leaf(leaf, chain)
        self.leaf_renew_failing = False
        self.next_leaf_renew = 0.0
        self.log("leaf-issued", san=self.leaf_san, hours_left=round(self.leaf_hours_left() or 0))
        self.sync_needed_file(token_file.parent, valid=True)
        if not self.post_leaf(f"leaf-issued san={self.leaf_san}"):
            self.leaf_issued_unposted = True  # no bus yet (a rebuild): posted once the host is connected

    def spn_rotate_tick(self, now: float) -> None:
        """Hourly; in the hour after [update] window (local), rotate the SPN when spn_rotate_days have passed. With
        no rotation on record the clock starts now (a first deployment never rotates at once)."""
        days = self.cfg.openbao.spn_rotate_days
        if self.openbao is None or not days or now < self.next_spn_check:
            return
        self.next_spn_check = now + 3600
        store = self.store
        last = store.spn_rotated_at()
        if last is None:
            store.save_spn(store.load_spn(), rotated_at=now)
            self.log("spn-rotation-clock-started", days=days)
            return
        local = datetime.now()
        start = datetime.strptime(self.cfg.update.window, "%H:%M").replace(year=local.year, month=local.month,
                                                                           day=local.day)
        if not (start <= local < start + timedelta(hours=1)) or now - last < days * 86400:
            return
        result = rotate_spn_now(self.cfg, store, self.log)
        if result == "lost":
            self.post("status", f"host={self.cfg.host_name} spn-rotation-failed: the successor could not be stored; "
                                f"the SPN must be rotated from the operator console")
        elif result == "rotated":
            self.post("status", f"host={self.cfg.host_name} spn-rotated")

    def next_windows_restart(self, local: datetime) -> datetime:
        """When Windows may next restart for updates: [update] windows_restart today, or tomorrow once today's restart
        window (it runs to 08:00 with 20-policy's active hours) is over. Inside the window: now."""
        at = datetime.strptime(self.cfg.update.windows_restart, "%H:%M").replace(
            year=local.year, month=local.month, day=local.day)
        if local < at:
            return at
        if local < at + timedelta(hours=5):
            return local
        return at + timedelta(days=1)

    def restart_blocks_claims(self, local: datetime | None = None) -> bool:
        """While a restart is expected, refuse a task that could still be running at it (now + max_runtime_hours).
        Unknown (None) does not block: a failed Windows Update query must not stop the host taking work."""
        if not self.restart_pending:
            return False
        local = local or datetime.now()
        return local + timedelta(hours=self.cfg.runtime.max_runtime_hours) > self.next_windows_restart(local)

    def restart_tick(self, force: bool = False) -> None:
        """Hourly: ask Windows whether it will restart for updates. A change is logged; the heartbeat carries it."""
        now = time.time()
        if not force and now < self.next_restart_check:
            return
        self.next_restart_check = now + 3600
        from . import winupdate
        expected = winupdate.restart_expected()
        if expected is None and self.restart_pending is not None:
            return  # one failed query: keep the last answer
        if expected != self.restart_pending:
            self.log("restart-pending" if expected else "restart-clear" if expected is False else "restart-unknown")
        self.restart_pending = expected

    def maintain(self) -> None:
        try:
            self.spn_rotate_tick(time.time())
        except Exception as e:  # noqa: BLE001 - a failed rotation check never stops the host
            self.log.error("spn-rotate-error", e)
        try:
            self.restart_tick()
        except Exception as e:  # noqa: BLE001 - a failed Windows Update query never stops the host
            self.log.error("restart-check-error", e)
        self.openbao_tick()
        self.refresh_fleet()
        self.offer_fleet_if_due()
        self.refresh_tools()
        try:
            self.signers_tick()
        except Exception as e:  # noqa: BLE001 - carrying the signers document never stops the host
            self.log.error("signers-error", e)
        try:
            self.update_tick()
        except Exception as e:  # noqa: BLE001 - a failed update step never stops the host
            self.log.error("update-error", e)
        now = time.time()
        self.ghcp_tick(now)
        try:
            self.identity_idle_tick(now)
        except Exception as e:  # noqa: BLE001 - a failed retire check never stops the host
            self.log.error("identity-idle-error", e)
        try:
            self.offboard_tick(now)
        except Exception as e:  # noqa: BLE001 - a failed step is retried on the next tick
            self.log.error("offboard-error", e)
        try:
            self.github_token_tick(now)
        except Exception as e:  # noqa: BLE001 - a failed token check never stops the host
            self.log.error("github-token-error", e)
        if now - self.st.data.get("last_cleanup", 0) >= 3600 * self.cfg.cleanup.sweep_hours:
            self.st.data["last_cleanup"] = now
            self.run_cleanup()

    # --- self-update (workerhost/update.py; design.md section 10a) -----------------------------------------
    HEALTHY_SECONDS = 180  # the new code has run this long with the bus reachable: the update is done

    def save_update_state(self) -> None:
        update_mod.save_state(self.update_file, self.ustate)

    def mentions(self) -> str:
        return " ".join(f"@{p.agent_name}" for p in self.coordinators())

    def announce(self, text: str) -> None:
        """On the announce channel, which every coordinator watches, and as status on the host channel."""
        channel = self.cfg.update.announce_channel
        if self.bus is not None:
            try:
                if not self.st.data.get("announce_subscribed"):
                    self.bus.call("PUT", "/api/subscriptions/" + channel)
                    self.st.data["announce_subscribed"] = True
                self.bus.post(channel, "announce", text)
            except (BusError, OSError, ValueError) as e:
                self.log("announce-failed", channel=channel, error=getattr(e, "status", type(e).__name__))
        self.post("status", f"host={self.cfg.host_name} {text}", queue=False)

    def fetch_release_source(self) -> bool:
        """Bring the release source up to date. The fleet mirror is fetched by the fleet refresh (and again in bus
        mode, where the fleet came from the bus). A release repository of its own is fetched here; if it cannot be
        reached the host stays on what it has and says so, never falling back to the old source (security review, rule d)."""
        self.refresh_fleet(force=True)
        w = self.release_where
        if w.origin == "fleet":
            if self.cfg.fleet_source == "bus":
                self.fleet_sync.fetch_mirror()
            self.release_unreachable = False
            return True
        ok = update_mod.fetch_release_mirror(self.cfg.git_exe, update_mod.mirror_for(self.cfg.release_mirrors_dir, w.url),
                                             w.url)
        if not ok and not self.release_unreachable:
            self.log("release-source-unreachable", source=w.label(), origin=w.origin)
        self.release_unreachable = not ok
        return ok

    def update_check(self, announce: bool = True):
        """Fetch, read and verify release.toml; when it is newer than what is installed (and not a release this host
        rolled back from), announce it and stop taking tasks (phase "announced")."""
        if self.st.data.get("offboarding"):
            return None                                   # being removed (B-30): no update is ever started
        if not self.fetch_release_source():
            return None
        rel, status = self.release_source.read()
        inst = update_mod.installed(self.app_dir)
        if rel is None:
            self.log("update-check", status=status, installed=inst["version"])
            return None
        if not update_mod.redirect_allowed(rel, self.cfg.remotes):
            # A signed redirect outside this host's [remotes] fence: not applied, so never recorded.
            self.log("update-check", status="release-redirect-refused", release=rel.version, serial=rel.serial,
                     to=rel.moved_to[0])
            return None
        newer = update_mod.is_newer(rel, inst)
        rejected = rel.serial in self.ustate.get("rejected", [])
        self.log("update-check", status=status, release=rel.version, serial=rel.serial, installed=inst["version"],
                 newer=newer, rejected=rejected)
        if not (newer and announce and self.cfg.update.enabled) or rejected:
            return rel
        if rel.needs_install:
            if self.ustate.get("manual_posted") != rel.serial:
                self.ustate["manual_posted"] = rel.serial
                self.save_update_state()
                self.announce(f"{self.mentions()} release {rel.version} needs install.ps1 run by hand on host "
                              f"{self.cfg.host_name}: it is not applied automatically.".strip())
            return rel
        self.ustate.update(phase="announced", serial=rel.serial, version=rel.version, commit=rel.commit,
                           from_version=inst["version"], announced_at=time.time())
        self.save_update_state()
        u = self.cfg.update
        if self.update_now:
            self.announce(f"{self.mentions()} host {self.cfg.host_name} updates from {inst['version']} to "
                          f"{rel.version} as soon as no worker is running (started by hand); no new tasks until "
                          f"then.".strip())
        else:
            self.announce(update_mod.announcement(self.cfg.host_name, rel, inst["version"], u.window, u.grace_minutes,
                                                  [p.agent_name for p in self.coordinators()]))
        return rel

    # How long a host that asked the machine's SYSTEM task waits for its outcome before the night's window rules again.
    SYSTEM_PATIENCE = 2 * 3600

    def update_tick(self) -> None:
        u = self.cfg.update
        phase = self.ustate.get("phase", "")
        # "system-applied" ends like a self-update ("applied"), but is a phase of its own: the supervisor's rollback keys on
        # "applied" and must never act on a release the SYSTEM task applied (the account can't touch app.prev).
        if (phase in ("applied", "system-applied") and time.time() - self.started_at >= self.HEALTHY_SECONDS
                and self.bus_state == "ok"):
            self.ustate.update(phase="done", done_at=time.time())
            self.save_update_state()
            self.log("update-done", version=self.ustate.get("version"))
            self.announce(f"{self.mentions()} host {self.cfg.host_name} updated from "
                          f"{self.ustate.get('from_version', '?')} to {self.ustate.get('version', '?')}; taking tasks "
                          f"again.".strip())
            return
        if phase == "rolled-back" and not self.ustate.get("reported"):
            self.ustate["reported"] = True
            self.save_update_state()
            self.announce(f"{self.mentions()} host {self.cfg.host_name}: the update to {self.ustate.get('version')} "
                          f"failed (the new code kept stopping) and was rolled back to "
                          f"{self.ustate.get('from_version', '?')}; that release is not retried here.".strip())
            return
        if (phase == "announced" and self.ustate.get("requested_serial") is not None
                and time.time() - float(self.ustate.get("requested_at") or 0) < self.SYSTEM_PATIENCE):
            # Asked the SYSTEM task (P3b): its outcome ends this update (apply_record_tick), not the window. Without
            # this, the new code started by SYSTEM outside the window gave up at once and posted a false "missed"
            # (the VM, 5 Dec, serial 33).
            return
        if phase == "announced" and not u.enabled:
            self.ustate["phase"] = "cancelled"
            self.save_update_state()
            return
        busy = bool(self.runs or self.pending)
        if self.update_now and phase == "announced":
            if not busy:
                self.apply_update()
            return
        if not u.enabled:
            return
        now = update_mod.now_local()
        action = update_mod.decide(now, u.check_at, u.window, u.grace_minutes, self.ustate, busy)
        if action == "check":
            self.ustate["checked_for"] = update_mod.window_key(now, u.check_at, u.window)
            self.save_update_state()
            self.update_check(announce=True)
        elif action == "apply":
            self.apply_update()
        elif action == "stop-and-apply":
            self.stop_for_update()
            self.apply_update()
        elif action == "give-up":
            self.ustate["phase"] = "missed"
            self.save_update_state()
            self.log("update-missed", version=self.ustate.get("version"))
            self.post("status", f"host={self.cfg.host_name} update to {self.ustate.get('version')} missed tonight's "
                                f"window; taking tasks again (the next check announces it again)", queue=False)

    def stop_for_update(self) -> None:
        """Workers still running at the end of the grace period: stop them, hold each folder as it is (save_wip, B-64:
        no git), and mark them to be resumed once after the restart (recover() sees update_stop)."""
        for task_id, run in list(self.runs.items()):
            run.kill()
            run.poll()
            wip = self.save_wip(task_id, run, "update") or {}
            self.st.set_task(task_id, update_stop=True)
            self.log("update-stopped-worker", task_id=task_id, worker=run.worker, clone=wip.get("clone", "-"))
            self.runs.pop(task_id, None)
            try:
                run.job.close()
            except Exception:  # noqa: BLE001
                pass
        self.st.save()

    def home_admin_owned(self) -> bool:
        """B-104 part 2, P3b: is this host's home admin-owned, so the machine's SYSTEM task applies its releases? A
        write probe at the home's root (never inside app\\, which the SYSTEM check reads) is refused."""
        probe = self.cfg.home / f".write-probe-{os.getpid()}"
        try:
            fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except PermissionError:
            return True
        except OSError:
            return False
        os.close(fd)
        probe.unlink(missing_ok=True)
        return False

    def request_system_apply(self, rel, inst: dict) -> None:
        """The host only ASKS (u64-security 34242): state\\requests\\update.json names the release; the machine's
        SYSTEM task verifies, stages, stops this host, swaps and starts it again. Asked once per release."""
        if self.ustate.get("requested_serial") == rel.serial:
            return
        for task_id, p in list(self.pending.items()):
            if p.session.claim_seq is not None:
                p.session.yield_("update")
            self.drop_pending(task_id, "yielded")
        atomic_write_json(self.cfg.state_dir / "requests" / "update.json", {"serial": rel.serial, "commit": rel.commit})
        self.ustate.update(requested_serial=rel.serial, requested_version=rel.version, from_version=inst["version"],
                           requested_at=time.time())
        self.save_update_state()
        self.log("update-requested", version=rel.version, serial=rel.serial)

    def apply_record_tick(self) -> None:
        """Report the SYSTEM task's outcome for this host once per change, as the host events the bus already takes:
        update-applied, update-rolled-back, or update-failed with the SYSTEM reason prefixed system-."""
        mine = ((engineupdate.read_apply_record() or {}).get("hosts") or {}).get(Path(self.cfg.home).name)
        if mine is None:
            return
        seen = [mine["serial"], mine["outcome"], mine["at"]]
        if self.st.data.get("apply_record_seen") == seen:
            return
        self.st.data["apply_record_seen"] = seen
        self.st.save()
        version = self.ustate.get("requested_version") or "?"
        if mine["outcome"] == "applied":
            inst = update_mod.installed(self.app_dir)
            if inst.get("serial") == mine["serial"]:
                self.log("update-applied", version=inst["version"], previous=self.ustate.get("from_version") or "?")
                (self.cfg.state_dir / "requests" / "update.json").unlink(missing_ok=True)
                self.ustate.pop("requested_serial", None)
                self.ustate.update(phase="system-applied", version=inst["version"], applied_at=time.time())
                self.save_update_state()
        elif mine["outcome"] == "update-rolled-back":
            # SYSTEM tries the same request once more (only a second failure holds it), so keep waiting
            self.log("supervisor-rollback", version=version, restored=True, failures=0, by="system",
                     reason=mine["reason"] or "-")
        else:
            reason = "held-by-self" if mine["outcome"] == "held-by-self" else f"system-{mine['reason'] or mine['outcome']}"
            self.log("update-failed", version=version, reason=reason[:64], detail=mine["outcome"])
            # final: stop waiting and take tasks again (the request stays for SYSTEM's own record; the next release asks anew)
            self.ustate.pop("requested_serial", None)
            if self.ustate.get("phase") == "announced":
                self.ustate["phase"] = "failed"
            self.save_update_state()

    def apply_update(self) -> None:
        rel, status = self.release_source.read()  # read and verified again, now
        inst = update_mod.installed(self.app_dir)
        if rel is None or not update_mod.is_newer(rel, inst) or rel.needs_install:
            self.update_failed(rel, status if rel is None else "not-newer")
            return
        if self.home_admin_owned():
            self.request_system_apply(rel, inst)
            return
        try:
            files = self.release_source.files(rel)
        except update_mod.ReleaseError as e:
            self.update_failed(rel, e.reason, e.detail)
            return
        staging = self.cfg.home / "app.new"
        if staging.exists():
            remove_tree(staging)
        update_mod.write_files(files, staging)
        python = self.cfg.python_exe or sys.executable
        ok, detail = update_mod.run_selftest(python, staging, self.cfg.home)
        if not ok:
            self.update_failed(rel, "selftest", detail)
            return
        for task_id, p in list(self.pending.items()):
            if p.session.claim_seq is not None:
                p.session.yield_("update")
            self.drop_pending(task_id, "yielded")
        update_mod.apply_files(files, self.app_dir, self.cfg.home / "app.prev", rel)
        remove_tree(staging)
        self.ustate.update(phase="applied", serial=rel.serial, version=rel.version, commit=rel.commit,
                           from_version=inst["version"], applied_at=time.time(), failures=0)
        self.save_update_state()
        self.log("update-applied", version=rel.version, previous=inst["version"])
        self.post("status", f"host={self.cfg.host_name} updating from {inst['version']} to {rel.version}; "
                            f"restarting now", queue=False)
        self.exit_code = update_mod.EXIT_UPDATE

    def update_failed(self, rel, reason: str, detail: str = "") -> None:
        version = rel.version if rel is not None else self.ustate.get("version", "?")
        self.log("update-failed", version=version, reason=reason, detail=detail[:200] or "-")
        if rel is not None and reason not in ("not-newer",):
            rejected = self.ustate.setdefault("rejected", [])
            if rel.serial not in rejected:
                rejected.append(rel.serial)
        self.ustate["phase"] = "failed"
        self.save_update_state()
        if reason != "not-newer":
            self.announce(f"{self.mentions()} host {self.cfg.host_name}: the update to {version} was not applied "
                          f"({reason}); still on {update_mod.installed(self.app_dir)['version']}, taking tasks "
                          f"again.".strip())
        if any(rec.get("update_stop") for rec in self.st.data["tasks"].values()
               if rec.get("status") == "started"):
            self.recover()  # workers stopped for this update: report them and resume them now

    def finished_workers(self) -> set[str]:
        """Workers whose most recent task finished with exit 0 and whose clone was cleaned after it."""
        latest: dict[str, dict] = {}
        for rec in self.st.data["tasks"].values():
            w = rec.get("worker")
            if isinstance(w, str) and rec.get("updated", 0) >= latest.get(w, {}).get("updated", 0):
                latest[w] = rec
        return {w for w, rec in latest.items() if rec.get("status") == "finished" and rec.get("cleaned") is True}

    def run_cleanup(self, dry_run: bool = False, disk_pressure: bool = False, budget: bool = True) -> dict:
        """budget=False only when no host loop is waiting on it (`wh cleanup` with the host not running)."""
        in_use = {r.worker for r in self.runs.values()} | {p.task["worker"] for p in self.pending.values()}
        retry = set(self.st.data.get("delete_failed", []))
        report = cleanup.daily(Path(self.cfg.workers_root), self.cfg.logs_dir, self.cfg.salvage_dir, self.cfg.cleanup,
                               in_use, self.cfg.git_exe, self.cfg.gh_exe, dry_run=dry_run, disk_pressure=disk_pressure,
                               finished=self.finished_workers(), retry=retry,
                               budget_seconds=60 * self.cfg.cleanup.sweep_budget_minutes if budget else None)
        legacy = Path(self.cfg.export_dir)
        if not dry_run and legacy.exists():
            # B-110: the old shared exports (<home>\vault-export), reused across tasks; each task has its own now.
            gone = remove_tree(legacy)
            self.log("cleanup", action="deleted" if gone else "delete-failed", item="vault-export")
        if report["deferred"] and not dry_run:
            # Out of time with candidates left (a backlog): the next sweep comes in 15 minutes, not sweep_hours.
            self.st.data["last_cleanup"] = time.time() - 3600 * self.cfg.cleanup.sweep_hours + 900
        if not dry_run:
            root = Path(self.cfg.workers_root)

            def names(key: str) -> set[str]:
                return {i.split(":", 1)[1] for i in report[key] if i.startswith("clone:")}
            swept = dict(h.split(":", 1) for h in report["held"])
            # Clones the sweep did not look at (not idle long enough) keep the reason end() gave them.
            held = {w: r for w, r in self.held_reasons().items()
                    if w not in swept and w not in names("deleted") and (root / w).exists()}
            held.update(swept)
            self.st.data["held_reasons"] = held
            self.st.data["held_clones"] = sorted(held)
            self.st.data["delete_failed"] = sorted(w for w in (retry - names("deleted")) | names("failed")
                                                   if (root / w).exists())
            self.st.data["strays"] = report["strays"]
            self.st.save()
        for key in ("deleted", "held", "would_delete", "failed"):
            for item in report[key]:
                self.log("cleanup", action=key, item=item)
        self.log("cleanup-done", clones=report["clones"], held=len(report["held"]), deleted=len(report["deleted"]),
                 failed=len(report["failed"]), strays=len(report["strays"]), deferred=report["deferred"],
                 dry_run=dry_run)
        return report

    def held_reasons(self) -> dict[str, str]:
        """{worker: why its clone is held}; state from before reasons were kept has only the names."""
        reasons = self.st.data.get("held_reasons")
        if isinstance(reasons, dict):
            return dict(reasons)
        return {w: "held" for w in self.st.data.get("held_clones", [])}

    def clones_on_disk(self) -> int:
        """Folders under the workers root with `.git`, counted fresh (the count is what is on disk,
        not what the ledger remembers)."""
        try:
            return len(cleanup.worker_dirs(Path(self.cfg.workers_root))[0])
        except OSError:
            return -1

    def handle_control(self, c: dict) -> None:
        cmd, args = c["cmd"], c.get("args", {})
        self.log("control", cmd=cmd)
        d = self.st.data
        if cmd == "stop":
            self.stop_now()
        elif cmd == "drain":
            d["draining"] = True
            for task_id, p in list(self.pending.items()):
                if p.session.claim_seq is not None:
                    p.session.yield_("draining")
                self.drop_pending(task_id, "yielded")
        elif cmd == "pause":
            d["paused"] = True
        elif cmd == "resume":
            if d.get("offboarding"):
                self.log("control-refused", cmd=cmd, reason="offboarding")   # being removed: never back to work
            else:
                d["paused"] = False
        elif cmd == "status":
            self.heartbeat()
        elif cmd == "set-model" and self.model_allowed(args.get("model")):
            d["default_model"] = args["model"]
        elif cmd == "cleanup":
            self.run_cleanup(dry_run=bool(args.get("dry_run")))
        elif cmd == "fleet-refresh":
            out = self.refresh_fleet(force=True)
            self.log("fleet-refresh", status=out.status if out else "-")
        elif cmd == "update-check":
            self.update_check(announce=False)
        elif cmd == "update-now":
            # "update now": a newer signed release is announced and applied as soon as no worker runs.
            self.update_now = True
            self.update_check(announce=True)
        elif cmd == "update-ghcp":
            if args.get("when_idle"):
                self.update_when_idle = True
            elif self.runs or self.pending:
                self.log("ghcp-refused", reason="workers-running")
            else:
                self.update_ghcp()
        self.st.save()

    def stop_now(self) -> None:
        for task_id, run in list(self.runs.items()):
            run.kill()
            run.poll()
            wip = self.save_wip(task_id, run, "kill") or {}
            self.st.mark_terminal(task_id, "interrupted", by_stop=True, cause="stop", exit_code=-1)
            run.session.post("interrupted", worker=run.worker, cause="stop", **wip)
            self.end(task_id, run, "interrupted", -1)
        for task_id, p in list(self.pending.items()):
            if p.session.claim_seq is not None:
                p.session.yield_("stopping")
            self.drop_pending(task_id, "yielded")
        self.stopped("stop")

    def stopped(self, why: str) -> None:
        self.st.data["enabled"] = False
        self.st.data["draining"] = False
        self.st.save()
        self.post("status", f"host={self.cfg.host_name} stopped ({why})", queue=False)
        self.log("stopped", why=why)
        self.exit_code = 0

    def _release_status(self) -> dict:
        """The installed release, and a newer one this host has announced (waiting for its window or for idle)."""
        inst = update_mod.installed(self.app_dir)
        out = {"release": {"version": inst["version"], "serial": inst["serial"]}}
        if self.ustate.get("phase") == "announced":
            out["update"] = {"version": self.ustate.get("version", "?"),
                             "when": "as soon as idle" if self.update_now else self.cfg.update.window}
        return out

    def write_status(self) -> None:
        now = time.time()
        workers = [{"worker": r.worker, "task_id": t, "model": getattr(r, "model", "?"),
                    "minutes": round((now - r.started) / 60), "log": str(r.log)} for t, r in self.runs.items()]
        s = self.sample
        status = {
            "pid": os.getpid(), "updated": now, "state": self.reported_state(), "workers": workers,
            "claims": [p.task["worker"] for p in self.pending.values()],
            "paused": bool(self.st.data["paused"]), "game_paused": self.game_paused,
            "draining": bool(self.st.data["draining"]), "channel": self.cfg.channel, "channel_state": self.channel_state,
            "bus_state": self.bus_state, "model": self.default_model(), "ghcp": self.ghcp_version,
            "models": {"default": self.cfg.default_model, "allowed": list(self.cfg.allowed_models),
                       "denied": list(self.cfg.denied_models)},
            "ghcp_ok": self.ghcp_ok,
            "held_clones": self.st.data.get("held_clones", []), "held_reasons": self.held_reasons(),
            "strays": self.st.data.get("strays", []), "outbox": len(self.st.data["outbox"]),
            "cpu_pct": None if self.cpu_now is None else round(self.cpu_now, 1),
            "resources": None if s is None else {"commit_pct": round(s.commit_pct, 1),
                                                 "ram_free_gb": round(s.free_phys / resources.GB, 1),
                                                 "disk_free_gb": round(s.free_disk / resources.GB, 1)},
            "heartbeat_line": self.heartbeat_line(),
            **self._release_status(),
            "fleet": {"state": self.fleet_status, "label": self.fleet.label if self.fleet else None,
                      "coordinators": [c.agent_name for c in self.fleet.coordinators] if self.fleet else
                      [p.agent_name for p in self.coordinators()],
                      "hosts": [h.agent_name for h in self.pinned_hosts()]},
        }
        atomic_write_json(self.cfg.state_dir / "status.json", status)

    # --- main loop ----------------------------------------------------------------------------
    def tick(self) -> None:
        for c in take_controls(self.cfg.control_dir):
            self.handle_control(c)
            if self.exit_code is not None:
                return
        self.reload_models()
        self.refresh_sample()
        self.poll()
        self.do_resumes()
        self.advance_claims()
        self.supervise()
        self.flush_outbox()
        self.heartbeat_if_due()
        self.signins.poll(time.time())
        self.copilot_signed_in_again()
        self.status_if_changed()
        self.push_status_if_due()
        self.track_problem()
        self.push_events_if_due()
        self.maintain()
        if self.st.data["draining"] and not self.runs and not self.pending:
            self.stopped("drain")
        if self.st.data.get("drain_to_pause") and not self.runs and not self.pending:
            self.st.data["drain_to_pause"] = False  # drained: stays running and paused (a remote drain)
            self.st.save()
            self.log("drained", left="paused")

    def run(self, max_seconds: float | None = None) -> int:
        """The main loop. A caught error is logged with its type, message and traceback (errors file);
        anything that escapes is logged the same way as `fatal` before the process exits non-zero,
        which is what makes `wh supervise` restart it."""
        try:
            return self._serve(max_seconds)
        except BaseException as e:  # noqa: BLE001 - logged, then re-raised: never a silent exit
            self.log.error("fatal", e)
            raise

    def _serve(self, max_seconds: float | None) -> int:
        name = "StrugglebusWorkerHost-" + hashlib.sha256(str(self.cfg.home).lower().encode()).hexdigest()[:12]
        mutex = None
        for prefix in ("Global\\", "Local\\"):
            try:
                mutex = winapi.single_instance(prefix + name)
                break
            except OSError:
                continue
        if mutex is None:
            self.log("already-running")
            return 3
        if not self.st.data.get("enabled", True):
            self.log("disabled", hint="wh start")
            return 0
        self.ghcp_version = ghcp.version(self.cfg.copilot_exe)
        self.ghcp_ok = None if self.ghcp_version else False
        self.log("host-start", host=self.cfg.host_name, channel=self.cfg.channel, ghcp=self.ghcp_version or "?")
        self.self_check_at_start()
        if self.release_where.refused:
            self.log("release-redirect-refused", to=self.release_where.refused, using="fleet",
                     reason="outside-remotes-allowed")
        self.connect()
        self.check_models_at_start()
        self.recover()
        deadline = time.time() + max_seconds if max_seconds else None
        while self.exit_code is None:
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001 - one bad loop must not kill supervision
                self.log.error("loop-error", e)
            self.write_status_safely()
            if deadline and time.time() >= deadline:
                self.log("host-exit", why="max-seconds")
                break
            time.sleep(1)
        self.write_status_safely()
        return self.exit_code or 0

    def self_check_at_start(self) -> None:
        """What wh.py's self-check found before the host was imported (selfcheck.py, B-104). A host installed by a
        release before the check existed has no kept signed release.toml: it is adopted from the mirror when the
        mirror's verified release is exactly the installed one, and the check is made again. Every failure is
        logged (the event self-check-failed) and is the problem of that name; only selfcheck.ENFORCE closes
        admission."""
        r = selfcheck.RESULT
        if r is None:  # not started through wh.py (tests, a library use): nothing was checked
            return
        if r.failed and r.reason == "release-missing" and self.adopt_kept_release():
            r = selfcheck.check(self.app_dir, self.signers, self.ssh_keygen, self.cfg.state_dir / "selfcheck-tmp",
                                bool(sys.flags.isolated))
        self.self_check = r
        # how this host is isolated: "task" (-I on its task line, the real fix), "reexec" (the STOPGAP) or "none"
        isolation = "reexec" if selfcheck.REEXECUTED else "task" if sys.flags.isolated else "none"
        if selfcheck.REEXEC_ERROR:  # the STOPGAP tried and couldn't: the host runs on, not isolated, and says why
            self.log("self-check-reexec-failed", error=selfcheck.REEXEC_ERROR)
        if r.failed:
            self.log("self-check-failed", reason=r.reason, detail=r.detail, enforced=selfcheck.ENFORCE,
                     isolation=isolation)
        else:
            self.log("self-check", state=r.state, isolation=isolation)

    def adopt_kept_release(self) -> bool:
        """Keep the mirror's signed release.toml in app when it is exactly what is installed (same serial and
        commit). The tree is then checked against it like any other kept release."""
        try:
            rel, _ = self.release_source.read()
        except Exception:  # noqa: BLE001 - a broken mirror leaves the check failed, as it was
            return False
        inst = update_mod.installed(self.app_dir)
        if rel is None or rel.serial != inst["serial"] or rel.commit != inst["commit"] or not rel.signed:
            return False
        update_mod.keep_release(self.app_dir, rel)
        self.log("self-check-adopted", serial=rel.serial)
        return True

    def write_status_safely(self) -> None:
        """status.json is a convenience for `wh status`; failing to write it (the file held open by a
        reader past the retries) is logged and the loop goes on."""
        try:
            self.write_status()
        except Exception as e:  # noqa: BLE001
            self.log.error("status-error", e)


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0
