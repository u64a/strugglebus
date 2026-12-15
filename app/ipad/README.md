# StruggleBus iPad: the shared Kotlin Multiplatform build

`app/ipad/` is the iPad app's own Gradle build (B-144, design: `design/B-144-ipad-app.md` in the notes
repository). Its module `shared` (package `com.strugglebus.shared`) is the app's brain: everything that talks to
the bus and decides what to show. It is ported from the Android app with the same behaviour, and it is tested on
Windows (JVM).

**This build is separate from the Android build until January.** Nothing here is included from
`app/settings.gradle.kts`, and the Android app (`app/app/`) does not use this module yet. It moves onto it in
January. Until then, a fix to the protocol or the screens' logic is made in both places.

## What's in `shared`

| Targets | `jvm()` (tests on Windows), `iosArm64()`, `iosSimulatorArm64()` (framework `Shared`, static) |
|---|---|
| `commonMain` | wire models and contracts, the enrolment parser, the SSE stream and reconnect policy, the screens' logic, the palettes, and `MobileApi` |
| `jvmMain` | `actual fun sha256` (`java.security.MessageDigest`) |
| `iosMain` | `actual fun sha256` (CommonCrypto), `KeychainCredentialStore`, `KeychainGrantStore`, `FileHumansCacheStore` (B-153b), `DarwinPinnedClientFactory` and `MainViewController` (below); the QR scanner (B-144-3) |

- **`MobileApi`** is built on a Ktor `HttpClient` that the platform makes, through `PinnedClientFactory`: it trusts
  only the CA the device enrolled with. The bus's host is worked out once, at enrolment (`enrollment/BusEndpoint`), from Ktor's
  `Url`: lower case, no trailing dot. It is kept as `StoredSession.host`, beside the endpoint; the pinned client is
  made for it and every request URL is built from it (`network/BusUrl`), never re-parsed. An endpoint is refused at
  enrolment unless every reader gives that same host.
  It covers:
  - enrolment;
  - status;
  - the SSE stream with `Last-Event-ID`;
  - snapshot, history, search, channels and agents;
  - hosts status;
  - bus status (`api/mobile/admin/bus-status`, read as the Windows App reads it);
  - the operator grant;
  - posting in #humans.

  The bearer header and the error mapping (401 with `WWW-Authenticate`, 429 with `Retry-After`) are Android's.
  Spec: `app/docs/MOBILE_API.md`.
- **Enrolment payload versions 1 and 2 (B-130).** Version 2 adds `bus_ips`, a list of IP literals (IPv4 dotted
  quad or IPv6 text form; no names, ports, brackets or zones), checked by this module's own strict parser
  (`enrollment/IpLiteral`, no JDK code). The field is required in version 2, but only its valid literals are kept
  (at most 4, no repeats) and the rest are dropped, so a version 2 payload may leave none; version 1 may not carry
  `bus_ips`. The IPs are kept as `StoredSession.busIps` (empty for version 1); the Keychain store keeps them in a
  `bus-ips` item, and a session saved before that item existed loads with none. `MobileApi.statusReport` reads
  the authenticated status answer's optional `bus_ips` by the same rule (null when there is no list; the status
  read itself never fails on it) so a later change can replace the saved IPs with it, whole.

  **The iPad doesn't connect by those IPs yet.** Android (B-130b) falls back to them when the bus's name won't
  resolve by giving OkHttp its own `Dns`. Ktor's Darwin engine has no such hook: the name is resolved inside
  `NSURLSession`, so a fallback that keeps the TLS name, `Host` and certificate check on the bus's name needs its
  own design. That is January's work; until then the iPad stores the IPs and connects by name only.
- **Interfaces the platform implements:** `CredentialStore` (the device credential and the enrolled CA DER),
  `GrantStore` (the operator grant: device ID and secret, as Android keeps it) and `PinnedClientFactory`. The clock
  is `kotlin.time.Clock`.
