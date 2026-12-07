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
    "signers/32-signers.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/32-signers.toml": "75412ed720ce2e4e858e63694fa162cb14ff4748f55595dbee29f64ed08abb48",  # gitleaks:allow
    "signers/32-signers.toml.sig": "9260fce34c6546707b6cde99e037d9506b3948d7b59eafd33f80775e7c7738d3",  # gitleaks:allow
    "signers/at-64kb.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/at-64kb.toml": "0ca6ec7f1350af39491dba04ac206d3b05b3b94d6b0838fffd862681d98c4b2f",  # gitleaks:allow
    "signers/at-64kb.toml.sig": "cb9587b4751e68e97c9d1451e90c6555d59ec19cdf7b00b8d06c1d8f435fb3f6",  # gitleaks:allow
    "signers/bad-human-name.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/bad-human-name.toml": "ab66c6ba29fd090f7bf67a839517b7997c14d241caf623dd72ae84c412d416f9",  # gitleaks:allow
    "signers/bad-human-name.toml.sig": "a0e41d27dc1c1e21170009a91bc4ca756c855d059085771a61ba4c5cca0e2da9",  # gitleaks:allow
    "signers/bad-namespace.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/bad-namespace.toml": "679ee73d16bb990d33b0845315e7a3ad93dc48a9136e48e50be976564833626e",  # gitleaks:allow
    "signers/bad-namespace.toml.sig": "79c57e38c7c90d29ddf301f4859f3784b28bf0651d9c2ea74e08ae6a46c9d083",  # gitleaks:allow
    "signers/below-floor-fleet.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/below-floor-fleet.toml": "4f7c17feaece1e06052c54427f153ccf25bc7251aeebf93edc79dbd4ecd08542",  # gitleaks:allow
    "signers/below-floor-fleet.toml.sig": "3b4b5b48f8737b992f49108505b4fe93573b8559ac834d84109da2f03d3259e9",  # gitleaks:allow
    "signers/below-floor-host-command.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/below-floor-host-command.toml": "d3bd9cd95cfc503a48f9327cb338e0d86dacb69161cd645440e0a1a3b2abe78a",  # gitleaks:allow
    "signers/below-floor-host-command.toml.sig": "58c4c8d895bfbceb85af9f92900f374202e572e9bb5f266b1884d5e45a866c3f",  # gitleaks:allow
    "signers/below-floor-signers.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/below-floor-signers.toml": "c1413894c34c8fb888cf31707580d3e3b088e43c352633b12eb529550c7de578",  # gitleaks:allow
    "signers/below-floor-signers.toml.sig": "3011fcecdcb1c87e6f4e98810f8126eacd204c371eaf83b518fe59a9da96fb6a",  # gitleaks:allow
    "signers/cancel-by-removed-key.state.json": "23591733e45eb09487503d3ba5eb97baa5b2c0b70f55cff2ba55f1c04721a317",  # gitleaks:allow
    "signers/cancel-by-removed-key.toml": "b2e06226d04fbde1b0825c2d89c2d971f0defc4d0e661559bd58292137c90d02",  # gitleaks:allow
    "signers/cancel-by-removed-key.toml.sig": "563b7c09b29adcce1d30fe2a81ea8546cc5d9f29b77bd00e14dc0b50b4ad83dd",  # gitleaks:allow
    "signers/cancel-by-surviving-key.state.json": "a4d150ce3fa60598796e0eb016726ff561ba312c38919939a801e7aa3aec0aa9",  # gitleaks:allow
    "signers/cancel-by-surviving-key.toml": "f037336d4ca7771814c9b808913dbfa84a9d0b2430de66e544822a0a7eeb957e",  # gitleaks:allow
    "signers/cancel-by-surviving-key.toml.sig": "80e23dcaf6d7028dc7166e0a98cfbae9a102454dba61455462b8da430a4f3e9f",  # gitleaks:allow
    "signers/cancel-nothing-pending.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/cancel-nothing-pending.toml": "f037336d4ca7771814c9b808913dbfa84a9d0b2430de66e544822a0a7eeb957e",  # gitleaks:allow
    "signers/cancel-nothing-pending.toml.sig": "80e23dcaf6d7028dc7166e0a98cfbae9a102454dba61455462b8da430a4f3e9f",  # gitleaks:allow
    "signers/cancel-wrong-sha256.state.json": "a4d150ce3fa60598796e0eb016726ff561ba312c38919939a801e7aa3aec0aa9",  # gitleaks:allow
    "signers/cancel-wrong-sha256.toml": "b2e06226d04fbde1b0825c2d89c2d971f0defc4d0e661559bd58292137c90d02",  # gitleaks:allow
    "signers/cancel-wrong-sha256.toml.sig": "563b7c09b29adcce1d30fe2a81ea8546cc5d9f29b77bd00e14dc0b50b4ad83dd",  # gitleaks:allow
    "signers/changed-byte.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/changed-byte.toml": "f1753846fd74162ff57d206954b743aa3d2c8558d319d11ce671fff3a50c7cca",  # gitleaks:allow
    "signers/changed-byte.toml.sig": "f3c3079a2dc249be839e3431874b41fdfeca06394c68390d7099b406605c2a41",  # gitleaks:allow
    "signers/contested-one-human.state.json": "a8ffe533133566a8294b3a91a699ea0f1f0543298d09c99bd81306039dfbb91c",  # gitleaks:allow
    "signers/contested-one-human.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/contested-one-human.toml.sig": "e63a7d6bed393ef0f0e55e5ac72a42fb232b158aaec9adebe222b645fa580639",  # gitleaks:allow
    "signers/contested-two-humans.state.json": "a8ffe533133566a8294b3a91a699ea0f1f0543298d09c99bd81306039dfbb91c",  # gitleaks:allow
    "signers/contested-two-humans.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/contested-two-humans.toml.sig": "f3c3079a2dc249be839e3431874b41fdfeca06394c68390d7099b406605c2a41",  # gitleaks:allow
    "signers/cooled-key-signs.state.json": "83f17002634f26a936877dbdaf5decdc2889bc01fc87f27582967b1e03c9dee2",  # gitleaks:allow
    "signers/cooled-key-signs.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/cooled-key-signs.toml.sig": "8b205449e0cb1c4284351a74e1880817b0d1fbb9deba3a67dc0e18e8e57cf995",  # gitleaks:allow
    "signers/cooling-key-alone.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/cooling-key-alone.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/cooling-key-alone.toml.sig": "74fde574121bed7af7e6c32d438c7449fff790a9113f10449e7ff147aff2bb4c",  # gitleaks:allow
    "signers/cooling-key-signs.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/cooling-key-signs.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/cooling-key-signs.toml.sig": "8b205449e0cb1c4284351a74e1880817b0d1fbb9deba3a67dc0e18e8e57cf995",  # gitleaks:allow
    "signers/duplicate-human.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/duplicate-human.toml": "45223966d1fc57a5b1706b38f1ab96fbba2e773ea5258a85f79fd587213d8894",  # gitleaks:allow
    "signers/duplicate-human.toml.sig": "0b8c1b51ff35850cd1513d4449abad148d4b665144d1e3b9970139f09a1efeed",  # gitleaks:allow
    "signers/duplicate-serial.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/duplicate-serial.toml": "968202f15ac3e470e0a3a141bc2146ecf185f5c9970b06c52d4f08215522e201",  # gitleaks:allow
    "signers/duplicate-serial.toml.sig": "b0cf7bc1d66b6904090bcb53a52b5c310d70ea55e2f310599cc7d97da11b2076",  # gitleaks:allow
    "signers/expected.json": "0469d5bb997d07373d7429df2d6aa0d596777286159b4887a567461871fd47c3",  # gitleaks:allow
    "signers/key-listed-twice.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/key-listed-twice.toml": "6d7400c8a47c8c17bc14983715cb5ac05b307eee8d700136a051bc5681c60e02",  # gitleaks:allow
    "signers/key-listed-twice.toml.sig": "685333b4f7eb2e082e6cb3cf1a94da0d16bb8c83f784bf16cd6bc613aa57dd05",  # gitleaks:allow
    "signers/key-two-humans.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/key-two-humans.toml": "287a27da4c44cad4153ba1f290d91ad36dd71696923ec8b5dbd744b5fb917f61",  # gitleaks:allow
    "signers/key-two-humans.toml.sig": "28ffcc975fdc7e67fe4dc99152f3fac73c4898c18d10cdec2a554e66e35682ff",  # gitleaks:allow
    "signers/not-sk-ed25519-mislabelled.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/not-sk-ed25519-mislabelled.toml": "969f68ade27e50ab5f602e4cc8695f62dc58a80fb94bb88ee40b33e3d7a899e2",  # gitleaks:allow
    "signers/not-sk-ed25519-mislabelled.toml.sig": "909739d07f5e4309c343f5cf2d3fcc9fbceb550e2abc77f2b318fdcd697bb0d6",  # gitleaks:allow
    "signers/not-sk-ed25519.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/not-sk-ed25519.toml": "6468a786e9e5061c29d37ad6f38a8ff76d43687c742e67b9deaaa5bfb7eade11",  # gitleaks:allow
    "signers/not-sk-ed25519.toml.sig": "33dfedd464ca04aea3fd1ade669069f76705daf84fdc3cabb797eaf37950d3e4",  # gitleaks:allow
    "signers/one-human-two-keys.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/one-human-two-keys.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/one-human-two-keys.toml.sig": "21d7435241fdf34ba835647f2483bdc6627857371e5e9198e18ffb784bc5035b",  # gitleaks:allow
    "signers/one-human.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/one-human.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/one-human.toml.sig": "e63a7d6bed393ef0f0e55e5ac72a42fb232b158aaec9adebe222b645fa580639",  # gitleaks:allow
    "signers/pending-due.state.json": "841f8afaa58445e845791d0debf48d5505f73b93393ad7a3957dd5fdb8c43e0f",  # gitleaks:allow
    "signers/pending-due.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/pending-due.toml.sig": "e63a7d6bed393ef0f0e55e5ac72a42fb232b158aaec9adebe222b645fa580639",  # gitleaks:allow
    "signers/pending-not-due.state.json": "a4d150ce3fa60598796e0eb016726ff561ba312c38919939a801e7aa3aec0aa9",  # gitleaks:allow
    "signers/pending-not-due.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/pending-not-due.toml.sig": "e63a7d6bed393ef0f0e55e5ac72a42fb232b158aaec9adebe222b645fa580639",  # gitleaks:allow
    "signers/pending-second-human.state.json": "a4d150ce3fa60598796e0eb016726ff561ba312c38919939a801e7aa3aec0aa9",  # gitleaks:allow
    "signers/pending-second-human.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/pending-second-human.toml.sig": "f3c3079a2dc249be839e3431874b41fdfeca06394c68390d7099b406605c2a41",  # gitleaks:allow
    "signers/relabelled-key.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/relabelled-key.toml": "bc80421fe5c7dea905075a4e5a30784160d7d60ab45de61b9ab08c8b0829ec9a",  # gitleaks:allow
    "signers/relabelled-key.toml.sig": "4733fd0d639f856736ebdc0922f60e2cc1b9fbe71acde13eb3393bc3be836566",  # gitleaks:allow
    "signers/release-namespace.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/release-namespace.toml": "55c50004e40b67e57b3a3ce4a66f956a31262648463c5b5625fa4608c23e8d98",  # gitleaks:allow
    "signers/release-namespace.toml.sig": "616b4e8fa1741295e8d60baf129a2e20933a90562f6d31d12a63b624d5133e41",  # gitleaks:allow
    "signers/release-principal.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/release-principal.toml": "79074c5cf1b5d1c299aa65a09abc647c082f38e76cbe11e5fe44b72e71c473ba",  # gitleaks:allow
    "signers/release-principal.toml.sig": "a147cc3f43150932379bb0351a5b8a715f05a034c6bb11c3ec9df921cc2b8172",  # gitleaks:allow
    "signers/serial-not-rising.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/serial-not-rising.toml": "e83f6f1d476b356f3e3c7c3007f3ae7324b89aae75bf2d56d79180df6f4ca2d8",  # gitleaks:allow
    "signers/serial-not-rising.toml.sig": "77799a121e3ecef1cc042b0824a2fe79682b5dfa68b5e46cef710ed34b3cd710",  # gitleaks:allow
    "signers/too-large.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/too-large.toml": "0f48239a0ac9ca28fbd55476dfa290b4ce165d3d41ca67e02f765a8287a48d0e",  # gitleaks:allow
    "signers/too-large.toml.sig": "976c533524e70366f69122c2544cb02e9cc646a86db946b914664ac0200f5014",  # gitleaks:allow
    "signers/too-many-signers.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/too-many-signers.toml": "4a1a0410af14327c3f8f0b5377da24165bd468034cf4d9cebf637f768f1b96c6",  # gitleaks:allow
    "signers/too-many-signers.toml.sig": "d9735c589e0e852ab297f372190189afb56b41ce54de55529b9561377150dbe3",  # gitleaks:allow
    "signers/touch-only.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/touch-only.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/touch-only.toml.sig": "b327fe9064c4a2dd3a893ba30f9c9615144490dd5a0102a1c4fd69f92211c5b3",  # gitleaks:allow
    "signers/two-humans.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/two-humans.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/two-humans.toml.sig": "f3c3079a2dc249be839e3431874b41fdfeca06394c68390d7099b406605c2a41",  # gitleaks:allow
    "signers/unknown-signer.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/unknown-signer.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/unknown-signer.toml.sig": "49075d777e359d4f0542b2b4dd5d5cbdb2db7ec6843b17d060921c81af9cdaf7",  # gitleaks:allow
    "signers/wrong-namespace.state.json": "7c27afb9670522bd5413f357247fde1e2fa0ee1fb8728c1f443737084abf017f",  # gitleaks:allow
    "signers/wrong-namespace.toml": "3ac3cecfd72e436027d3e6e1140e355a00ff072b13ed66e9a37f1cd59dadfc7d",  # gitleaks:allow
    "signers/wrong-namespace.toml.sig": "94665d8dc24103174f5df8776707ee0d4391929b0c37c0834fb8215909123723",  # gitleaks:allow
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
