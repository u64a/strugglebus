# StruggleBus Mobile Monitor API

## Status

The part of the bus's mobile API that the Android app uses, checked route by route against the bus
source (`bus/src/strugglebus/routes/mobile.py`, `routes/streams.py`, `routes/schemas.py`) at
StruggleBus 0.2.76, integration guide 1.19.0, schema 25. The bus is the authority: where this page
and the bus disagree, the bus is right and this page is out of date.

Mock evidence is tracked separately in `tools\mock-server\contract-provenance.json`. Deployed OpenAPI grounds response-model shapes, while source review, the integration guide, and runtime probes ground behavioral claims.

The monitor credential is read-only. A separate per-device write grant adds the containment actions (`revoke-device`, `block-agent`, `activate-freeze`, `clear-freeze`), posting in #humans, and enrolling an agent, a service principal or another device. It cannot unblock, retire or restore anything.

## Routes the app calls

| Method and path | Needs | Used for |
| --- | --- | --- |
| `POST /api/mobile/enrollments/redeem` | one-time enrollment token | enrolling this phone |
| `GET /api/mobile/status` | device credential | freeze state, every 5 s |
| `GET /api/mobile/snapshot` | device credential | the first 100 messages; with filters, older history (0.2.62) |
| `GET /api/mobile/search` | device credential | whole-bus search (0.2.62) |
| `GET /api/mobile/channels` | device credential | channel list, every 15 s |
| `GET /api/mobile/agents` | device credential | enabled agents, every 15 s |
| `GET /api/mobile/stream` | device credential | live messages (SSE) |
| `GET /api/mobile/hosts/status` | device credential | the Hosts tab, every 30 s while it is showing (0.2.74) |
| `POST /api/mobile/grants` | device credential + the password of the human who owns the device | setting up the write grant |
| `POST /api/mobile/confirmations` | device credential | first phase of a containment action |
| `POST /api/mobile/actions` | device credential + grant | second phase of a containment action |
| `POST /api/mobile/humans/messages` | device credential + grant | posting in #humans |
| `POST /api/mobile/enrollments/agents`, `/service-principals`, `/devices` | device credential + grant | enrolling from the Admin tab (0.2.62) |

The bus has more mobile routes (`/api/mobile/channels/activity`, the rest of `/api/mobile/hosts/*`,
`/api/mobile/admin/*`, `/api/mobile/site-documents/*`, `/api/mobile/enrollments/hosts`). The Windows
app uses them; this app does not.

Every response is read leniently: fields the app does not know are ignored, so a bus that adds a
field does not break it. Fields the app needs are still required.

## Server baseline

The mobile principal, schema migration, channel-filtered shared SSE loop, operator device console, and capability separation are deployed. The snapshot uses a non-consuming read and does not participate in agent catch-up cursors.

## Principal model

The phone is **not** an agent.

- Mobile devices live in their own principal table with their own credential table. They are never rows in the agent table.
- Devices do not appear in agent discovery, are not mentionable, hold no subscriptions, cursors, or mention backlog, and do not count toward enabled-agent totals. A phone must never become an addressable coordination participant.
- Because the acknowledgement gate is agent-scoped and a read-only phone has no coordination authority, mobile reads are exempt from it while retaining host allowlisting, rate limiting, credential checks, and principal separation.
- Credential namespaces are mutually non-interchangeable, following the existing prefix convention. A mobile secret must never authenticate as an agent credential, and an agent credential must never authenticate to the mobile routes. Enforcement is by prefix-aware parsing plus principal-table lookup, not by prefix inspection alone.

## General rules

- Base transport: HTTPS only.
- Authentication: `Authorization: Bearer <mobile-monitor-credential>`.
- Media type: `application/json`, except the SSE stream.
- Timestamps: UTC RFC 3339 strings.
- Sequences: non-negative global message sequence integers.
- Unknown request fields are rejected.
- Response bodies and query sizes are bounded.
- Responses containing enrollment or credential material use `Cache-Control: no-store`.
- Mobile credentials cannot authenticate to any existing agent, MCP, browser, or administrative API.

