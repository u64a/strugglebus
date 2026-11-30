# Releasing the Android app

StruggleBus Monitor for Android is released to the Google Play Store's **internal testing**
track. A release takes three steps: push a tag, run one script, upload one file. You need no
Java installation, no Android SDK and no Google login on your PC beyond the Play Console in a
browser.

## The upload key

Google Play only accepts a bundle signed with the app's **upload key**. This is not the key the
app is finally signed with on people's phones: Google keeps that one (Play App Signing). The
upload key only proves to Google that a bundle came from you.

- The keystore file is `%USERPROFILE%\.android\struggleapp-upload.jks`, and the key in it is
  called `struggleapp-upload`. The signing script looks there unless you tell it otherwise.
- It is protected by a password you chose when you made it. Nothing in this repository ever
  holds, asks for or stores that password; `jarsigner` asks for it when it signs.
- **Never** put the keystore, or its password, in this repository, in a chat or on the bus.

### Back it up somewhere that survives a rebuild

**The upload key has been lost once already.** The PC the app was last released from was
rebuilt, the keystore was only on that PC, and it went with it. A new key had to be made and
registered with Google before the app could be released again.

So keep a copy of `struggleapp-upload.jks` **off this PC**, somewhere a rebuild or a dead disk
cannot reach: a password manager that stores files, an encrypted USB stick kept elsewhere, or
both. Keep its password in your password manager. Check the backup opens after you make it.
Without the file **and** its password, you cannot release until Google resets the key, which
takes days (see the last section).

### Making a key (only if there is none)

