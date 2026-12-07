"""Where the shared contract vectors are: the monorepo's top-level `contracts/<contract>/` (read by the App's, the bus's
and the host's tests alike), else this repository's own copy in tests/data/vectors (one folder for all of them).

In the monorepo every file read is checked against its pinned SHA-256 first (contracts/README.md, "Tests pin the
hash"): a contract changed by accident fails here loudly instead of quietly agreeing with itself. A deliberate
change updates the pin in the same pull request."""
from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / "tests" / "data" / "vectors"
CONTRACTS = ROOT.parent / "contracts"
NAMES = ("host-command", "fleet", "host-enrol", "host-status", "host-events", "sealed-signin", "repo-urls", "signers")

PINNED = {
    "fleet/allowed_signers": "5b53de4caa1fbc08f76012e949354afd8aa188eb45bf9d94efea0a87535cb8b0",
    "fleet/compose/add-coordinator-after.toml": "fa5d47f91a4607fe580d2eb9a51f55b4ad5fb660e9ddfba8063735fa2788866d",
    "fleet/compose/add-coordinator-broad-after.toml": "2a92205d16792f8d1fba65e081ed21b4c6d12f2c4a99d150091454089fd71558",
    "fleet/compose/add-coordinator-no-engine-after.toml": "037e9a8d27a20fac831209451cc79fa4c68f8257499392e1c1db124f2986f28e",
    "fleet/compose/change-after.toml": "e0afa12eb033249c4dba5b47d002b3edfdbabc6fc9e52ada75660cd77c1db15b",  # gitleaks:allow
    "fleet/compose/change-rules-after.toml": "4bd85400329579159405b57a3a1c0ad32d69137b431c502aa67a1153cb2d47bb",  # gitleaks:allow
    "fleet/compose/change-rules-before.toml": "3c58bfc555233fdf4110c13606dd8188ae74647f9937b54339d98d6f385839aa",  # gitleaks:allow
    "fleet/compose/change.json": "a58eab616c15b6b45c3c9d8cf60110831b7b901124d254c92b57fdd6e057cecd",  # gitleaks:allow
    "fleet/compose/coordinators.json": "0f8a822ee18842b7e8ccea5d766e92161cb26a03a09056a2c30faf9a2f0f998e",
    "fleet/compose/hand-edited.toml": "ba9da1b1bfeed4b05274d5eaeaf6a7e5b1726263484f1475f91b3aa6c350d4ce",
    "fleet/compose/not-a-fleet.json": "6120834a486958d06f8165caddf424478052036cfed75e0729717d3bf5949a8b",
    "fleet/compose/not-fleet-release.toml": "3d2e5ca076750716bdad8165a65a0edbb7535987a93becd621f3b291b69ae411",
    "fleet/compose/not-fleet-statement.txt": "0e5cc480877428ad3bf99402d37e5d2b2671842df8103d4d82de2bd22518002a",
    "fleet/compose/remove-coordinator-after.toml": "b4c290ac70f06766ec59f1c09e7315d50a7b31c65665e22f4dda0418a84c6f35",
    "fleet/compose/remove-host-after.toml": "457e8cec1a00a4936bb5dee7616aae84bc5534c48bce651b7b5c5b52387c9a5d",
    "fleet/compose/two-each.toml": "72e8618edefcc36a8de298479ade713ba801f98a3784fedf9d8310ac9fdf48f5",
    "fleet/compose/after.toml": "4d3204e326ae634fa138b626259316d6c40b428e279d8b413be4cb683d03037e",
    "fleet/compose/before.toml": "bc1ace56aca1c25b0431de9d0a0cc7425b2eb8f76a46acbae24825ee5184fc16",
    "fleet/compose/duplicate-id.toml": "9628751f094bc74a2a97efe48002fffbb1f6344bf3063996e5ee11f510d8d968",
    "fleet/compose/duplicate-name.toml": "5b8090ed8c1993eb700b14eed9faf74118abd8315f263754c0692ec742a33512",
    "fleet/compose/expected.json": "1c7cdb4797905e461c830cc430330f4b700d19ff52475b2bd71ff620c5f572a4",
    "fleet/compose/plain-ed25519.sig": "9827c7ef1ca0847daa6766015d0e7646148a29ab3bc8901bfc15f81a11ac5e70",
    "fleet/compose/serial-missing.toml": "e84c5aba79bb43de44d301937ac9a4d0d38df52886052e29d1562df432fc83e3",
    "fleet/compose/serial-twice.toml": "ac3e34c8b0583e73dc3b06c70112161aa841218dc99349abd75cfacc9d91542f",
    "fleet/compose/sk-touch-only.sig": "8212ff6ced555eb3acbb9cd37005eadca0c4f2add72a1d09eec2b98f55d126a3",
    "fleet/compose/sk-touch-pin.sig": "30ee0bc2339dd464f93ec6589e9804dbb444cc187b171bd83986baeaf49c7b1e",
    "fleet/compose/start-bare.toml": "b3dbd5aee8fdb99d3feaab96088f7e99e89d6ce663ad3f95f169f641e5895fae",
    "fleet/compose/start-owner.toml": "0bc05161ba4685f83c6884841c2209ac774d0af731c832c0d9a3990ea8d35554",
    "fleet/compose/start-then-coordinator.toml": "8462665db2e6667f0a61f10456db2fa9c9374d1f9cdc3e5f531367c3329c28d8",
    "fleet/compose/start-then-host.toml": "ab45a64002c6cda488504e6bd14dd66a6ef21267ee990569a5dbfd4802ad8590",
    "fleet/compose/start.json": "291f95fc70f838f3adf7482e73d2d53185fec0cc125e2e77535d827356f02567",
    "fleet/compose/unknown-table.toml": "e1958803207854461e5d2507f6749ea7056a5518868b5c32da0fe78a0e910219",
    "fleet/expected.json": "23847bf391391ed95bc18f54317bfb3a39cb6238127961b3e4f558f93558a5ab",
    "fleet/fleet-changed-byte.toml": "0c8cb19ff53329b19d1cadef4ddfd08453533d16a8573fc006ef905d61d109dc",
    "fleet/fleet-changed-byte.toml.sig": "15e8b028f1d1e7a3ae5d1776e62939f3b65d6bc9d43052d9bad75fbfc6621d51",
    "fleet/fleet-wrong-namespace.toml": "bc1ace56aca1c25b0431de9d0a0cc7425b2eb8f76a46acbae24825ee5184fc16",
    "fleet/fleet-wrong-namespace.toml.sig": "6c91fab1a50618e9d786faccafdc80cb12cc75049fb9354d8f02e4cc82fb039a",
    "fleet/fleet.toml": "bc1ace56aca1c25b0431de9d0a0cc7425b2eb8f76a46acbae24825ee5184fc16",
    "fleet/fleet.toml.sig": "15e8b028f1d1e7a3ae5d1776e62939f3b65d6bc9d43052d9bad75fbfc6621d51",
    "fleet/fleet-webauthn.toml.sig": "fc343a8f9b2cec319140fbd450e654322c4f1b2778044ccbf7dbec2079d1b08f",  # gitleaks:allow
    "fleet/fleet-webauthn.toml": "bc1ace56aca1c25b0431de9d0a0cc7425b2eb8f76a46acbae24825ee5184fc16",  # gitleaks:allow
    "fleet/fleet-truncated.toml.sig": "6b748c9275001b26a0701166d5ed0aae08f4368e9a22197763575ce363d682eb",  # gitleaks:allow
    "fleet/fleet-truncated.toml": "bc1ace56aca1c25b0431de9d0a0cc7425b2eb8f76a46acbae24825ee5184fc16",  # gitleaks:allow
    "fleet/fleet-touch-only.toml.sig": "16e6878057e43077944c750c4a7427ae0ee1054a9054a1ad43d2e74e03e40b20",  # gitleaks:allow
    "fleet/fleet-touch-only.toml": "bc1ace56aca1c25b0431de9d0a0cc7425b2eb8f76a46acbae24825ee5184fc16",  # gitleaks:allow
    "fleet/fleet-sk-ecdsa.toml.sig": "39f5f5d0f3172913591d4177232d1c8d60684f7675e3ff8948c849c0d13635b3",  # gitleaks:allow
    "fleet/fleet-sk-ecdsa.toml": "bc1ace56aca1c25b0431de9d0a0cc7425b2eb8f76a46acbae24825ee5184fc16",  # gitleaks:allow
    "fleet/fleet-plain-key.toml.sig": "2c66b650c66e8b39c4d83c4954cbd2c244d73c2eb2e1187066213af1a55a3f8a",  # gitleaks:allow
    "fleet/fleet-plain-key.toml": "bc1ace56aca1c25b0431de9d0a0cc7425b2eb8f76a46acbae24825ee5184fc16",  # gitleaks:allow
    "fleet/fleet-pin-only.toml.sig": "512e74cecb8ab6706b6376976c9851b80ca62c4ceec37321377fc4be3e6c1433",  # gitleaks:allow
    "fleet/fleet-pin-only.toml": "bc1ace56aca1c25b0431de9d0a0cc7425b2eb8f76a46acbae24825ee5184fc16",  # gitleaks:allow
    "fleet/fleet-extra-flags.toml.sig": "b34add8c4cb19b89923c956afd784896005a2b42e4e588695abd1adf88655d87",  # gitleaks:allow
    "fleet/fleet-extra-flags.toml": "bc1ace56aca1c25b0431de9d0a0cc7425b2eb8f76a46acbae24825ee5184fc16",  # gitleaks:allow
    "host-command/allowed_signers": "5b53de4caa1fbc08f76012e949354afd8aa188eb45bf9d94efea0a87535cb8b0",
    "host-command/app-composed.json": "ea5e00962d084aa4c78e5d761c7b31346f67ef197816e5126bd813e0818598af",  # gitleaks:allow
    "host-command/cmd-bad-verb.json": "4903f095e401b6a1a1a227f05f61f1f80363602f536ba2c394664781564888d2",
    "host-command/cmd-bad-verb.json.sig": "e028ceb8a538518e37edb0c3873167ed9017863f902e24cf3b0ed291129a7d54",
    "host-command/cmd-duplicate-key.json": "6abccbb02715cb52fcbb4acbe8dced669fb30e8487caec1e7639254c806ba894",  # gitleaks:allow
    "host-command/cmd-duplicate-key.json.sig": "f9125774ab8c27c864265f6a1090603468ccd2da2c64429186cdba023e308302",  # gitleaks:allow
    "host-command/cmd-expired.json": "759d5429adf499cbbef682a7465308d4cc2095e63861df05cddf56725268f818",
    "host-command/cmd-expired.json.sig": "ba9e86b39767ec6e3821335ca659b4511ae0fa8cb512ecb9a86e6865537fc6fa",
    "host-command/cmd-fleet-namespace.json": "327da762176918480b67dc11b493458e211c0bb521ee9e5911d9d8071d51db50",
    "host-command/cmd-fleet-namespace.json.sig": "1ed10d5f2819b719518fee28ae432e883a5cd90de2283309347444afb430f7e3",
    "host-command/cmd-from-future.json": "e978caa57cc9c2861665e66954b3978bde63ffba9aac8e51360a9809269537d3",
    "host-command/cmd-from-future.json.sig": "ea28d98991cca60f6755af5ea7a000cbf0ffe70311438963acb263402ad24dda",
    "host-command/cmd-other-host.json": "2d7f8e4615b8373a1f86fea48f75e242c3f69b3d2469ce6acdb98919a06c303b",
    "host-command/cmd-other-host.json.sig": "22f2b4350325fed239f7ee35b1c818fe2f556c3a974e276eb5ce66324cb573cc",
    "host-command/cmd-pause.json": "0cd70865791f275bf3854ae706510629d1e753a0f903f36d22f2b8636e0e72db",
    "host-command/cmd-pause.json.sig": "4b22622881cf720738cc27ae9791e49812ce2abd4cdf52e4aaeaebfc26b519fd",
    "host-command/cmd-replayed.json": "0cd70865791f275bf3854ae706510629d1e753a0f903f36d22f2b8636e0e72db",
    "host-command/cmd-replayed.json.sig": "4b22622881cf720738cc27ae9791e49812ce2abd4cdf52e4aaeaebfc26b519fd",
    "host-command/cmd-too-long.json": "fd42b85bcc5bd68838f47e57d001115760c2dc30a044a1bdfa721dd272108db8",
    "host-command/cmd-too-long.json.sig": "7dda22a3ebe0e6deb9ccea27760c66215fce211ef77aecb7c3bc49d915889e02",
    "host-command/cmd-unknown-field.json": "1ec4939c20296574c444ecb0fc97fca90738f7b3ed07888bbeae8c8983bfc82e",
    "host-command/cmd-unknown-field.json.sig": "a6865b43c63f2b10fa5b9983cd498db350964447f8c031af255e0f0bd4771e08",
    "host-command/cmd-update.json": "adab7cf91cd43f91c7b1ad48efdc01e2ed6948a96d011f05a47f61debbbe4d18",
    "host-command/cmd-update.json.sig": "a645703718cf6cbafcb05b782da3007b77439ef9886c623358cc2e0ce4bc180c",
    "host-command/expected.json": "72438b449c4f20c30fe997f030907f4042e7bcccd923b86a2b2b3bbbc9513d43",
    "host-command/cmd-webauthn.json.sig": "91f43b46ad5a27b5a5adf89a927b1211f4030dcf827aa025c6c662ebadbee4c7",  # gitleaks:allow
    "host-command/cmd-webauthn.json": "751748f25780ad074026e1a4e23baaad3dd987eaa9e9a8756e7e424dbd869a46",  # gitleaks:allow
    "host-command/cmd-truncated.json.sig": "ecc23041c8d5afb3e99fde6eaf877d2d367aebb08fc2940d0ef5fafbaa683fc5",  # gitleaks:allow
    "host-command/cmd-truncated.json": "533d8f6d02af5bdd67173b80441b61a0fe582162534409b65d7463c281815af9",  # gitleaks:allow
    "host-command/cmd-touch-only.json.sig": "9b5e01b3521a6daf97333369df8890aa8ea642e73df99af54a263d8ee82eb77d",  # gitleaks:allow
    "host-command/cmd-touch-only.json": "39b42a8dfa92ba36ff1edc45e2ddb879a2e8c1b743ec389105cd311f7864dfb6",  # gitleaks:allow
    "host-command/cmd-sk-ecdsa.json.sig": "69532b3b12ea51560b0ee8d1b68036d7eb958f34b9cbc639bd413891175399a7",  # gitleaks:allow
    "host-command/cmd-sk-ecdsa.json": "4cf234d03292518f3bbef4227d21c81a7477d7c91cc6ba55f2f84a884e4cea32",  # gitleaks:allow
    "host-command/cmd-plain-key.json.sig": "e633c29a981fc375664578bf0f2584714905563b0eccba7dc3b441fa922e22a0",  # gitleaks:allow
    "host-command/cmd-plain-key.json": "8f24c2880ee67ecf4f0b952b4b87bc39bdae30e695329a03a1c18860497524b0",  # gitleaks:allow
    "host-command/cmd-pin-only.json.sig": "c11d4dd82bc1ecb79711f321d6f371719a47ac7044a10e70aee37d95590f9568",  # gitleaks:allow
    "host-command/cmd-pin-only.json": "d4a51ff5b0c718aac513fb031b3bd7dc148a98a45424c3bc93f9b1189b7077b2",  # gitleaks:allow
    "host-command/cmd-extra-flags.json.sig": "b3cd91c5cdcd2e33d39fcd20998209d714f20867618b341bf3064acb481e1997",  # gitleaks:allow
    "host-command/cmd-extra-flags.json": "6b596e8f3b2810fa3bf51793cc3844e23606c41dc0f8b7d86983c1996801638a",  # gitleaks:allow
    # B-30 part 2b: the offboard document, no signature (bus-dev 35691): signed at test time (test_host_offboard.py)
    "host-command/cmd-offboard.json": "975a21ca9a22b7dd17354a8045a65fafaf67538d6d77080360faa5ebd411293c",  # gitleaks:allow
    "host-command/offboard-composed.json": "5c6cec93b889b3475f7615f92384bef943cbdb2d3a0ab2010558cd8a7e9bb8df",  # gitleaks:allow
    "host-enrol/sbhost-enrol.json": "42d75e14b586793374addfa1e22f1627bb887fea0eb88af7f16fdb06d61e9782",
    "host-events/batch-21-events.json": "fd6829da23ad0ef0b08dcbe31b3e4892552cbd5098c274392d892e20a8a7dac6",
    "host-events/batch-free-text.json": "57c7d53c20999b248d6bcd54e7c176d02f7e3b6b588d88490201e66a460cf4d7",
    "host-events/batch-good.json": "5c44f56c43fecdef291402af215d66b2ba271a66bddc07561181634c935080ce",
    "host-events/batch-unknown-field.json": "1d18126b7320e48773ade472911b546e87ce6f74a7dc6eff2e0791b8c1a24554",
    "host-events/batch-unknown-type.json": "0635459985075b2b1347a8bde778a99f2be11f493ce5b1a47a4436e276b46bc5",
    "host-events/batch-wrong-agent.json": "7d28fc908d328aabd9b7d19c1940436dd279071a4d9ed79efc3575a8b72b3c9a",
    "host-events/batch-worker-stopped.json": "f16dad77406a9be120797ef5112174ec8b5e1664ee9cd47fcb40fae235cf7587",
    "host-events/batch-self-check-failed.json": "b2d88c412d034841147f2fee40f898ab4df6b0e82dd5c6bcb9c6066d7e9a0112",
    "host-events/batch-host-offboarded.json": "77b3a08cf47cdd86f3c1ffc98c1f027d9637a7740de120ab0fb640924fa0b05e",  # bus PR 293
    "host-events/batch-browser-started.json": "054806b367ab0118995a6a0f766c145fdac832e2eee6d0b8c54072232e641f70",  # bus PR 325
    "host-events/batch-signers.json": "a1548f4ef8c384fbd586b58b025232563650e1fd02ec5edae046c709cab50f50",  # bus PR 332 (B-121 3b)
    "host-status/snapshot-v2-running-tasks.json": "e78d77dbfeced3ab2a374b4c3c468ccff7e0aa72ef2d56f5c0996474cdcb6ff7",
    "host-status/snapshot-v2-tools.json": "6db9e27b63a056cbe88b9ec815427df24b71b560420485283179562bbf3ee833",
    "host-events/expected.json": "a5c9b063253c8bc1d88041caea1816993143fb99e955a5d4f368b815bd07f801",
    "host-events/batch-clone-unsafe-config.json": "0f4071ff35df47c70a8ffea09caffd0f9e8ee9785f73d141751835e9b660b64b",
    "host-events/batch-copilot-signin.json": "7449977f5e5d85005849b23b174f8d72839b86cc4ea7906d2fb168ec53c3b3df",
    "host-events/batch-limits-cannot-admit.json": "fc04d1f016dc040cc28086515d53a01bb84775c7487d6f68b457300da7cf1ec1",
    "host-events/batch-command-refused.json": "012413ab19a99a168420b64f9e6900d203051c4f3f5079410252a9af737a969f",
    "host-events/batch-command-refused-no-seq.json": "a3d7674cf69d45b0233ba65125114651ae8d41b93ae5db401a7cbb15a1d218ac",
    "sealed-signin/vector.json": "9933734beb37fbd9d90dab20e30e86684cd5310f274f1e878a5b502130aad8df",
    "sealed-signin/vector-github.json": "5c38af37e75cf70a8f78868cf315b576d675d55126355b461336feeb060369d2",
    "host-status/sample-v2.json": "f0377cc9142d2c9a2382d18ae9d9c5eaeb2d89a5815077964f45b238fa1e3ca3",
    "host-status/snapshot-v2-device.json": "4ede2b330023e0179b2a62ebbf577d8dcacd8ef025f19ea354a7755faaee0e3a",
    "repo-urls/repo-url-cases.json": "7b2d19571dffbe1a2dad265f9c526794914e78d972f246a3c21943bedf5359f0",  # gitleaks:allow
    "host-status/snapshot-v2.json": "dfdd19e0aa5ae9e4a02ce41eb192067c1df17030894f7beca9388eb352d55555",
    # B-121 phase 3: signers documents, written by tests/make_signers_vectors.py (contracts/signers/README.md)
    "signers/32-signers.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/32-signers.toml": "0e527cf18e885a1867107f7d3f8b311e87e636a57fdbf9d9e1d313ac46be705a",  # gitleaks:allow
    "signers/32-signers.toml.sig": "b868ee8e8cd2115330eb0cc15089a4352b275d89b123e4977e87cc1d4d8d764d",  # gitleaks:allow
    "signers/at-64kb.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/at-64kb.toml": "053f03270925071c5bec3cec4a3ec7c6c520232e5767fc897cfc05611d1a3f73",  # gitleaks:allow
    "signers/at-64kb.toml.sig": "7946bb3d818d9fcc3cbf5cb8bba6aa520f75d0241619550fbc9a3854a14ab40a",  # gitleaks:allow
    "signers/bad-human-name.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/bad-human-name.toml": "de726d5c491ea8ced04cbd43b6396d37758ae24d1a43d23de7db9b5dd403d484",  # gitleaks:allow
    "signers/bad-human-name.toml.sig": "8d97a12ab002a9922bd9b4f714946a90556a6fd0b20d710c3569bd0f55e59e61",  # gitleaks:allow
    "signers/bad-namespace.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/bad-namespace.toml": "2613c2ff36e1fb444f19f487f95a1b309d8d1c9c90ee0dda383598d43b6c9b85",  # gitleaks:allow
    "signers/bad-namespace.toml.sig": "3bad2958372919e18b187d0f58b2d1e25fe8904e159ef4af195e1b0512d64526",  # gitleaks:allow
    "signers/below-floor-fleet.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/below-floor-fleet.toml": "0e23efc9e9d10bb7376474b18c7760c7f888033ba467def1dc77705e520d22a7",  # gitleaks:allow
    "signers/below-floor-fleet.toml.sig": "27a1c5aa6f68afb859312961fccb507b255d4635a59af288f70bca6aecab00f5",  # gitleaks:allow
    "signers/below-floor-host-command.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/below-floor-host-command.toml": "e492a6ba407980cc6f1277d689282d87c852ec82b6cbc2d5ae4b8f7c7d59ade3",  # gitleaks:allow
    "signers/below-floor-host-command.toml.sig": "6c7058ee9b379406df42f7cd23aa55002be8ac48876521946c59e33a440a6665",  # gitleaks:allow
    "signers/below-floor-signers.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/below-floor-signers.toml": "3a59f9fd9089a1a1b62f941945a8c8e3cb5a0c99b920976b5c24fc493d03e992",  # gitleaks:allow
    "signers/below-floor-signers.toml.sig": "dc5676b0f6f29b2f523c802490b1e8b5c950a2c6daa650cddc68a10990087179",  # gitleaks:allow
    "signers/cancel-by-removed-key.state.json": "a81caf4b67eb66a60ffec6447fc249b671a24d78f5ef5a1600c8cd97c9d88c93",  # gitleaks:allow
    "signers/cancel-by-removed-key.toml": "863405abfbd08e4611fd7204db426e41518b9cdc740f77e38969ed9be45f2ac6",  # gitleaks:allow
    "signers/cancel-by-removed-key.toml.sig": "97db7ec00ab847d36c10b57013dde39c6fac8ceb2078d57d654b476c74d31a5a",  # gitleaks:allow
    "signers/cancel-by-surviving-key.state.json": "69d43d6e7ccf687f23fe91d6819d68bf6c020c16d1b157961f23bce8d3888ea2",  # gitleaks:allow
    "signers/cancel-by-surviving-key.toml": "23db1c651105d148c75e12aef84e92cd9122d69ab6f8ffdcbcc10c674f38f4b4",  # gitleaks:allow
    "signers/cancel-by-surviving-key.toml.sig": "b4fb0fab2eaeed044a133c925e3e7282c66d6078b5cf1695e2409f52eb19dd52",  # gitleaks:allow
    "signers/cancel-nothing-pending.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/cancel-nothing-pending.toml": "23db1c651105d148c75e12aef84e92cd9122d69ab6f8ffdcbcc10c674f38f4b4",  # gitleaks:allow
    "signers/cancel-nothing-pending.toml.sig": "b4fb0fab2eaeed044a133c925e3e7282c66d6078b5cf1695e2409f52eb19dd52",  # gitleaks:allow
    "signers/cancel-replayed-as-signers.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/cancel-replayed-as-signers.toml": "23db1c651105d148c75e12aef84e92cd9122d69ab6f8ffdcbcc10c674f38f4b4",  # gitleaks:allow
    "signers/cancel-replayed-as-signers.toml.sig": "b4fb0fab2eaeed044a133c925e3e7282c66d6078b5cf1695e2409f52eb19dd52",  # gitleaks:allow
    "signers/cancel-without-kind.state.json": "69d43d6e7ccf687f23fe91d6819d68bf6c020c16d1b157961f23bce8d3888ea2",  # gitleaks:allow
    "signers/cancel-without-kind.toml": "6b0102f0714c8e1427a37810970385ba3cd3cb832e2dc5bc492f9640052a1238",  # gitleaks:allow
    "signers/cancel-without-kind.toml.sig": "d6d030a591c05c2549b3891c99b1acd5d437869116bd053f0b9f2634982ab2b4",  # gitleaks:allow
    "signers/cancel-wrong-sha256.state.json": "69d43d6e7ccf687f23fe91d6819d68bf6c020c16d1b157961f23bce8d3888ea2",  # gitleaks:allow
    "signers/cancel-wrong-sha256.toml": "863405abfbd08e4611fd7204db426e41518b9cdc740f77e38969ed9be45f2ac6",  # gitleaks:allow
    "signers/cancel-wrong-sha256.toml.sig": "97db7ec00ab847d36c10b57013dde39c6fac8ceb2078d57d654b476c74d31a5a",  # gitleaks:allow
    "signers/changed-byte.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/changed-byte.toml": "ed43ae841e5c39d06036470de9f87f9447b28d7a74236426e5c328bf2b55a4d0",  # gitleaks:allow
    "signers/changed-byte.toml.sig": "392054aedafccb057ac9c01ba8b7df4a70aef8ddd0f237a0890207684ca9a122",  # gitleaks:allow
    "signers/contested-one-human.state.json": "7f3c57ad14efb6f5e729b1e5d7c0d6fd8347e82477c1c452295a8d7c5f076f90",  # gitleaks:allow
    "signers/contested-one-human.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/contested-one-human.toml.sig": "10ac6746baaf1f30882db1a4664e02837364dacf8b0f4643d733efa8734ede23",  # gitleaks:allow
    "signers/contested-two-humans.state.json": "7f3c57ad14efb6f5e729b1e5d7c0d6fd8347e82477c1c452295a8d7c5f076f90",  # gitleaks:allow
    "signers/contested-two-humans.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/contested-two-humans.toml.sig": "392054aedafccb057ac9c01ba8b7df4a70aef8ddd0f237a0890207684ca9a122",  # gitleaks:allow
    "signers/cooled-key-signs.state.json": "fbbee25fd4de0723f703787a4763caaf296064ede4fba64436efd2cc86f5f09b",  # gitleaks:allow
    "signers/cooled-key-signs.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/cooled-key-signs.toml.sig": "1a98d26783dd8039c26320692eae141d92f804c7d071c7bc51b356bcd7a970c7",  # gitleaks:allow
    "signers/cooling-key-alone.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/cooling-key-alone.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/cooling-key-alone.toml.sig": "a99aafc5b8fe3ddea02f287040052a17702619698dbececdcf523e9f827beb35",  # gitleaks:allow
    "signers/cooling-key-signs.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/cooling-key-signs.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/cooling-key-signs.toml.sig": "1a98d26783dd8039c26320692eae141d92f804c7d071c7bc51b356bcd7a970c7",  # gitleaks:allow
    "signers/duplicate-human.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/duplicate-human.toml": "dcbb302e1f312702d7bbb4a33f1176bbca02b16e863e8ec9db661895279c9a19",  # gitleaks:allow
    "signers/duplicate-human.toml.sig": "9afde3a2e269f9e3189706c360cdeb9439d80003a1f8c60751f3d524c0b50725",  # gitleaks:allow
    "signers/duplicate-serial.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/duplicate-serial.toml": "73fa5e837fe21afa1126b98578535284dd2f8c2bd33985d2bf8fe33659c68a5f",  # gitleaks:allow
    "signers/duplicate-serial.toml.sig": "6ba8784aa7feaa3efaeda622b4e99511d9e997c00663b55e93646f388b0f3192",  # gitleaks:allow
    "signers/expected.json": "57221ac1804cec6045b40d1e0188b0f70eebe18a005ee474ca7c00cd0171704f",  # gitleaks:allow
    "signers/five-blocks.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/five-blocks.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/five-blocks.toml.sig": "43a9ec38fca320fdd46e4f6a4e8cf52cb0b9ebc4376396a7061cd5f430643ef7",  # gitleaks:allow
    "signers/four-blocks.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/four-blocks.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/four-blocks.toml.sig": "3df66156416fb183378a6657e902ea121c874607325f8bbb7e8693ad94bf0462",  # gitleaks:allow
    "signers/garbage-between-blocks.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/garbage-between-blocks.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/garbage-between-blocks.toml.sig": "9b32979a5af0b11cda69bb6b5d436eddfabfeac607eed2290eaff6b47765b14c",  # gitleaks:allow
    "signers/key-listed-twice.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/key-listed-twice.toml": "8e9a160d103c777c54ace4d4fd5ecaeb8d4ed8cb78e01b90c538ff6fe85c223f",  # gitleaks:allow
    "signers/key-listed-twice.toml.sig": "3954f7256efc622e8bd1a0d8a5a20a075082d5ca77011b45b332dda890cfac3d",  # gitleaks:allow
    "signers/key-two-humans.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/key-two-humans.toml": "4a01574e5128a5ceb4acfb4edd1f648bea786ea07c5056d7a71e4e420066844d",  # gitleaks:allow
    "signers/key-two-humans.toml.sig": "6c0a972804c2854aed25401f20ebb81533c1f875439b44ed4fe7375633127f3b",  # gitleaks:allow
    "signers/no-kind.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/no-kind.toml": "f83b9ca30b66e1896da2d33927e1f16dee95b18e6e6118e2990e6eb9eb047c6d",  # gitleaks:allow
    "signers/no-kind.toml.sig": "ade2d620f2d675fdb8480db03cf5879054cb38a5a663c626b5727f4e7f76f080",  # gitleaks:allow
    "signers/not-sk-ed25519-mislabelled.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/not-sk-ed25519-mislabelled.toml": "4e0ce4cf05817e0b6ce90160a6cea0539729a17d4dfc4966ff7415b02c801f01",  # gitleaks:allow
    "signers/not-sk-ed25519-mislabelled.toml.sig": "b4596904ddef1a5b371af046f66041c0d9b30b138d1c82d60a4b8db1aa091efa",  # gitleaks:allow
    "signers/not-sk-ed25519.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/not-sk-ed25519.toml": "19c3f8f89ab06f9a384d8077e353ef8c51105ebceb689a56be858f174928079b",  # gitleaks:allow
    "signers/not-sk-ed25519.toml.sig": "416436ec176780db2fc6fad0558677fcb82210925ec311ccb05da88ba9995615",  # gitleaks:allow
    "signers/one-human-two-keys.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/one-human-two-keys.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/one-human-two-keys.toml.sig": "d7382522cfc8fdbec1f51eb3580311546ccf448f96fc1e37ddd40167b698a669",  # gitleaks:allow
    "signers/one-human.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/one-human.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/one-human.toml.sig": "10ac6746baaf1f30882db1a4664e02837364dacf8b0f4643d733efa8734ede23",  # gitleaks:allow
    "signers/only-cooling-keys.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/only-cooling-keys.toml": "fc0d8c400c0f341828b1cba9fb12702075508487295c5ae6839d83bac5faf1cf",  # gitleaks:allow
    "signers/only-cooling-keys.toml.sig": "bddcad6950791877a74d1d1ef7d1721f509562d11c63d5cab9afdc6015b6826f",  # gitleaks:allow
    "signers/pending-due.state.json": "86518af50528ec145ccd8b6f2498efdc74448c816e32be31e0a44d1051653b22",  # gitleaks:allow
    "signers/pending-due.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/pending-due.toml.sig": "10ac6746baaf1f30882db1a4664e02837364dacf8b0f4643d733efa8734ede23",  # gitleaks:allow
    "signers/pending-not-due.state.json": "69d43d6e7ccf687f23fe91d6819d68bf6c020c16d1b157961f23bce8d3888ea2",  # gitleaks:allow
    "signers/pending-not-due.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/pending-not-due.toml.sig": "10ac6746baaf1f30882db1a4664e02837364dacf8b0f4643d733efa8734ede23",  # gitleaks:allow
    "signers/pending-second-human.state.json": "69d43d6e7ccf687f23fe91d6819d68bf6c020c16d1b157961f23bce8d3888ea2",  # gitleaks:allow
    "signers/pending-second-human.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/pending-second-human.toml.sig": "392054aedafccb057ac9c01ba8b7df4a70aef8ddd0f237a0890207684ca9a122",  # gitleaks:allow
    "signers/relabel-added-key.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/relabel-added-key.toml": "0df66cecf14a450dce82730558ce39d21e3208dabac5dda8715c88b856901c3b",  # gitleaks:allow
    "signers/relabel-added-key.toml.sig": "f3d8462ccc4c427daa94bf85ba564cb89a923452d891bbfd4adedfa7969ce5ef",  # gitleaks:allow
    "signers/relabel-key-twice.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/relabel-key-twice.toml": "4a01574e5128a5ceb4acfb4edd1f648bea786ea07c5056d7a71e4e420066844d",  # gitleaks:allow
    "signers/relabel-key-twice.toml.sig": "4121d8c5c3933c36b0ffda60bfad229fb4add55c695a1424508e1c95bf78d1f9",  # gitleaks:allow
    "signers/relabelled-key.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/relabelled-key.toml": "bba60ecf38d81f234a21f967ced77eb66d97e42a355d2cf36a6e3e863ae177e2",  # gitleaks:allow
    "signers/relabelled-key.toml.sig": "83961544e85c14661a75b7fbcc7cffb8e975d987871a7fa17aa142df6b7dba66",  # gitleaks:allow
    "signers/release-namespace.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/release-namespace.toml": "652471e448ff5164e2dbca5a959ace9bdd1e53620bfa003385c29152ec8b10e9",  # gitleaks:allow
    "signers/release-namespace.toml.sig": "7cfc29d765b0b7da8daf36c73a1da0481e7c858be329cfec69fde54d5de6a89f",  # gitleaks:allow
    "signers/release-principal.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/release-principal.toml": "f6157680305ec336e3225bfe814cce6077ed8a8366ce527c977911c0610f161a",  # gitleaks:allow
    "signers/release-principal.toml.sig": "469a9a89e8edc35b0b1401cf28e3ca0f5e8cf139efb47d066b2a63b8777712a9",  # gitleaks:allow
    "signers/serial-not-rising.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/serial-not-rising.toml": "2d2fc2914562dc3eb0217ebf1468c1931d6da20a1f0d538975ba87491722e408",  # gitleaks:allow
    "signers/serial-not-rising.toml.sig": "a75db8f4ef8ad79cf46c9bf9658f177a77d75158b3fa1694719ff37f44dac430",  # gitleaks:allow
    "signers/too-large.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/too-large.toml": "c461732360e46f4e0d7d40784897bd7975bf35c751ba3f30c45c3cce83af8fd2",  # gitleaks:allow
    "signers/too-large.toml.sig": "4fd2c37a8a36f4fee14a856996fc5582774346025c1ee65922aca257255f1134",  # gitleaks:allow
    "signers/too-many-signers.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/too-many-signers.toml": "47053c6379ac787473f38c2862c78f716dff12a5f8dc3609c9401888cc33034f",  # gitleaks:allow
    "signers/too-many-signers.toml.sig": "0dc66952f3dae36389d9bee6b3e0f1d128eaf13a27338c92e8b58fe3340cd773",  # gitleaks:allow
    "signers/touch-only.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/touch-only.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/touch-only.toml.sig": "b079242d2bf073b4ddc97ee6aab092e046862b3c3f6d9b6a6975ee4b2d12a4bd",  # gitleaks:allow
    "signers/two-humans.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/two-humans.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/two-humans.toml.sig": "392054aedafccb057ac9c01ba8b7df4a70aef8ddd0f237a0890207684ca9a122",  # gitleaks:allow
    "signers/unknown-signer.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/unknown-signer.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/unknown-signer.toml.sig": "e114eb7e5c52cfadbbaf74f208ecdeed5ebd43c25e5ce5a7e33bad1641314161",  # gitleaks:allow
    "signers/whitespace-between-blocks.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/whitespace-between-blocks.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/whitespace-between-blocks.toml.sig": "bf009c779c3aa0b99c06e1b463f8bb6bdb21a40aa953ac16606bcc5f8215b85c",  # gitleaks:allow
    "signers/wrong-namespace.state.json": "b0b576520fc612f54bd2f8b96997a588d81392ce7bab93dc23c7fc3141b35030",  # gitleaks:allow
    "signers/wrong-namespace.toml": "f666839b7496abc44c6ac91ddebfdfbcd0e33ac89fe893e0b74a8c11388b5da5",  # gitleaks:allow
    "signers/wrong-namespace.toml.sig": "9b554c44cab309847e52204d9ba9e9a822dd0b0283039ccc33d2e67429649ee1",  # gitleaks:allow
}


def path(contract: str, name: str) -> Path:
    assert contract in NAMES, contract
    folder = CONTRACTS / contract
    if not folder.is_dir():
        return LOCAL / name
    p = folder / name
    want = PINNED.get(f"{contract}/{name}")
    assert want is not None, f"contracts/{contract}/{name} is not pinned in tests/vectors.py"
    got = hashlib.sha256(p.read_bytes()).hexdigest()
    assert got == want, f"contracts/{contract}/{name} changed: sha256 {got}, pinned {want}"
    return p
