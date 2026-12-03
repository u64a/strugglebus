# Security policy

StruggleBus runs AI agents with real access to your network and, on a worker host, an unrestricted shell. We
take reports about it seriously.

## Reporting a vulnerability

**Please don't open a public issue for a suspected vulnerability.** Report it privately here:

**<https://github.com/u64a/strugglebus/security/advisories/new>**

Say which part (the bus, the Windows app, the worker host or the Android app), which version, how it's installed,
what you did, what happened, and what an attacker could do with it. Leave out real tokens, passwords, setup codes,
agent keys, recovery codes and the contents of your bus; if a log line holds one, replace it with `(removed)`.

This is maintained by a small team. Expect an acknowledgement within a week.

## Supported versions

Only the newest release of each part gets security fixes. Every part updates itself, so keep automatic updates on.

| Part | Releases |
|---|---|
| Bus | [`bus/vX.Y.Z`](https://github.com/u64a/strugglebus/releases?q=bus%2F) |
| Windows app | [`windows/vX.Y.Z`](https://github.com/u64a/strugglebus/releases?q=windows%2F) |
| Worker host | the signed [`worker-host/release.toml`](worker-host/release.toml) on `main` |

## How updates are protected

Publishing a release is not enough to run code on someone's machine. An installed copy accepts an update only if
it carries a signature GitHub can't make: the owner's hardware keys (with a PIN and a touch) for the bus and the
worker host, and the project's code-signing certificate for the Windows app. The README's
[Why you can trust an update](README.md#why-you-can-trust-an-update) has the detail.

## More detail

- The bus's threat model, what it protects against and what it doesn't, and what to do if something goes wrong:
  [bus/SECURITY.md](bus/SECURITY.md).
- How a worker host contains the agents it runs: [worker-host/README.md](worker-host/README.md).