- **The JVM-only APIs Android uses are replaced by multiplatform ones (no JDK code is copied):**
  - Moshi becomes `json/WireJson` (a port of Moshi's `JsonReader`): unknown fields are refused wherever Android
    refuses them; its number parsing is `json/WireNumbers`, on Kotlin's own `toLongOrNull` and `toDoubleOrNull`;
  - `java.time` becomes `kotlin.time.Instant` and `Duration`, and kotlinx-datetime for RFC 1123 `Retry-After`;
  - `String.format` and the date display formats become `ui/DisplayFormat` (kotlinx-datetime formats);
  - `java.util.Base64` becomes `kotlin.io.encoding.Base64`, decoding strictly;
  - `java.net.URI` becomes Ktor's `Url`, with the enrolment rules in `enrollment/BusEndpoint`;
  - OkHttp's `HttpUrl` becomes `network/BusUrl`;
  - `text/Utf8` is this project's own UTF-8 encoder and decoder, written from the Unicode standard.

  The `jvmTest` source set checks the JSON and URL code against the real Moshi, OkHttp and `java.net.URI`, and
  Android's time rules against `java.time` (as test references only). The code ported from Moshi and OkHttp is
  listed, with its licence, in `THIRD_PARTY_NOTICES.md`.
- **Malformed input** (truncated, nested past 256, very long strings, huge or odd numbers, lone surrogates,
  repeated keys, trailing data) ends in the reader's own exceptions, as Moshi's on Android: `JsonDataException`,
  or an `IOException` (`JsonEncodingException`, `EOFException`); the enrolment parser adds its own
  `IllegalArgumentException` refusals (`json/MalformedInputTest`). A repeated field is refused, as Moshi refuses
  it; in a map, a repeated key is refused unless its first value was null, when the last wins, as in Moshi.

### Where the port can't be exactly Android

- **Where the replacement libraries differ from the JDK** (the enrolment *rules* are Android's; the tests keep them):
  - the endpoint is stored canonical: lower case, no trailing dot, no trailing `/`, no `:443`. Android kept the
    raw text less a trailing `/`;
  - IPv6 literals, IDN or other non-ASCII hosts, `%` encodings, `_`, labels over 63 characters and non-canonical
    IPv4 (`127.1`, `010.0.2.2`, `0x7f.0.0.1`, a single integer) are refused ("Endpoint host is not supported."), as
    is an empty or odd port; some of these Android accepted;
  - a backslash, a space or another non-URI character in the endpoint is refused as "not a valid HTTPS URL";
  - `ca_der` must be strict base64: padded, with zero pad bits. `java.util.Base64` accepts it unpadded;
  - timestamps (`expires_at`, the wire's, the hosts' reports) are read by `kotlin.time.Instant.parse`, which may
    accept or refuse a few ISO 8601 forms that `OffsetDateTime` and `java.time.Instant` treat differently;
  - `Retry-After` as an HTTP date is read by kotlinx-datetime's RFC 1123 format;
  - time arithmetic at the far ends of `Instant`'s range clamps instead of throwing;
  - quoted numbers with a Java type suffix (`"1d"`, `"1f"`), hex floats, `NaN`, `Infinity` and non-ASCII digits
    are refused; Moshi accepts some of these through `Double.parseDouble`;
  - `%.1f` rounds the binary value half up (`0.15` shows `0.1`, Android `0.2`), and `-0.0` shows `0.0`.
- **The month names in activity times** are a parameter, UK English by default. Android takes them from the
  phone's locale.
- **Gone with OkHttp:**
  - OkHttp's "Response has no body" path does not exist in Ktor;
  - calls are not moved to `Dispatchers.IO`, because Ktor's engine does its own I/O.
- **The owner's password for the operator grant** is taken as a `CharArray`. It is written straight into the
  request body, and both are filled with zeros once the request is done.

## #humans kept on the iPad (from 1.0.5)

Humans keeps the last 3 to 30 days of #humans (Settings; default 30) in Application Support, so it can be read
offline. Nothing else is kept, and the file is excluded from backups. It's cleared on sign-out and re-enrolment. iOS
Data Protection rests on the device **passcode**, so **an iPad used for StruggleBus should have a passcode** (with
Face ID or Touch ID as you like).


## Running the tests

On Windows, from `app/ipad`:

```
.\gradlew.bat :shared:jvmTest
.\gradlew.bat :shared:compileKotlinMetadata
```

The tests read the shared contract fixtures from the repository's `contracts/` folder (host status, themes, bus
status). The iOS targets compile only on a Mac: see "Building the iOS app" below.

## Building the iOS app

**It can't be built on Windows.** The iOS targets and the app need Xcode, and nobody has a Mac, so GitHub's macOS
runner is the only place the iOS code compiles.

`iosApp/` is the SwiftUI shell that hosts the shared module's Compose UI (`ComposeUIViewController`), in the layout
of JetBrains' Kotlin Multiplatform template: a checked-in Xcode project whose "Compile Kotlin Framework" build phase
runs `./gradlew :shared:embedAndSignAppleFrameworkForXcode`. No CocoaPods. iPad only, iPadOS 17 or later, bundle id
`com.strugglebus.ipad`, and no team id committed: release signing is the release workflow's.

**CI is the iOS build.** `.github/workflows/ipad.yml` runs on `macos-15`, with Xcode pinned by `xcode-select`, for
every pull request and push to `main` that touches `app/ipad/**` or the workflow:

1. `./gradlew :shared:allTests`: the JVM tests, and the `iosSimulatorArm64` tests (the pinned trust check, the
   Keychain stores and `sha256`) on a booted iPad simulator, because the Keychain and trust evaluation need its
   securityd and trustd (`-Pstrugglebus.iosTestDevice=<udid>`). The test executable carries test-only simulated
   entitlements (`shared/src/iosTest/simulator-test.entitlements`) so the simulator's Keychain accepts it;
2. `xcodebuild build-for-testing` and `test-without-building` for an iPad simulator, with `CODE_SIGNING_ALLOWED=NO`;
3. an XCUITest that launches the app against a fake bus and photographs every screen, in light and dark,
   portrait and landscape, to the `ipad-screenshots` artifact (see "The fake bus for the UI tests" below), with
   a photograph of the simulator's home screen showing the app's icon;
4. a second job that archives the app for devices in Release, unsigned, as the release workflow does, and checks
   what App Store Connect validates: `Assets.car` with the `AppIcon`, the 152x152 iPad icon file, `CFBundleIconName`
   and `PrivacyInfo.xcprivacy`. It also looks for Apple's required-reason APIs in the binary (`nm` and `strings`)
   and fails if one is used that the privacy manifest gives no reason for; its job summary lists what it found.

The app icon is `iosApp/iosApp/Assets.xcassets/AppIcon.appiconset/AppIcon.png`, a single 1024x1024 image with no
alpha channel, drawn by `iosApp/tools/make_icon.py` (Pillow, version in the script) in the default dark theme's
colours. To change it, edit the script, run it and commit the PNG.

It has no secrets and no environment, and never signs or uploads. Dependency verification covers the macOS-only
artifacts too (Compose desktop and Skiko for macOS, which the Mac resolves and Windows doesn't): when a version
changes, the Mac's entries have to be collected on the runner.

### The iOS layer (`shared/src/iosMain`)

- `DarwinPinnedClientFactory`: a Ktor `HttpClient(Darwin)` that trusts only the bus's CA, never the system roots
  (`SecTrustSetAnchorCertificates` with the CA alone and `SecTrustSetAnchorCertificatesOnly(true)`, under the
  default SSL policy for the `host` it's given, `StoredSession.host`). A challenge for any other host, or any
  other kind of challenge, is cancelled.
- `KeychainCredentialStore` and `KeychainGrantStore`: the enrolled session and the operator grant as
  generic-password items under the service `com.strugglebus.ipad` (separate accounts),
  `kSecAttrAccessibleWhenUnlockedThisDeviceOnly` (no iCloud sync, not in backups). Signing out clears them.
- `FileHumansCacheStore`: the #humans cache (B-153b), one JSON file, `Application Support/StruggleBus/humans-history.json`,
  written atomically with `NSFileProtectionCompleteUntilFirstUserAuthentication`, the file and its folder marked
  `NSURLIsExcludedFromBackupKey`. It holds only #humans messages (sequence, author, kind, body, reply, time), keyed to
  the bus's endpoint and this device's ID; never a credential or grant.
- The trust tests' certificates are test-only and no key for them exists:
  `shared/src/iosTest/resources/make_test_certs.py` makes them.

## Versions and dependency verification

Every plugin and library is pinned to an exact version in `gradle/libs.versions.toml`. Gradle checks every
artifact against `gradle/verification-metadata.xml` (sha256). After changing a dependency, regenerate the file and
review its diff:

```
.\gradlew.bat --write-verification-metadata sha256 :shared:jvmTest :shared:compileKotlinMetadata
```

## The screens (`shared/src/commonMain/.../ui/`, B-144-3)

Compose Multiplatform, with a navigation rail (Monitor, Humans, Hosts, Status, Settings; the app opens on Monitor)
and a list beside its detail wherever there is a list. The rail's icons are line drawings in `SidebarIcons.kt`, with
no icon font. The rail, the Monitor's agent rows and the Settings theme cards follow the Windows App's styles; the
sizes taken from it are named in `theme/Metrics.kt`. Each screen's state lives in a view model (`AppModel`, `EnrolModel`, `StatusModel`,
`HumansModel`, `HostsModel`, `MonitorModel`) tested in `commonTest`; the screens only draw it. They reach the bus
through `BusGateway`, which `MobileBusGateway` implements on `MobileApi`.

- **Enrol:** scan the QR (`QrScanner`: AVFoundation on iOS, `iosMain/.../ui/QrScanner.ios.kt`) or paste the payload.
- **Monitor:** the feed across every channel, beside every agent (active, then idle, then offline; the box narrows
  the list, which shows at most 50).
- **Humans:** a chat: oldest at the top, pinned to the newest unless scrolled up ("New messages ↓"), the operator's
  bubbles on the right, agents' on the left grouped by run (`ChatLogic`), day separators, a quote above replies.
  Long-press a bubble to Copy (the raw body) or Reply: Reply links the message and leaves the composer empty, with
  the message above it as plain text (`ChatLogic.plainPreview`, as in the list of conversations). Your own bubbles
  offer Quote instead, which puts a quote in the draft. Replying is v1's only write. The first reply asks for the
  owner's password once for the operator grant,
  which `KeychainGrantStore` keeps (`WhenUnlockedThisDeviceOnly`); the password is never stored or logged.
  #humans is read on its own for the last 3, 7, 14 or 30 days (Settings; 30 by default), not only from the live feed
  (`HumansHistory`, B-153b): `GET /api/mobile/snapshot?channel=humans` paged back with `before`, 200 a page, at most
  2,000 messages, merged with the live feed by sequence. It is kept in `FileHumansCacheStore` and shown at once on
  opening, offline too, with "As of 14:05 · not connected" (or "· not updated") over the chat while it is not live.
  Later reads stop where the cache begins; a longer period reads further back, a shorter one trims the cache at
  once. A cache for another bus or enrolment, or one that doesn't read, is deleted. Signing out, an ended
  credential and enrolling again delete it.
- **Hosts:** read-only, like the Windows App's Hosts page: the list (state pill, workers bar, memory, release; hosts
  not reporting or with a problem first, or sorted by state, workers or name) and the detail: WORKERS first (the
  worker's name or slot, engine · model, how long, and how tasks ended), then the last 12 hours drawn as Windows does (busy workers, CPU
  and memory in use, from `GET /api/mobile/hosts/{agent_id}/status/history`, read for the shown host only, since its
  last sample), then ENGINES, MACHINE, RELEASE and FACTS (two columns in landscape). All read again every half
  minute. Pause, resume, drain, update, tokens and sign-ins stay on Windows, behind the owner's hardware key; which
  task a worker runs, and when it started, are the operator's, which the bus does not give a device.
- **Markdown** (Humans bubbles and expanded Monitor rows): `MarkdownLogic`, a port of the Windows app's subset
  (bold, italics, code, fences, headings 1 to 3, lists, quotes, tables, `@mentions`). No HTML or images and nothing
  is fetched; only `https:` links are tappable (`openLink`, plain `UIApplication.openURL`). Unparsed text stays as written.
- **Settings:** theme (light, dark, the App's palettes; text colours are raised to 4.5:1), how many days of #humans
  to keep (`NSUserDefaults` `humans.keepDays`), sign out, app version.

Screenshots of every screen, light and dark, landscape and portrait, are in `docs/screenshots/`
(`<light|dark>-<NN>-<screen>[-<orientation>].png`), from the UI tests' `ipad-screenshots` artifact.

### The fake bus for the UI tests

The XCUITest photographs every screen against a fake bus: `shared/src/fakeBus/`, a `MobileApi` on a Ktor
`MockEngine`. It is compiled into the framework only when the Gradle property `strugglebusFakeBus=true` is set,
which CI sets for its Debug `build-for-testing` step alone, and the build refuses that property for any Release
configuration. Without it, `iosRealBus/` supplies a switch that always answers "no fake bus". With it, the app uses
the fake only when launched with `-StruggleBusFakeBus`, which only `iosAppUITests` passes. The tests also pass
`-StruggleBusTheme DARK` or `LIGHT`, which the fake build alone reads, to set the theme mode for each run, and
`-StruggleBusOffline` for an iPad already enrolled with #humans cached two hours ago and no bus to reach
(`<light|dark>-09-humans-offline-landscape`).
