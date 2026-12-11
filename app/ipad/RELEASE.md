# Releasing the iPad app to TestFlight

The iPad app is built, signed and uploaded by `.github/workflows/ipad-release.yml` on GitHub's macOS runner.
Nobody needs a Mac. Apple signs the app with a **cloud-managed** Apple Distribution certificate that Apple keeps
itself, so no certificate or signing key is exported or stored anywhere. The one secret is an App Store Connect API
key, which lives in the GitHub environment `ios-release` and only the release job can read it.

Builds go to **TestFlight, internal testing only**: no external group, no public link, no App Review.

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
3. **The `ios-release` environment.** In GitHub, `u64a/strugglebus`, Settings, Environments, New environment,
   `ios-release`:
   - **Required reviewers:** you;
   - **Deployment branches and tags:** selected branches and tags only: the branch `main` and the tag pattern
     `ipad/v*`;
   - **Environment secrets:**
     - `ASC_KEY_ID`: the Key ID;
     - `ASC_ISSUER_ID`: the Issuer ID;
     - `ASC_KEY_P8`: the whole contents of the `.p8` file, including the `BEGIN` and `END` lines.

   Then delete the downloaded `.p8` from your device.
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

3. The tests run first (the shared module's `:shared:allTests`, and the app's tests on the iPad simulator).
4. GitHub then asks you to approve the `ios-release` deployment. Approve it in **GitHub Mobile** (Notifications, or
   the run's "Review deployments").
5. The release job archives the app, Apple signs it, and it is uploaded to App Store Connect. The run's summary
   shows the version, the build number (the workflow's run number) and the archive's SHA-256.

To re-run a release, use Actions, iPad release, Run workflow, and choose the tag under "Use workflow from". The
workflow refuses anything that isn't an `ipad/v*` tag on a commit on `main`.

## Where the build appears

In **TestFlight**, for internal testers only. Apple processes the upload first, usually within minutes; then the
TestFlight app on the iPad offers it and installs updates automatically.

**Each build expires after 90 days.** Release at least once a quarter; the weekly release round covers that.