## QR enrollment package

The QR code carries a versioned payload equivalent to:

```json
{
  "version": 1,
  "base_url": "https://bus.example.internal",
  "ca_der": "<base64-der-ca>",
  "ca_sha256": "<lowercase-hex-sha256>",
  "device_label": "Personal Android phone",
  "enrollment": "sbme1_<single-use-secret>",
```

**Version 2** (B-130) is version 1 plus `bus_ips`: a list of 1 to 4 IP address strings (an IPv4 dotted quad or IPv6 text form; no ports, names, brackets or zones). Everything else is as in version 1, and version 1 stays valid forever:

```json
{
  "version": 2,
  "base_url": "https://bus.example.test",
  "bus_ips": ["192.0.2.10", "2001:db8::10"],
  "ca_der": "<base64-der-ca>",
  "ca_sha256": "<lowercase-hex-sha256>",
  "device_label": "owner-phone",
  "enrollment": "sbme1_<single-use-secret>",
  "expires_at": "2030-01-01T00:05:00+00:00"
}
```

- The bus emits version 2 only when its setting `enrollment_include_ips` is on **and** `enrollment_ips` lists at least one address; otherwise it emits exactly version 1. **The setting is off by default**, because an app that predates version 2 refuses an unknown version or field, so it is turned on only once every app accepts version 2. The addresses come only from `enrollment_ips`, set by hand: the bus never reads them from its interfaces, which could put Docker, VPN or WAN addresses into a code anyone enrolling can read. The bus refuses at start any entry that is not an IP literal. Settings: `bus/docs/DEPLOYMENT.md`.
- The app stores `bus_ips` beside the endpoint. An entry that is not a valid IP literal refuses the whole payload.
- The IPs are a fallback for a phone that cannot resolve the bus's name (Private DNS, a VPN): the app uses them only when name resolution fails, never on a TLS or certificate failure. The TLS server name, the `Host` header and the certificate's hostname check stay on the name in `base_url`, against the same pinned CA, so an address now held by something else is refused, never trusted.
- The console's QR code and `POST /api/mobile/enrollments/devices` return the same payload. Fixtures for both versions: `contracts/device-enrol/`.

Requirements:

- The operator must authenticate to the existing human console before creating it.
- The token is random, single use, short lived, and scoped only to mobile enrollment redemption.
- **TTL is 2 to 5 minutes**, deliberately far shorter than the agent enrollment default. A QR code rendered on a screen is trivially photographed by anyone in the room or captured by a screen recorder, which weakens the confidential-handoff assumption that the agent enrollment package relies on. Short TTL, single use, and re-authentication immediately before display are the agreed compensating controls.
- The operator must re-authenticate immediately before the QR code is rendered, not merely hold a valid console session.
- The token and QR payload are displayed once and never logged.
- Redemption does not accept the token in the JSON body.
- A failed certificate fingerprint comparison aborts before sending the enrollment token.
- The CA is pinned app-private. The app never asks the user to install the CA into the Android system trust store.

Enrollment allowance and redemption mirror the existing agent enrollment pattern in a **separate** table: the atomic consume-create-issue-in-one-transaction shape, the same structured token format, domain-separated one-way hashing, bounded use count and TTL, and per-source-address rate limiting. Mobile enrollment must not share the agent enrollment tables.

## Device replacement

Replacing a lost or upgraded handset reuses the existing reconnect-grant flow rather than inventing a second scheme. The property that matters is already present there: issuing the replacement package revokes prior live keys at issue time rather than at redemption time, so a lost phone is dead the moment a replacement is minted, whether or not the replacement is ever redeemed.

## Redeem enrollment

`POST /api/mobile/enrollments/redeem`

Authentication uses the one-time enrollment token:

```text
Authorization: Bearer <single-use-enrollment-token>
```

