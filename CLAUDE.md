# Room Capture

Read [README.md](README.md) first: what the app is, how to build, test and install it.

## Before you commit

- `./check.sh` must pass. After a change to a screen, to signing in or to sending, also `./fakes.sh test`.
- `xcodebuild`, `swiftc`, `simctl` and `devicectl` do not work in a sandbox.
- `check.sh` and `fakes.sh` use the ports 18443 and 18480, so run one at a time.
- `PHONE="iPhone 17e" ./fakes.sh` uses a simulator of its own. Shut it down when you are done.

## Rules

- **This repository is public** (github.com/R167/room-capture, MIT). Anybody can read every file, picture, commit message, branch and tag that is pushed, and a later commit does not take anything back. Pushing is for the owner to ask for.
- **Nothing personal goes in git.** No captures or photos, no names, emails or street addresses, no real houses or rooms of theirs, no real server names, network addresses, team or phone identifiers, and no links to a session. They belong in `Config/Local.xcconfig` or outside the repository. Invented data uses the year 2030 and `example.com`. The bundle ID of the published app, `dev.r167.apps.roomcapture`, may be named. Before a commit, read `git diff --cached` for them, pictures too.
- **Debug is Room Capture Dev, Release is the app itself.** The bundle ID, name and icon follow from the configuration (`Config/App.xcconfig`). Never put a Debug build on a phone under the bundle ID of the app from TestFlight.
- **The bundle ID and the login page's address must not change for an installed app.** A new bundle ID is a new app, without the captures. Another login address, or another Keychain name (`KeychainStore.service`), signs the person out.
- **A capture on the phone may be the only one.** Nothing deletes one without a tap, and `Finalizer` must be able to run again after the app was stopped at any point.
- **Who can see a credential:** the rules are at the top of `Core/IAP.swift`. Never print or log one.
- **A new field in the files** goes in `Core/Format.swift`, in `references/capture-format.md` of the skill `house-capture`, and in that skill's `checked.py`, which gives the reader no field that it does not name. Raise `formatMinor`.
- **Anything that only serves tests goes inside `#if DEBUG`.** `./publish.sh --dry-run` refuses a Release build that has any of it.
- **Data that newly leaves the phone, or a system feature that needs a reason,** goes in `PrivacyInfo.xcprivacy`.
- Installing on the phone, and publishing, are for the owner to ask for.
- Commits end with `Co-Authored-By` only, without a link to a session.
