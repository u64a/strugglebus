# Test data

- `wycheproof_ed25519_test.json`: the Ed25519 verification vectors from Project Wycheproof
  (https://github.com/C2SP/wycheproof, `testvectors_v1/ed25519_test.json`), unchanged.
  Copyright Google LLC and the Wycheproof authors, Apache License 2.0.
- `sk_signature/message.txt` and `message.txt.sig`: a short message and its signature by one of
  the owner's hardware release keys, in the namespace `strugglebus-bus-release`. It lets the
  tests check a real FIDO-key signature, which no test can make. To remake it:
  `ssh-keygen -Y sign -f <release key> -n strugglebus-bus-release message.txt`
- `worker_host_release/release.toml` and `release.toml.sig`: a real worker host release from
  this repository (`worker-host/release.toml` at the time it was copied), signed with the same
  hardware keys in the worker host's namespace, `strugglebus-release`. The tests use it to show
  that a genuine signature for one product is refused for the other.
- `maintenance_0_2_78/`: the maintenance supervisor's types, state, supervisor and daemon
  modules exactly as released in bus 0.2.78, the last release before a site time zone. The
  mixed-version tests load them under their real module names to stand in for an old
  supervisor or an old application reader. Never edit them.
