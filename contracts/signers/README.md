# Signers documents (B-121 phase 3)

The shared vectors for a site's signers documents: the documents, their signatures, the PC's state before each one,
and what the PC does with it. The rules are `design/B-121-phase3-keys-per-human.md` section 4 in the notes repo
(u64-security, strugglebus-work 36972; sbworkerhost-project's corrections, 36969). The reference verifier is
`worker-host/tests/signers_reference.py`; `worker-host/tests/test_signers_vectors.py` checks it gives every outcome
here. `worker-host/tests/make_signers_vectors.py` wrote these bytes, with keys that existed only in memory: a new run
makes new keys, so every byte and pin changes.

## The files

Each case is three files: `<case>.toml` (the document), `<case>.toml.sig` (its signatures) and `<case>.state.json`
(the PC before it). `expected.json` maps each case to its `rule` and its `outcome`, with `reason` for a refusal (the
host's `signers-refused` code, from sbworkerhost-project's fixed list in strugglebus-work 37920), `apply_at` for
`pending`, `namespace` for `below-floor`, and for `apply` the `valid_after` of each key the document adds (its
fingerprint, and the applied time + 24 hours). `rule` is the design's section 4 item (`4.1` to `4.5`), `format` for
the formats fixed in the brief and in bus-dev's 37924, or `hardware-key` for the rule in `contracts/README.md`.

**A signers document:**

```toml
kind = "signers"
serial = 7
[[signer]]
human = "alice"
key = "sk-ssh-ed25519@openssh.com AAAA..."
namespaces = ["strugglebus-fleet", "strugglebus-host-command", "strugglebus-tools", "strugglebus-signers"]
```

**A cancellation:** `kind = "cancel"`, `serial` (its own, above the pending document's), `cancels_serial` and
`cancels_sha256` (the cancelled document's bytes' sha256, lower-case hex).

**`kind` is required** in both, so a cancel is never read as a signers document, nor the reverse.

**Signatures:** one to four armoured SSHSIG blocks, back to back, with nothing but whitespace between or around them,
each in `strugglebus-signers` over the same bytes, each verified on its own. At most 4,096 bytes (the bus's one
signature field).

**The state:** `allowed_signers` (the applied site lines; a key still cooling carries
`valid-after="YYYYMMDDHHMMSSZ"` after its `namespaces=`), `serial` (applied), `humans` (each applied key's
fingerprint to its human), `pending` (null, or the waiting change's `serial`, `sha256`, `first_seen` and its
`signers` list), `contested` and `now`. Times are UTC, `YYYY-MM-DDTHH:MM:SSZ`.

The keys: alice has two, bob one, carol one still cooling until 2026-12-11 00:00 (applied serial 6, `now`
2026-12-10 12:00); dave's is the key most documents add; mallory's is a thief's; plus a `release` key, a plain
`ssh-ed25519` one and 29 fillers. Their fingerprints are in `contracts/README.md`.

## The order of the checks

1. **Size, then count, before parsing:** over 65,536 bytes is `too-large`; over 32 `[[signer]]` tables is
   `too-many-signers`.
2. **Signatures:** more than four blocks, or anything but whitespace outside them, is `bad-signature`. Then
   `ssh-keygen -Y verify` of each block in `strugglebus-signers`, against the state's
   `allowed_signers`, at the state's `now` (`-Overify-time`; the PC uses its own clock), so a cooling key's block
   doesn't verify. A block that doesn't verify counts for nothing; if no block verifies, `bad-signature`. A block that
   verifies without both touch and PIN refuses the whole document, `sk-no-pin`.
3. **Strict TOML:** a key given twice anywhere is `duplicate-key`; anything else that isn't TOML, or a document with
   no `kind` (or another), is `toml-invalid`.
4. **A cancellation** must name the pending change by serial and sha256, with its own serial above it, else
   `bad-cancel`. If any key that signed it is absent from the pending change's list, `contested` (the pending change
   is dropped and the flag set); else `cancelled`.
5. **A signers document**, in order: `toml-invalid` (a missing, unknown or wrongly typed field),
   `release-forbidden` (a `release` human or a `strugglebus-release` namespace),
   `bad-human-name` (the bus's rule: 1 to 64 of `a-z0-9` in words joined by single hyphens), `bad-namespace` (none,
   one repeated, or one outside fleet, host-command, tools and signers), `not-sk-ed25519` (the type text, or the
   blob inside it), `key-listed-twice` (the same key twice under one human) or `key-two-humans`; then
   `serial-not-rising` (not above the applied serial and any pending one, unless it is the pending document itself);
   then `below-floor` if fleet, host-command or signers would have no key that is applied and not cooling.
6. **Who signed:** two or more humans, from the state's `humans` map and never the document's labels, `apply` now.
   Otherwise, if contested, `contested` with reason `contested`: the document is refused, not held, since only two
   applied humans (or an admin re-pin) clear it and a held document could never apply. Otherwise `pending` until
   first seen + 24 hours (the pending document's `first_seen` if this is it, else `now`), and `apply` once that has
   passed.

**The reasons** (37920) for each refusal: `bad-signature` and `sk-no-pin` are `signature-invalid`; `not-sk-ed25519`
is `key-type`; `bad-namespace` is `namespace`; `release-forbidden` is `release-key`; `key-listed-twice` and
`key-two-humans` are `key-twice`; `bad-human-name` is `human-name`; `below-floor` is `floor`; `bad-cancel` is
`cancel-mismatch`; the rest are their own names. A `contested` from a cancel isn't a refusal (the host's
`signers-contested` event), so it has no reason.

## The cases

| Case | Rule | Outcome |
|---|---|---|
| `one-human` | 4.1 | `pending`, 24 hours from now |
| `two-humans` | 4.1 | `apply` |
| `one-human-two-keys` | 4.2 | `pending`: alice's two keys are one human |
| `relabelled-key` | 4.2 | `pending`: the document calls alice's second key `erin`, the applied list says alice |
| `cooling-key-signs` | 4.5 | `pending`: carol's block doesn't verify yet, so alice alone |
| `cooling-key-alone` | 4.5 | `bad-signature` |
| `cooled-key-signs` | 4.5 | `apply`: the same bytes after carol's `valid-after` |
| `pending-not-due` | 4.1 | `pending`, 24 hours from first seen, not from now |
| `pending-due` | 4.1 | `apply`: first seen 25 hours ago |
| `pending-second-human` | 4.1 | `apply`: bob signs the waiting document too |
| `cancel-by-surviving-key` | 4.3 | `cancelled` |
| `cancel-by-removed-key` | 4.3 | `contested`: the change would remove bob's key, and bob cancels |
| `cancel-nothing-pending` | 4.3 | `bad-cancel` |
| `cancel-wrong-sha256` | 4.3 | `bad-cancel` |
| `contested-one-human` | 4.3 | `contested` (refused) |
| `contested-two-humans` | 4.3 | `apply`, which clears it |
| `below-floor-fleet` | 4.4 | `below-floor`, `strugglebus-fleet` (only cooling and new keys keep it) |
| `below-floor-host-command` | 4.4 | `below-floor`, `strugglebus-host-command` |
| `below-floor-signers` | 4.4 | `below-floor`, `strugglebus-signers` |
| `release-principal` | 4.4 | `release-forbidden` |
| `release-namespace` | 4.4 | `release-forbidden` |
| `key-listed-twice` | 4.4 | `key-listed-twice` |
| `key-two-humans` | 4.4 | `key-two-humans` |
| `bad-human-name` | 4.4 | `bad-human-name` (`Dave`) |
| `bad-namespace` | 4.4 | `bad-namespace` (`strugglebus-baseline`) |
| `not-sk-ed25519` | 4.4 | `not-sk-ed25519` (a plain `ssh-ed25519` key) |
| `not-sk-ed25519-mislabelled` | 4.4 | `not-sk-ed25519` (sk text, plain blob) |
| `at-64kb` | 4.4 | `pending`: exactly 65,536 bytes |
| `too-large` | 4.4 | `too-large`: 65,537 bytes |
| `32-signers` | 4.4 | `pending` |
| `too-many-signers` | 4.4 | `too-many-signers`: 33 |
| `duplicate-serial` | 4.4 | `duplicate-key` |
| `duplicate-human` | 4.4 | `duplicate-key` |
| `serial-not-rising` | 4.4 | `serial-not-rising` |
| `touch-only` | hardware-key | `sk-no-pin` (flags 0x01) |
| `changed-byte` | format | `bad-signature` |
| `wrong-namespace` | format | `bad-signature` (signed in `strugglebus-fleet`) |
| `unknown-signer` | 4.2 | `bad-signature` (dave's key isn't applied) |
| `relabel-key-twice` | 4.2 | `key-two-humans`: alice's key signs a document listing it as alice and as erin (refused by 4.4, so never immediate) |
| `relabel-added-key` | 4.2 | `pending`: alice's key adds mallory's and both sign; mallory's isn't applied, so it doesn't count |
| `only-cooling-keys` | 4.4 | `below-floor`, `strugglebus-fleet`: only carol's cooling key and dave's new one left |
| `cancel-replayed-as-signers` | 4.3 | `bad-cancel`: a used cancel dropped again where a signers document goes; its `kind` decides, and nothing is pending |
| `cancel-without-kind` | format | `toml-invalid` |
| `no-kind` | format | `toml-invalid` |
| `four-blocks` | format | `apply`: alice twice, bob, and carol's cooling block, which doesn't count |
| `five-blocks` | format | `bad-signature` |
| `whitespace-between-blocks` | format | `apply` |
| `garbage-between-blocks` | format | `bad-signature` |

Every refusal from item 4.4 is signed by two applied humans, so only its fault decides it.