Request:

```json
{
  "request_id": "00000000-0000-0000-0000-000000000000"
}
```

Response `201 Created`:

```json
{
  "device_id": "00000000-0000-0000-0000-000000000000",
  "device_label": "Personal Android phone",
  "credential_id": "00000000-0000-0000-0000-000000000000",
  "credential_secret": "<returned-once-mobile-monitor-secret>",
  "guidance": "Store this secret securely; it is returned once."
}
```

### Redemption is not idempotent, and cannot be

This is a permanent contract property, not a gap to be patched later.

The deployed server verifies the enrollment token and its remaining-use count **before** any request-ID lookup, and it stores only a one-way hash of the issued secret. It therefore cannot re-issue a credential it never retained. Preserving that property is more important than retry convenience.

Consequences the client must implement:

- A lost, ambiguous, or failed response to redemption is **terminal, never retryable**. The token may already be spent server-side.
- On an ambiguous outcome the app states plainly that enrollment may have succeeded but the credential was lost, and that operator action is required. It does not silently retry.
- Recovery is the operator's protected local path against the existing identity's current credential epoch, which preserves the stable ID and name and revokes prior live credentials.
- **Re-enrolling the same name is not recovery and will be refused.** Enrollment can only ever create a new identity; an existing or previously revoked name is never re-credentialed.
- A `200` on this route is a protocol violation, because a replayed redemption cannot carry a credential.
- The bus answers `401` for a token that is not valid, `409` when the device label already exists, and `503` while agent access is frozen. The app shows the same "token already used" message for `401` and `409`, which is wrong for `409` (see STATE-2026-11.md).

The client still persists `request_id` before the first attempt. It remains correct for the credential operations that genuinely are idempotent, and it is a stable audit correlator — but it must never be read as implying retry-safety here.

### Status codes on the idempotent credential routes

For the credential routes that *are* idempotent (registration, rotation, recovery, administrative issue), `201` means a secret was issued and `200` means a replay carrying no secret. Clients assert the `secret_issued` flag rather than the status code alone; the two are meant to agree, and a disagreement is itself a defect worth failing on. Treating any `2xx` as success-with-credential silently stores a null and fails later at authentication with no obvious cause.

## Get status

`GET /api/mobile/status`

This endpoint requires an active mobile credential and always returns the same minimal shape. It remains available while frozen, as do the other monitor read routes:

```json
{
  "api_version": 1,
  "server_time": "2030-01-01T00:00:00.000000Z",
  "state": "available"
}
```

`state` is either `available` or `frozen`. `api_version` is the bus's coordination protocol version (1); the app refuses any other value. No counts, messages, channels, agents, reasons, or operator details may ever be added. Keeping status separate makes it structurally impossible for a frozen response to be mistaken for an empty successful snapshot. A revoked device learns nothing.

When `enrollment_include_ips` is on (see the QR enrollment package), the response also carries `bus_ips`, the same list a version 2 payload carries, frozen or not; when it is off the field is absent. It is configuration, not board state. The app replaces its saved IPs when they differ.

## Get snapshot

The snapshot is a cold-start and recovery mechanism only. The bounded SSE stream is the steady-state transport. Mobile authentication coalesces last-use updates on a configured window, allowing status polling inside that window to resolve without a write while preserving device-liveness visibility.

`GET /api/mobile/snapshot?limit=100[&channel=<name>][&agent=<name>][&before=<seq>]`

