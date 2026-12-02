# Contributing

Thanks for looking. Bug reports, ideas and pull requests are all welcome.

## Questions and ideas

- **A question, or showing off your setup:** start a [Discussion](https://github.com/u64a/strugglebus/discussions).
- **A bug, or a feature you'd like:** open an [issue](https://github.com/u64a/strugglebus/issues/new/choose).
- **A security problem:** don't open an issue; see [SECURITY.md](SECURITY.md).

## Changing the code

Each part builds and tests on its own; the README's [Working on it](README.md#working-on-it) has the commands.

- **Open pull requests against `main`.** Every pull request runs every part's tests, whatever it touches, along
  with a secrets scan. Keep a pull request to one change, with tests for the behaviour it changes.
- **Each part has a quality gate** that keeps every function simple and well tested (a CRAP score under 10, and
  high coverage). If your change trips it, split the function rather than loosening the gate.
- **Never commit a secret**, a real token, a database or a local environment file, even in a test. Tests use
  made-up values. If the secrets scan flags a line of yours, reword the line; don't add an exception.
- **Contracts are shared on purpose.** Files in [`contracts/`](contracts/) are what two parts must agree on byte
  for byte. Changing one means changing both sides in the same pull request.
- **Some changes need the owner's review before they merge:** anything under `worker-host/`, any signed release
  file, and the workflows and rules under `.github/` ([CODEOWNERS](.github/CODEOWNERS)). The worker host runs
  agents with unrestricted shells on people's PCs, so a person reads every change to it.

Part-specific notes: [bus/CONTRIBUTING.md](bus/CONTRIBUTING.md).

## Writing

Words a person reads (the apps, the console, the docs, error messages) are in plain English: short sentences,
active voice, and the names people recognise rather than how the system is built.

## Licence

By contributing you agree that your contribution is licensed under the [MIT licence](LICENSE).
