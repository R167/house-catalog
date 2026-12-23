# Room Capture

An iPhone app that records a room while you walk through it and talk. It saves photos, depth, video, the camera's path, a mesh of the surfaces and what you say, and ties each thing you point at to its exact place. Claude Code turns a capture into a measured model of the house and a list of what is in it.

It needs an iPhone Pro with LiDAR and iOS 26 or later.

Everything stays on the phone until you share a capture or tap Upload. Upload puts it in a house catalog: a server of your own, behind a login page that speaks the protocol of [R167/iap](https://github.com/R167/iap).

What a capture holds is described in [`references/capture-format.md`](../skill/references/capture-format.md) of the skill, which also has the program that reads it. The field names are in `RoomCapture/Core/Format.swift`.

## Set up

You need a Mac with Xcode 27, Go, and Python 3.15. All commands here run in this folder, `app/`.

    cp Config/Local.xcconfig.example Config/Local.xcconfig      # then fill it in; git ignores it
    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

`Config/Local.xcconfig` has the bundle ID, the team, the addresses of the login page and the catalog, and the phone's identifier. Without it the app builds for the simulator, with invented addresses.

The checks read captures with the skill in `../skill`; `HOUSE_CAPTURE` in the same file names another copy.

## Build and test

| | |
|---|---|
| `./check.sh quick` | For every change to the app: its core, and signing in, sending and deleting against stand-ins on this Mac. About half a minute. |
| `./check.sh` | The same, and the reader of the captures against what the app writes. Under a minute. Before a commit. |
| `./catalog-api.sh` | Copies the part of the catalog's API that the app uses to `fakes/openapi.json`. `./check.sh` says when the catalog has moved on from the copy. |
| `./check.sh screens` | The app in a simulator, driven by the tests in `uitest/`. About two minutes. After a change to a screen. |
| `./fakes.sh` | The app in a simulator, with invented captures and the stand-ins. Ctrl-C ends it. |
| `./fakes.sh test` | The same, driven by the tests in `uitest/`. Screenshots are in `build/shots/send`. `./fakes.sh test testWalk` runs one. |
| `./check.sh release` | Everything before a release: all of these, and `./publish.sh --dry-run`. It ends with the time it took, which has to stay under five minutes even from a clean checkout. |

`check.sh` skips a group of tests that has passed on the same files and tools before, and says so. `--all` runs them all.

A new case of sending or deleting goes in `sendtest/`, which takes milliseconds for it; a new screen goes into a path that a test in `uitest/` walks already.

A simulator has no LiDAR, so recording itself is only tested on a phone.

Leaving the app during an upload is tested by hand only, on a phone: upload a long walk, go to the Home Screen, wait for “Upload paused” (about half a minute), tap it, and see the upload go on.

## Install on your phone

    ./phone.sh          # build, sign, install over the cable or Wi-Fi
    ./phone.sh test     # also let the app take one photo, copy it here and read it
    ./pull.sh dev       # copy every capture off the phone; without "dev", those of the app from TestFlight

This installs **Room Capture Dev**, with a blue icon and the bundle ID `<yours>.dev`. It sits beside the app from TestFlight and shares nothing with it: it has its own captures, and you sign in to it once more. iOS may refuse `pull.sh` the files of the app from TestFlight. Its captures are in the catalog once sent, and in the Files app.

`pull.sh` puts captures in `captures/`, or where `CAPTURES` says. They are pictures of the inside of a house: git ignores them.

## Publish through TestFlight

    ./publish.sh --dry-run      # checks, builds and inspects; nothing leaves the Mac
    ./publish.sh                # the same, then uploads and tags the commit

It publishes what git has, so commit first. An upload needs entries under `## [Unreleased]` in [`CHANGELOG.md`](CHANGELOG.md), and after it you rename that section to the build. The upload uses the account that is signed in to Xcode, which cannot be read while the Mac's screen is locked. With `UPLOAD_KEY_PATH`, `UPLOAD_KEY_ID` and `UPLOAD_KEY_ISSUER` it uses an App Store Connect API key instead: see `Config/Local.xcconfig.example`. The app needs a record in App Store Connect before the first one. The app that we publish is `dev.r167.apps.roomcapture`; to publish your own, set another `APP_BUNDLE_ID` in `Config/Local.xcconfig`. The version is `MARKETING_VERSION` in `Config/App.xcconfig`. The build number is the day and which build of that day, such as `2026.1223.1`; `publish.sh` counts today's tags for it, so publish from a clone that has them (`git fetch --tags`). The tag is `app-`, the version and the build number, such as `app-1.0-2026.1223.1`. There is no GitHub release for the app: Home Assistant would take it for a version of the integration.

With `AFTER_UPLOAD` in `Config/Local.xcconfig`, `publish.sh` runs that command after a successful upload, for example to give the build to the testers. That command finds what is new in `NOTES`: the entries under Unreleased, unless you set `NOTES` yourself.

A Release build has none of what only serves tests: `--photo-test`, the stand-ins' addresses, `Staged.swift`. They are inside `#if DEBUG`, and `publish.sh` refuses a build that still has any.

A new build is an update: the captures and the sign-in stay. Deleting the app deletes the captures that are only on the phone; those that were sent are in the catalog.

The build names the login page and the catalog, as it cannot send without them. `publish.sh` refuses any other address, and anything of this Mac or phone.

What TestFlight sets:

- A build ends 90 days after its upload. The captures stay on the phone, and the next build opens them.
- Up to 100 internal testers. They are people with a role in the App Store Connect account, and get a build without a review.
- Up to 10,000 outside testers, by invitation or a public link. Apple reviews the first build for them.

### Encryption

`Info.plist` says `ITSAppUsesNonExemptEncryption` = `NO`. The app makes https connections with the system's URLSession, hashes with the system's CryptoKit, and keeps its sign-in in the system's Keychain. It has no encryption of its own. Apple asks for no documents when an app's encryption is "limited to that within the Apple operating system". With another kind, this answer has to change.

### Privacy

`RoomCapture/PrivacyInfo.xcprivacy` lists what leaves the phone when somebody taps Upload: photos and video, sound, the scan of the room, what was said and named, how much battery and time the dots of a walk took, and the account's email address. The catalog keeps all of it, so Apple counts it as collected. It also lists the two system features that need a reason: the app's own settings, and the free space. A new kind of data, or a new use of such a feature, has to be added there.

## What is where

| | |
|---|---|
| `RoomCapture/` | The app. `Core/` uses no camera and no screen, so it also compiles on the Mac for the tests. |
| `RoomCapture/Core/CaptureSettings.swift` | Every number of a recording and its upload that you may want to turn: quality, rates, sizes, limits. Each capture says with which it was made. |
| `Config/` | Settings of the build. |
| `coretest/`, `sendtest/`, `uitest/` | Tests of the core, of signing in, sending and deleting, and of the screens. |
| `RoomCapture/Staged.swift` | How the tests start the app in a simulator: as new, with invented captures, on a given screen. |
| `fakes/` | Stand-ins for the login page and the catalog, in Go. `openapi.json` is the catalog's own description of the calls that the app makes, and the tests fail when the app or the stand-in differs from it. |
| `reader/` | The invented room that `check.sh` uses, and what the reader must find in it. |
| `mactools/` | `main.swift` writes a transcript on the Mac with the app's own transcriber; `walk.py` says how well a walk was recorded. |
| `icon/` | `make.py` draws both icons. |
