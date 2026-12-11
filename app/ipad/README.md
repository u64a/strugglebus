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
| `iosMain` | `actual fun sha256` (CommonCrypto), `KeychainCredentialStore`, `DarwinPinnedClientFactory` and `MainViewController` (below); the QR scanner and `KeychainGrantStore` (B-144-3) |

- **`MobileApi`** is built on a Ktor `HttpClient` that the platform makes, through `PinnedClientFactory`: it trusts
  only the CA the device enrolled with. The bus's host always comes from the enrolment (`StoredSession.endpoint`).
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
- **Interfaces the platform implements:** `CredentialStore` (the device credential and the enrolled CA DER),
  `GrantStore` (the operator grant: device ID and secret, as Android keeps it) and `PinnedClientFactory`. The clock
  is `kotlin.time.Clock`.
- **The JVM-only APIs Android uses are replaced by common code that behaves the same:**
  - Moshi becomes `json/WireJson`: unknown fields are refused wherever Android refuses them;
  - `java.time` and `String.format` become `time/JavaTime` and `time/JavaFormat`;
  - `java.util.Base64` and `java.net.URI` become `enrollment/JavaBase64` and `enrollment/JavaUri`;
  - OkHttp's `HttpUrl` becomes `network/BusUrl`.

  The `jvmTest` source set checks each one against the real library.

### Where the port can't be exactly Android

- **The month names in activity times** are a parameter, UK English by default. Android takes them from the
  phone's locale.
- **`%.1f` (hosts' load figures):** on iOS, the digits come from Kotlin/Native's `Double.toString`, which can
  differ from the JDK's in rare last-digit cases.
- **Gone with OkHttp:**
  - OkHttp's "Response has no body" path does not exist in Ktor;
  - calls are not moved to `Dispatchers.IO`, because Ktor's engine does its own I/O.
- **The owner's password for the operator grant** is taken as a `CharArray`. It is written straight into the
  request body, and both are filled with zeros once the request is done.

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
   Keychain store and `sha256`) on a booted iPad simulator, because the Keychain and trust evaluation need its
   securityd and trustd (`-Pstrugglebus.iosTestDevice=<udid>`);
2. `xcodebuild build-for-testing` and `test-without-building` for an iPad simulator, with `CODE_SIGNING_ALLOWED=NO`;
3. an XCUITest that launches the app against a fake bus and photographs every screen, in light and dark,
   portrait and landscape, to the `ipad-screenshots` artifact (see "The fake bus for the UI tests" below).

It has no secrets and no environment, and never signs or uploads.

### The iOS layer (`shared/src/iosMain`)

- `DarwinPinnedClientFactory`: a Ktor `HttpClient(Darwin)` that trusts only the bus's CA, never the system roots
  (`SecTrustSetAnchorCertificates` with the CA alone and `SecTrustSetAnchorCertificatesOnly(true)`, under the
  default SSL policy for the bus's host name). Any other challenge is cancelled.
- `KeychainCredentialStore`: the enrolled session as generic-password items under the service
  `com.strugglebus.ipad`, `kSecAttrAccessibleWhenUnlockedThisDeviceOnly` (no iCloud sync, not in backups).
  `clear()` removes every item under the service.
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

Compose Multiplatform, with a navigation rail (Status, Humans, Hosts, Activity, Settings) and a list beside its
detail wherever there is a list. Each screen's state lives in a view model (`AppModel`, `EnrolModel`, `StatusModel`,
`HumansModel`, `HostsModel`, `ActivityModel`) tested in `commonTest`; the screens only draw it. They reach the bus
through `BusGateway`, which `MobileBusGateway` implements on `MobileApi`.

- **Enrol:** scan the QR (`QrScanner`: AVFoundation on iOS, `iosMain/.../ui/QrScanner.ios.kt`) or paste the payload.
- **Humans:** replying is v1's only write. The first reply asks for the owner's password once for the operator grant,
  which `KeychainGrantStore` keeps (`WhenUnlockedThisDeviceOnly`); the password is never stored or logged.
- **Settings:** theme (light, dark, the App's palettes; text colours are raised to 4.5:1), sign out, app version.

### The fake bus for the UI tests

The XCUITest photographs every screen against a fake bus: `shared/src/fakeBus/`, a `MobileApi` on a Ktor
`MockEngine`. It is compiled into the framework only when the Gradle property `strugglebusFakeBus=true` is set,
which CI sets for its Debug `build-for-testing` step alone, and the build refuses that property for any Release
configuration. Without it, `iosRealBus/` supplies a switch that always answers "no fake bus". With it, the app uses
the fake only when launched with `-StruggleBusFakeBus`, which only `iosAppUITests` passes. The tests also pass
`-StruggleBusTheme DARK` or `LIGHT`, which the fake build alone reads, to set the theme mode for each run.
