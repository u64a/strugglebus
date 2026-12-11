# StruggleBus for iPad

A Kotlin Multiplatform build: `shared/` holds the app's logic and Compose UI, and `iosApp/` is the SwiftUI shell
that hosts it (`ComposeUIViewController`), in the layout of JetBrains' Kotlin Multiplatform template: a checked-in
Xcode project whose "Compile Kotlin Framework" build phase runs `./gradlew :shared:embedAndSignAppleFrameworkForXcode`.
No CocoaPods.

## Building

**It can't be built on Windows.** The iOS targets need Xcode, so a Windows host builds and tests only the shared
module's JVM target:

```
cd app/ipad
./gradlew.bat :shared:jvmTest
```

**CI is the iOS build.** `.github/workflows/ipad.yml` runs on GitHub's macOS runner (`macos-15`, with Xcode pinned
by `xcode-select`) for every pull request and push to `main` that touches `app/ipad/**` or the workflow:

1. `./gradlew :shared:allTests`: the JVM tests and the `iosSimulatorArm64` tests (the pinned trust check, the
   Keychain store and `sha256`);
2. `xcodebuild build-for-testing` and `test-without-building` for an iPad simulator, with `CODE_SIGNING_ALLOWED=NO`;
3. the XCUITest that launches the app saves screenshots (portrait and landscape) to the `ipad-screenshots`
   artifact.

It has no secrets and never signs or uploads; that is the release workflow's job.

## The iOS layer (`shared/src/iosMain`)

- `DarwinPinnedClientFactory`: a Ktor `HttpClient(Darwin)` that trusts only the bus's CA, never the system roots
  (`SecTrustSetAnchorCertificates` with the CA alone and `SecTrustSetAnchorCertificatesOnly(true)`, under the
  default SSL policy for the bus's host name).
- `KeychainCredentialStore`: the enrolled session as generic-password items under the service
  `com.strugglebus.ipad`, `kSecAttrAccessibleWhenUnlockedThisDeviceOnly` (no iCloud sync, not in backups).
- The trust tests' certificates are test-only and have no key: `shared/src/iosTest/resources/make_test_certs.py`
  makes them.