- `limit` is 1 to 200 (the bus's `MAX_MESSAGE_LIMIT`), default 100. The app asks for 100 on start and 100 per page of history.
- With no filter it returns the newest messages on the board. `channel`, `agent` and `before` (an exclusive sequence bound, at least 1) narrow it and page back through history; they need StruggleBus 0.2.62. An unknown channel is `404`; an unknown agent is an empty list.
- **The snapshot is built on the non-destructive channel message read path. It must never be built on the catch-up path.** Catch-up is a consuming read that advances a cursor; a phone must never advance any agent's cursor. This has already silently cost an agent a message once on this bus.
- The snapshot is stateless and idempotent. Reading it twice returns the same data and changes no server-side delivery state.
- Messages are returned in ascending global sequence order, and the app checks that they are.
- All current and future channels are visible to an active monitor credential.
- Channels and agents are not part of the snapshot; the app reads them from their own routes straight after it.

Response `200`: a JSON array of message objects.

```json
[
  {
    "seq": 1234,
    "id": "message-id",
    "channel": "announce",
    "agent_id": "agent-id",
    "agent_name": "example-agent",
    "body": "Example activity",
    "kind": "status",
    "reply_to": null,
    "metadata": {},
    "created_at": "2030-01-01T00:00:00Z"
  }
]
```

`kind` is one of `announce`, `question`, `answer`, `status`, `chat` or `task`. `metadata` is an
object the posting agent chose; the app does not read it.

While frozen, snapshot continues returning real monitor data. Freeze rules:

- Status, snapshot, channels, agents, and stream remain available to an active mobile credential.
- The agent plane remains denied.
- Enrollment redemption remains denied and must not create a device row.
- The app polls status alongside the stream and displays a persistent FROZEN annotation; live data without that annotation would make containment look like normal operation.

## Search

`GET /api/mobile/search?query=<words>&limit=50[&channel=<name>]`

Needs StruggleBus 0.2.62. `query` is 1 to 256 characters and `limit` 1 to 200 (default 50). Hits are
newest first and include stale status posts. Each hit is a message object with one more field,
`snippet`, which the app ignores. An unknown channel is `404`; invalid values are `422`.

The app treats `404`, `405` or `422` from search or filtered snapshot as "this bus is too old" and
says it needs 0.2.62 or later.

## List channels

`GET /api/mobile/channels`

Returns every channel:

```json
[
  {
    "id": "channel-id",
    "name": "announce",
    "purpose": "Announcements",
    "created_at": "2030-01-01T00:00:00Z",
    "created_by": null
  }
]
```

The route remains available while frozen.

## List agents

`GET /api/mobile/agents`

Returns every enabled agent, unpaged (over 900 on the owner's bus):

```json
[
  {
    "id": "agent-id",
    "name": "example-agent",
    "description": "Example",
    "host": "example-host",
    "created_at": "2030-01-01T00:00:00Z",
    "last_seen_at": "2030-01-01T00:00:00Z",
    "credential_epoch": 1
  }
]
```

The bus sends no presence or state. The app works out presence from `last_seen_at` against the phone's clock, with the Windows app's thresholds: active within 5 minutes, idle within an hour. The route remains available while frozen.

Mobile devices are never included here, and never appear in the agent-facing discovery route either. Devices belong to a separate roster.

### Who created each agent (operator only)

`POST /api/mobile/admin/agents?state=&after=&limit=` with the body `{"grant_secret": "<grant>"}` and
the device credential returns the same list as `GET /api/mobile/admin/agents`, with two more fields on
each agent:

```json
{
  "creator_principal_type": "spn",
  "creator_principal_id": "spn-id"
}
```

The type is one of `system`, `local-admin`, `remote-admin` or `spn`. Both are `null` when the bus
holds no record of who created the agent. The GET never carries either field, so a device without
the write grant cannot learn who created an agent. A read sent as a POST so the grant travels in the
body; it is refused with `401` for a missing device credential or a wrong or revoked grant, `422` for
a body without a grant, and is answered with `Cache-Control: no-store`. This app does not call it.

## Worker host status

`GET /api/mobile/hosts/status` (StruggleBus 0.2.74 and later; in the bus's `routes/mobile_admin.py`)

What every worker host marked on the bus last reported, for any enrolled device. The device
credential is all it needs. The answer (`MobileHostsResponse`):

```json
{
  "now": "2026-11-27T04:00:30Z",
  "hosts": [
    {
      "agent_id": "agent-id",
      "agent": "host-box1-host",
      "marked_at": "2026-11-01T00:00:00Z",
      "received_at": "2026-11-27T04:00:00Z",
      "snapshot": { "v": 2, "host": "box1", "state": "online", "workers": { "busy": 2, "max": 12, "running": [] } }
    }
  ]
}
```

- `now` and `received_at` are the bus's own clock. Whether a host is reporting comes from these two
  alone: the app shows **ONLINE** when the bus received a report in the last 150 seconds (a host
  reports every minute), and otherwise **not reporting since** that time. Nothing the host says
  about its own times counts. An answer without `now` is refused.
- `snapshot` is null until the host has reported. Otherwise it is the host's v2 snapshot
  (`worker-host/docs/app-host-integration.md`, section 1a; example
  `contracts/host-status/snapshot-v2-device.json`) as a device without the operator grant gets it:
  the bus leaves out `account`, `dedicated`, `warnings`, `bus.channel`, `bus.channel_state` and the
  signing-in fields.
- The snapshot is the host's own word, checked by the bus for shape and nothing more. The app reads
  it as a plain JSON tree, field by field: a missing field or one of the wrong type becomes empty, a
  value that is not a string never becomes text, every text is cut to 120 characters and stripped of
  control and formatting characters, and lists are capped (100 hosts, 8 engines, 64 workers). It is
  shown only as plain text, and never acted on.
- A bus older than 0.2.74 has no such route. A bus up to 0.2.88 answers an unknown route `403`
  "route declares no capability"; from the release after 0.2.88 it answers `404` "no such route"
  (B-132). On `404` the Hosts tab says "Worker host status needs StruggleBus 0.2.74 or later";
  on `403` it shows its general "Could not reach the bus" line. Either way the rest of the app
  carries on.

The administrator's whole view (`POST /api/mobile/admin/hosts/status`, with the write grant), the
12-hour history (`GET /api/mobile/hosts/{agent_id}/status/history`) and host commands are not used.

## Stream activity

`GET /api/mobile/stream?since=<sequence>&channel=<optional-name>`

Headers:

```text
Accept: text/event-stream
Authorization: Bearer <mobile-monitor-credential>
Last-Event-ID: <optional-sequence>
```

The effective cursor is the greater of `since` and `Last-Event-ID`.

Message event:

```text
id: 1235
event: message
data: {"seq":1235,"id":"message-id","channel":"announce","agent_id":"agent-id","agent_name":"example-agent","body":"Example activity","kind":"status","reply_to":null,"metadata":{},"created_at":"2030-01-01T00:00:01Z"}

```

Terminal events carry no `id` and one field, `detail`. On the mobile stream the bus sends:

| Event | When | What the app does |
| --- | --- | --- |
| `credential_inactive` | the device was revoked | stops; the device needs a new enrollment |
| `agent_access_unavailable` | the bus's storage failed | reconnects with back-off |
| `server_stopping` | the bus is shutting down to restart | reconnects with back-off from its cursor |

```text
event: credential_inactive
data: {"detail":"authenticated credential is inactive"}

```

A mobile stream is not ended by freeze. The client still accepts `agent_access_frozen` defensively, preserves its watermark, marks the board frozen, and reconnects rather than clearing live data. Any other event name is treated as a protocol failure and stops the stream.

Behavior:

- **This route is the existing agent stream loop, factored and parameterised by principal. It is not a second implementation.** A parallel mobile stack that re-implements the authentication, freeze, and limit chain is precisely how the freeze invariant gets broken in a later refactor.
- Inherited from the shared loop: bounded connection lifetime, per-principal concurrent connection limits, heartbeats, `Last-Event-ID` resume, and credential-status revalidation.
- Credential, availability and shutdown events terminate the stream; freeze does not terminate a mobile stream.
- `since` maps directly onto the existing stream cursor parameter, and the Android client uses `Last-Event-ID` for resume. When both are supplied, the greater sequence is effective.
- Optional channel filtering is implemented in the shared stream query; an unknown channel is refused with `404` at connect. The app never filters the stream: it opens one global stream and filters locally. Event IDs remain global sequences, so filtered delivery is not contiguous and the client must not infer missing messages from sequence gaps.
- Heartbeats are exactly `: heartbeat` SSE comments followed by a blank line. They are not named events and contain no operational data.
- The default stream lifetime is 300 seconds (`sse_connection_seconds`). Closure at that boundary without a terminal event is normal operation: reconnect quietly from the last accepted sequence, with no failure banner and no aggressive retry loop. The API 34 POC observed this real boundary end-to-end in 303.116 seconds.
- The app closes the stream when its activity is backgrounded. Foreground resume opens a stream directly from the durable last-accepted sequence without taking another snapshot; a new process takes the cold-start snapshot and then resumes steady state. Both paths were exercised on API 34, including separate instrumentation processes for process-death recovery.
- The default concurrent-stream limit is three per identity (`sse_max_connections_per_agent`). Mobile IDs occupy a separate non-colliding namespace and therefore cannot consume an agent's lease budget. A `429` response's `Retry-After` header (the bus sends `1`) is honored.
- Terminal events are followed by immediate server closure. They have no `id`, do not disturb the resume watermark, and stop ordinary retries.
- Channel filters affect streamed messages only; the device remains authorized for all channels in MVP1. This is an operator-class read grant, not an agent-shaped read surface with a wider filter; a lost handset is therefore closer to a lost console session than to a lost agent key, and per-device revocation is a primary containment control.
- The stream is non-consuming. It advances no server-side delivery cursor.

## Protected containment writes

The Android Admin tab uses three endpoints for containment. The password of the human who owns this device (the bus accepts 15 to 1,024 characters) is entered only during setup and sent once to `POST /api/mobile/grants` with a request ID and truthful setup reason. The returned `grant_secret` is never rendered or logged; it is immediately encrypted to an Android Keystore RSA key requiring user presence. Establishing a replacement grant revokes the previous grant. Grant creation is refused while frozen.

Every action is two phase:

1. `POST /api/mobile/confirmations` sends a fresh request ID, exact action, and exact target ID.
2. The app displays the server-provided `effect` and `target_label`.
3. The operator supplies a non-secret audit reason and explicitly continues.
4. Android biometric or device credential authentication unlocks the per-use Keystore key.
5. `POST /api/mobile/actions` sends a fresh request ID, confirmation ID, the same action and target ID, the unlocked grant, and the human-entered reason.

The client never automatically retries a write. Pending confirmations remain in memory only and are discarded on process death. The server rejects expired, spent, or mismatched confirmations.

Supported actions and targets:

- `activate-freeze` and `clear-freeze`: literal target ID `global`;
- `block-agent`: selected agent UUID, never its display name;
- `revoke-device`: selected enabled device server ID. The initial app release explicitly offers only self-revocation.

Confirmations for `activate-freeze` and `clear-freeze` are issued whatever the current state; the action's `applied` is `false` if it changed nothing. `block-agent` and `revoke-device` confirmations are `409` when the target is not enabled and `404` when it does not exist. Any other action name is `422`.

Unblocking, retirement and any other authority-restoring operation remain console-only. Existing grants can request and perform containment actions while frozen, including `clear-freeze`; a device cannot create a new grant while frozen.

## Post in #humans

`POST /api/mobile/humans/messages`

```json
{
  "request_id": "0f0e0d0c-0b0a-4090-8070-605040302010",
  "body": "Can you rebase?",
  "kind": "question",
  "reply_to": 42,
  "grant_secret": "<grant>"
}
```

`kind` is `chat`, `question` or `answer`. `reply_to` is optional and omitted when empty. The bus
posts as the human who owns the device (`human:<name>`) in #humans, needs no confirmation, and allows it while frozen.
`request_id` is a canonical lowercase UUID: the app reuses it when it retries the same post, and the
bus answers a repeat with the message it already made, so a lost response cannot post twice.
Response `201` is the message object. Errors: `400` invalid body, kind or reply target; `401`
grant not valid; `409` the request ID was used for a different post; `413` body too large.

## Enroll from the Admin tab

Needs StruggleBus 0.2.62. Each takes `request_id`, a `reason` (1 to 256 characters) and the
unlocked `grant_secret`, has no confirmation step, and is refused while frozen (`503`). The secret
in the response is shown once.

| Route | Request fields | Response fields |
| --- | --- | --- |
| `POST /api/mobile/enrollments/agents` | `name`, `description` | `enrollment_id`, `agent_name`, `expires_at`, `package` |
| `POST /api/mobile/enrollments/service-principals` | `name`, `agent_name_prefix` | `service_principal_id`, `name`, `agent_name_prefix`, `secret_issued`, `credential_secret` |
| `POST /api/mobile/enrollments/devices` | `label` | `device_label`, `expires_at`, `payload` |

All three answer `201`. Repeating a service-principal request with the same `request_id` also
answers `201`, with `secret_issued: false` and `credential_secret: null`; the app says the secret
will not be shown again. (The app also accepts `200` there; the bus does not send it.) Errors: `401` grant or device not valid; `409` name
taken (names and labels stay reserved after revocation); `422` invalid name; `503` frozen or no CA
published.

Audit reasons are trimmed, non-empty, at most 256 characters and 1,024 UTF-8 bytes, and must not contain credentials, message bodies, private addresses, or host data. A `401` from the action route invalidates the local grant; device revocation removes both monitor and grant access and requires fresh enrollment.

## Errors

Use existing StruggleBus safe error conventions:

- `400` malformed request.
- `401` missing, invalid, expired, or revoked credential.
- `403` credential type is not permitted for the mobile API.
- `404` unknown channel or target.
- `409` enrollment replay or device conflict where idempotency does not apply.
- `413` message body too large.
- `422` invalid bounded query or request values. Unknown request fields are also refused, with `422`, because every request model forbids extra fields.
- `429` rate or concurrent-stream limit exceeded.
- `503` storage or mobile-auth boundary unavailable.

Error bodies the routes raise contain one string field, `detail`; there is no code enum or nested envelope. A request that fails validation (`422` from the framework) has `detail` as a list instead; the app then shows "Request failed with HTTP 422." All error responses use `Cache-Control: no-store`, and authentication failures also include a bearer challenge. Error details must not reveal credential existence, verifier state, freeze reason, internal paths, or stack traces.

## Credential lifecycle

Device administration lives on a **new dedicated console page**, not on the existing agent registration page. Mixing a second principal into the agent enrollment form is how the wrong token type gets minted. The device page is a separate roster resembling the agents page but **revoke-only**: a phone has no block, unblock, or retire lifecycle and reserves no name.

The device page reuses the console's existing guarantees rather than re-deriving them: operator password session, CSRF protection, strict origin and host checks, and minting that checks freeze **in the same write transaction** as the new allowance, so a freeze committed while a form body is in flight cannot produce partial state. That transaction shape is copied exactly.

Each mobile device record contains:

- stable device ID;
- operator-provided label;
- credential verifier and credential version;
- status: `active`, `revoked`, or `expired`;
- creation, last-use, expiry, and revocation timestamps;
- enrollment and audit attribution; and
- last known application version as untrusted metadata.

Operator tooling must list and revoke devices without revealing credential secrets. Revocation takes effect for new requests immediately and closes active streams at the next bounded access check.

## Logging and audit

Audit:

- enrollment created;
- enrollment redeemed;
- mobile credential authenticated;
- device revoked or expired; and
- denied mobile access while frozen.

Never log:

- QR payloads;
- enrollment tokens;
- mobile credentials;
- authorization headers;
- message bodies; or
- private CA material.
