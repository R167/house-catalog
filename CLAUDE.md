# House Catalog

[README.md](README.md) says what is in each folder. Each part has its own documentation: [app](app/README.md), [skill](skill/SKILL.md), [library](core/README.md), [integration](custom_components/house_catalog/README.md).

**Before you write a test, or code that waits, starts a thread or a process, read [REVIEW.md](REVIEW.md).** Every change is reviewed against it.

## This repository is public

- Anybody can read every file, picture, commit message, branch and tag that is pushed, and a later commit does not take anything back. Pushing is for the owner to ask for.
- **Nothing personal goes in git.** No captures or photos, no names, emails or street addresses, no real houses or rooms, no record codes of a real catalog, no coordinates, no private server names or network addresses, no team or phone identifiers, and no links to a session. Invented data uses the year 2030 and `example.com`. Before a commit, read `git diff --cached` for them, pictures too.
- These may be named: the app's bundle ID `dev.r167.apps.roomcapture`, `house-ingest.ext.r167.dev`, and the catalog's public command key in `const.py`.
- Commits end with `Co-Authored-By` only, without a link to a session.

## Releases and tags

- **A change that users notice adds a line under `## [Unreleased]` in the same commit**: [CHANGELOG.md](CHANGELOG.md) for the integration, [app/CHANGELOG.md](app/CHANGELOG.md), [core/CHANGELOG.md](core/CHANGELOG.md). The format is [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). A release renames that section to the version and the day.
- The notes of a GitHub release are its changelog section: `python3 scripts/changelog.py core/CHANGELOG.md 0.3.0`.
- **A normal GitHub release is for the integration only.** Home Assistant takes the newest release of this repository as the integration's version, whatever it is for. A release for anything else would be offered to every house as an update.
- The integration: tag and release title are both `v0.3.0`, with the `v`; the number is `version` in its `manifest.json`.
- The app: tag `app-1.0-2026.1223.1`, version and build number (the day, and which build of that day). `app/publish.sh` makes it. No release.
- The library: tag `core-X.Y.Z`, the version in `core/crates/Cargo.toml`, with its wheels in a **pre-release**: `gh release create core-X.Y.Z --prerelease --latest=false`. HACS does not offer a pre-release unless somebody switched them on. The files are those of a green Core run on that commit, and the macOS wheel has passed its tests on a Mac (`core/README.md`).
- The skill has no version and no changelog: Claude Code goes by the commit.

## Workflows

Each part has its own workflow in `.github/workflows/`, with `paths` for that part only. Linux runners only. The app has none, because it needs a Mac: run `app/check.sh`.

## The integration

- `custom_components/`, `hacs.json` and `README.md` have to stay at the top: the Marketplace looks for them there, and shows the README to whoever installs it.
- Tests: `.venv/bin/pytest`, see its README. The files in `protocol/` are copies of the catalog's; never edit them here.
- The domain `house_catalog` must not change: a house that has it installed would lose its connection and settings.

## The app

Run these in `app/`.

- While you work: `./check.sh quick`, about half a minute. Before a commit `./check.sh` must pass, under a minute.
- After a change to a screen, to `iPhone.swift` or to what iOS asks: `./check.sh screens`, about two minutes. Before a release: `./check.sh release`. One test: `./fakes.sh test testWalk`.
- `check.sh` runs only what a change can affect. A group of tests that passed on the same files and tools is skipped, also when it passed in another worktree; each line says why a group runs. `--all` runs everything. `affects` in `passed.sh` says which files belong to which group: when a test begins to read another file, say so there. A file that it does not name makes every group run. `./fakes.sh test` and `./sendtest.sh` always run, and do not count as a pass.
- **Five minutes is the ceiling for all of it**, `./check.sh release --all` from a clean checkout with the simulator off; the usual run is far below. It ends with its time and the slowest screen tests. A new test that would break the budget replaces another or is merged into one; the budget is not raised. What the app decides (sending, pausing, retrying, deleting) is tested in `sendtest/`, not on a screen. No fixed sleeps, no big files.
- **The catalog's API is `fakes/openapi.json`**, copied by `./catalog-api.sh`, never edited by hand. A new call goes in `CALLS` there and in `fakes/catalog.go`. When `./check.sh` says that the catalog has moved on, make the copy again, then fix the stand-in and the app until `./sendtest.sh` passes.
- `xcodebuild`, `swiftc`, `simctl` and `devicectl` do not work in a sandbox.
- `PHONE="iPhone 17e" ./fakes.sh` uses a simulator of its own. Shut it down when you are done.

Rules:

- **Debug is Room Capture Dev, Release is the app itself.** The bundle ID, name and icon follow from the configuration (`Config/App.xcconfig`). Never put a Debug build on a phone under the bundle ID of the app from TestFlight.
- **The bundle ID and the login page's address must not change for an installed app.** A new bundle ID is a new app, without the captures. Another login address, or another Keychain name (`KeychainStore.service`), signs the person out.
- **A capture on the phone may be the only one.** Nothing deletes one without a tap, and `Finalizer` must be able to run again after the app was stopped at any point. The tests that guard this: `sendtest/sender.swift`, where every scenario ends by comparing the captures on the phone file by file, and `coretest` for a recording that is killed. A new way to delete or to stop needs a scenario there.
- **Who can see a credential:** the rules are at the top of `Core/IAP.swift`. Never print or log one.
- **A new field in the files** goes in `Core/Format.swift`, in `skill/references/capture-format.md`, and in `skill/scripts/capture/checked.py`, which gives the reader no field that it does not name. Raise `formatMinor`.
- **Anything that only serves tests goes inside `#if DEBUG`.** `./publish.sh --dry-run` refuses a Release build that has any of it.
- **Data that newly leaves the phone, or a system feature that needs a reason,** goes in `PrivacyInfo.xcprivacy`.
- Installing on the phone, and publishing, are for the owner to ask for.
