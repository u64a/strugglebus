# Releasing the iPad app to TestFlight

The iPad app is built, signed and uploaded by `.github/workflows/ipad-release.yml` on GitHub's macOS runner.
Nobody needs a Mac. Apple signs the app with a **cloud-managed** Apple Distribution certificate that Apple keeps
itself, so no certificate or signing key is exported or stored anywhere. The one secret is an App Store Connect API
key, which lives in the GitHub environment `ios-release`. Only the release job can read it, and that job runs no
code from this repository: it checks the archive the build job made, then runs only Apple's `xcodebuild` (export,
cloud signing and upload) and the workflow's own shell.

Builds go to **TestFlight, internal testing only**: no external group, no public link, no App Review.

## Agents

**No agent ever pushes an `ipad/v*` tag or approves an `ios-release` deployment, by the API or otherwise. Both are
Chris's alone, done by hand. u64-security reports every `ios-release` deployment, so one Chris didn't start shows
up.** Every agent's `gh` runs as Chris's account, so a GitHub setting can't tell an agent from Chris. This rule,
Chris's approval of each run, and u64-security's report are what hold the line.

## Chris's one-time steps, in order

You need to be a member of the Apple Developer Program first. Never send a key's contents to anyone, an agent
included: you paste it into GitHub yourself.

1. **The app record.** In App Store Connect, Apps, add a new iOS app:
   - bundle ID `com.strugglebus.ipad` (register it under Certificates, Identifiers & Profiles, Identifiers, if
     App Store Connect doesn't offer it);
   - any name and SKU you like.
2. **The API key.** In App Store Connect, Users and Access, Integrations, App Store Connect API:
   - if this is the first key, request access to the API first (Account Holder only);
   - under **Team Keys** (not an individual key: individual keys can't use the provisioning endpoints that
     automatic signing needs), click Generate API Key;
   - name it, for example, `github-ios-release`;
   - **Access: Admin.** That's the least role Apple's documentation allows for cloud-managed signing with a team
     key (see "Why Admin" below);
   - download the `.p8` (it can be downloaded only once), and note the **Key ID** and the **Issuer ID** shown on
     the page.
3. **The release tags and the `ios-release` environment.** Both in GitHub, `u64a/strugglebus`, Settings.
   1. **Rules, Rulesets, "Release tags cannot be moved or deleted":** under Target tags, Add target, Include by
      pattern, add `ipad/v*`. It then covers `windows/v*`, `bus/v*` and `ipad/v*`. Keep its rules ("Restrict
      updates" and "Restrict deletions") and its empty bypass list as they are. Save.
   2. **Environments, New environment, `ios-release`:**
      - **Required reviewers:** you. Leave "Prevent self-review" off, since you are also the one who tags;
      - **Deployment branches and tags:** "Selected branches and tags", then Add deployment branch or tag rule,
        Ref type **Tag**, pattern `ipad/v*`. **Only that one rule: not `main`, no branches.**
      - **Environment secrets:**
        - `ASC_KEY_ID`: the Key ID;
        - `ASC_ISSUER_ID`: the Issuer ID;
        - `ASC_KEY_P8`: the whole contents of the `.p8` file, including the `BEGIN` and `END` lines.

      Then delete the downloaded `.p8` from your device.

   Tell u64-security when these are in place: it reads them back.
4. **The team id.** In GitHub, Settings, Secrets and variables, Actions, **Variables** (not Secrets), add the
   repository variable `APPLE_TEAM_ID`: your 10-character Team ID, from the Apple Developer site's Membership
   details. It isn't secret.
5. **On the iPad:** install TestFlight. In App Store Connect, TestFlight, add yourself to an internal testing group
   for the app, then accept the invite on the iPad.

### Why Admin

Apple documents the cloud-managed Apple Distribution permission like this (App Store Connect API, `UserRole`):

> Permission to submit requests for apps and software that is then signed by a cloud-managed Apple Distribution
> certificate. App Store Connect automatically creates a certificate if one doesn't exist. The system grants this
> permission by default to Account Holder and Admin roles. Account Holder, Admin, and App Manager roles may grant
> access to this permission to other users with App Manager or Developer roles. This permission requires that the
> user has access to Certificates, Identifiers & Profiles.

That extra grant is made to a *user*. A team key has only the role you pick when you generate it, and it can't be
edited afterwards ("Once you generate an API key, you can't edit its name or access level", App Store Connect
Help, App Store Connect API). Admin is the role that has the permission by default, so **the key is Admin**, which
can also manage users and the whole account. That's why only the release job can read it, why you approve every
run, and why you revoke it and generate a new one after the trip (u64-security, strugglebus-work 40736).

If Apple's Generate API Key page offers a lesser role (Developer or App Manager) with cloud-managed distribution
certificate access, pick that instead, and tell bus-dev and u64-security.

## Cutting a release

1. Make sure the commit you want is on `main`.
2. Tag it and push the tag. The version is the tag's number, one to three parts:

   ```
   git tag ipad/v1.0.0 <commit on main>
   git push origin ipad/v1.0.0
   ```

3. The run has three jobs:
   - **test:** the shared module's `:shared:allTests` (JVM and the iPad simulator). The app's UI tests don't run
     here: they need the UI tests' fake bus built into the app, which the release workflow never does. They ran
     on the same commit in `.github/workflows/ipad.yml` when it reached `main`;
   - **build:** builds the app into an **unsigned** archive, refuses it if the app's binary contains the fake
     bus, and records its SHA-256. Neither of these two jobs can read the key;
   - **release:** the only job in `ios-release`, and the only one that can read the key. It builds nothing.
4. GitHub then asks you to approve the `ios-release` deployment, in **GitHub Mobile** (Notifications, or the run's
   "Review deployments"). **Before you approve, open the run and check its commit** (the short SHA beside the tag
   at the top of the run) **is the one you tagged on `main`.** If it isn't, reject it.
5. The release job checks the archive is the one the build job made and that no symlink in it leads outside it,
   all before it writes the key. Then Apple signs it, and it is uploaded to App
   Store Connect. The run's summary shows the version, the build number and the archive's SHA-256.

**The build number** is `<run number>.<run attempt>`, for example `42.1`, and the version is the tag's number. App
Store Connect refuses a build number it has already seen, so a re-run (attempt 2 gives `42.2`) or a new run never
collides with an earlier upload.

To re-run a release, use the run's "Re-run all jobs" (a new attempt and so a new build number), or Actions, iPad
release, Run workflow, choosing the tag under "Use workflow from". "Re-run failed jobs" re-runs only the release
job with the build job's old archive and build number. That's fine if the upload never happened, but App Store
Connect refuses it if the upload did. The workflow refuses anything that isn't an `ipad/v*` tag on a commit on
`main`.

## Where the build appears

In **TestFlight**, for internal testers only. Apple processes the upload first, usually within minutes; then the
TestFlight app on the iPad offers it and installs updates automatically.

**Each build expires after 90 days.** Release at least once a quarter; the weekly release round covers that.
