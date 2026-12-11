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
| `iosMain` | not in this build's first PR: the iOS `actual`s (`sha256` via CommonCrypto, Keychain stores, the pinned Darwin client) are B-144-2's |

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

  The `jvmTest` source set checks each one against the real library. The code ported from Moshi and OkHttp is
  listed, with its licence, in `THIRD_PARTY_NOTICES.md`.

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
status). The iOS targets compile only on a Mac. B-144-2's macOS CI builds them.

## Versions and dependency verification

Every plugin and library is pinned to an exact version in `gradle/libs.versions.toml`. Gradle checks every
artifact against `gradle/verification-metadata.xml` (sha256). After changing a dependency, regenerate the file and
review its diff:

```
.\gradlew.bat --write-verification-metadata sha256 :shared:jvmTest :shared:compileKotlinMetadata
```