You need `keytool`, which comes with the same JDK zip as `jarsigner` (see
[Java, without installing anything](#java-without-installing-anything)):

```powershell
& "C:\Users\<you>\jdk-17\<folder>\bin\keytool.exe" -genkeypair -v -keystore "$HOME\.android\struggleapp-upload.jks" -alias struggleapp-upload -keyalg RSA -keysize 4096 -validity 10000
```

It asks for a password and your name. Then back the file up (above), and register it with Google
as the new upload key (last section).

## Releasing, in three steps

### Before you start

- The version to release is `versionName` in `app/app/build.gradle.kts` (for example `1.9`), and
  `versionCode` beside it is one more than the last release's. Both are changed by a normal pull
  request, merged to `main`.
- `gh` (GitHub CLI) is installed and signed in: `gh auth status` says so.
- A JDK 17 folder from Microsoft or Adoptium is unpacked somewhere (see
  [Java, without installing anything](#java-without-installing-anything)).

### 1. Tag the release

On an up-to-date `main`:

```powershell
git switch main
git pull
git tag android/v1.9
git push origin android/v1.9
```

The tag must be `android/v` followed by exactly the `versionName`, on a commit on `main`. Pushing
it starts the **Android release** workflow on GitHub. It checks the tag, checks the Gradle wrapper
is one Gradle published, runs the tests and builds an **unsigned** bundle, which it keeps for 14
days with its SHA-256 beside it. It also has GitHub sign an **attestation** of the bundle: a
statement, which only a workflow run on GitHub can get signed, that this workflow built this exact
file from this tag and commit. It publishes nothing and holds no secrets. If the tag is wrong, the workflow fails and says why: delete the tag
(`git push origin :refs/tags/android/v1.9`, then `git tag -d android/v1.9`), fix the cause and tag
again.

### 2. Sign it

From the repository folder, in PowerShell 7:

```powershell
pwsh app\release-signed.ps1 -Version 1.9 -Jdk "C:\Users\<you>\jdk-17\<folder>"
```

Give `-Jdk` as a **full path**, to the JDK folder that has `bin` inside it. Without `-Jdk` the
script uses the first `jarsigner` on your PATH and says which file that is; the check below
applies to it just the same.

The script:

1. checks `jarsigner.exe` and `keytool.exe` are **signed by Microsoft Corporation** (Microsoft
   Build of OpenJDK) **or the Eclipse Foundation** (Temurin, from Adoptium), with a signature
   Windows says is valid, and refuses to run them otherwise, naming the signer it found.
   `jarsigner` is given your keystore password, so it must be the real one;
2. checks the tag is a commit on `main`;
3. finds the workflow run for the tag `android/v1.9` (by the tag, never just the latest run),
   waits for it if it is still going, and stops if it did not pass;
4. downloads the unsigned bundle with your `gh` login and checks its SHA-256 matches the one the
   build recorded. That shows the download is not damaged;
5. checks GitHub's **attestation** with `gh attestation verify`: the bundle must have been built
   by `.github/workflows/android-release.yml` in `u64a/strugglebus`, on GitHub's own runners,
   from the tag's commit. That shows who built it. If there is no attestation, or it names another
   workflow, repository, tag, commit or file, the script stops and **signs nothing**;
6. signs it with `jarsigner` (`SHA256withRSA`, `SHA-256`) using your upload key. **`jarsigner`
   asks for the keystore password in the console; what you type is not shown.** The script never
   takes a password in any other way;
7. checks the signature (`jarsigner -verify`), prints the **SHA-256 fingerprint** of the
   certificate it is signed with, and says where the signed file is:
   `%USERPROFILE%\StruggleBus-releases\strugglebus-android-1.9.aab`.

Options: `-Keystore <file>` and `-Alias <name>` if your key is elsewhere or named differently;
`-OutDir <folder>` for somewhere else to write the signed file; `-BundleDir <folder>` to use a
bundle you have already downloaded (with its `.sha256`) instead of downloading it again. The
tag, `main` and the attestation are checked the same way with `-BundleDir`.

A warning from `jarsigner` that the certificate is **self-signed**, or that the signature has
**no timestamp**, is normal for an upload key. Google checks the certificate itself.

### 3. Upload it

1. In the [Play Console](https://play.google.com/console), open **StruggleBus Monitor**.
2. On the **App integrity** page, under **App signing**, find the **Upload key certificate**. Its
   **SHA-256 certificate fingerprint** must be exactly the one the script printed. If it is not,
   stop: you signed with a different key, and Google will refuse the file.
3. Go to **Internal testing**, **Create new release**, and add the signed `.aab` file.
4. Paste the release notes from `app/docs/store-assets/release-notes-en-US.txt`.
5. Save, review, and roll out to internal testing.

Nothing is uploaded to Google except by you, in the browser, in this step.

## Java, without installing anything

The script needs `jarsigner` (and `keytool`, beside it), which come with any JDK 17. No installer
and no administrator rights are needed:

1. Download a JDK 17 **zip** for Windows x64, from either
   [Microsoft](https://learn.microsoft.com/java/openjdk/download) (OpenJDK 17) or
   [Adoptium](https://adoptium.net/temurin/releases/?version=17&os=windows) (Temurin 17, JDK).
2. Unpack it to a folder of your own, for example `%USERPROFILE%\jdk-17`.
3. Give the script the folder that has `bin` inside it with `-Jdk`, as a full path, for example
   `-Jdk "C:\Users\<you>\jdk-17\jdk-17.0.13+11"`.

Only these two are accepted. The script checks the Windows signature of `jarsigner.exe` and
`keytool.exe` before it runs them, and refuses any other publisher, an Oracle JDK too. Temurin's
files are signed by the **Eclipse Foundation**, which runs Adoptium.

The script never downloads a JDK by itself. If it finds no `jarsigner`, it says this.

## What the build is checked with

- **The Gradle wrapper.** `app/gradle/wrapper/gradle-wrapper.properties` holds the SHA-256 of
  the Gradle 8.13 download (`distributionSha256Sum`), as Gradle publishes it at
  <https://gradle.org/release-checksums/> and beside the download itself
  (`https://services.gradle.org/distributions/gradle-8.13-bin.zip.sha256`). Gradle refuses a
  download that does not match. When Gradle is upgraded, change both lines together. The release
  workflow also checks the wrapper jar itself (`gradle/actions/wrapper-validation`) before it runs
  anything.
- **The workflow's actions** are pinned to full commit hashes, with the version beside each.
- **The workflow's permissions** are read-only, except that the job building the bundle may have
  its attestation signed (`id-token: write`, `attestations: write`). It can change nothing in the
  repository and publish nothing.

## If the upload key is lost again

The app itself is safe: Google holds the key it is signed with on phones. Only the upload key
has to be replaced.

1. Make a new upload key ([Making a key](#making-a-key-only-if-there-is-none)) and back it up.
2. Export its certificate:
   `keytool -export -rfc -keystore "$HOME\.android\struggleapp-upload.jks" -alias struggleapp-upload -file upload_certificate.pem`
3. In the Play Console, on the app's **App integrity** page, under **App signing**, choose
   **Request upload key reset**, give the reason (lost), and upload `upload_certificate.pem`.
4. Google tells the account owner by email when the new key is accepted (usually a few days).
   Until then, bundles signed with the new key are refused.

`upload_certificate.pem` holds no secret; it can be deleted afterwards.

## The other way: building on the PC

If a PC has JDK 17 and the Android SDK, it can build and sign the bundle itself, without the
workflow. Create `app\keystore.properties` (Git ignores it; never commit it):

```properties
storeFile=C:\\Users\\YOUR_USER\\.android\\struggleapp-upload.jks
storePassword=<upload-keystore-password>
keyAlias=struggleapp-upload
keyPassword=<upload-key-password>
```

Then, in `app\`:

```powershell
.\gradlew.bat :app:bundleRelease
```

The signed bundle is `app\app\build\outputs\bundle\release\app-release.aab`. This route keeps the
passwords in a file on disk, so delete `keystore.properties` when you are done. Without that file,
`bundleRelease` refuses to run. The only exception is `-PunsignedRelease=true`, which the release
workflow uses to build the unsigned bundle; never upload a bundle built that way without signing it.
