# Room Capture

An iPhone app that records a room while you walk through it and talk. It saves photos, depth, video, the camera's path, a mesh of the surfaces and what you say, and ties each thing you point at to its exact place. Claude Code turns a capture into a measured model of the house and a list of what is in it.

It needs an iPhone Pro with LiDAR and iOS 26 or later.

Everything stays on the phone until you share a capture or tap Send. Send puts it in a house catalog: a server of your own, behind a login page that speaks the protocol of [R167/iap](https://github.com/R167/iap).

What a capture holds is described in `references/capture-format.md` of the skill `house-capture`, which also has the program that reads it. The field names are in `RoomCapture/Core/Format.swift`.

## Set up

You need a Mac with Xcode 27, Go, and Python 3.15.

    cp Config/Local.xcconfig.example Config/Local.xcconfig      # then fill it in; git ignores it
    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

`Config/Local.xcconfig` has the bundle ID, the team, the addresses of the login page and the catalog, and the phone's identifier. Without it the app builds for the simulator, with invented addresses.

The checks need the skill `house-capture`. They look for it in `../../.claude/skills/house-capture`; `HOUSE_CAPTURE` in the same file names another place.

## Build and test

| | |
|---|---|
| `./check.sh` | All that can be checked without a phone or simulator: the app's core against an invented room, the reader of the captures, and signing in and sending against stand-ins on this Mac. A few minutes. |
| `./fakes.sh` | The app in a simulator, with invented captures and the stand-ins. Ctrl-C ends it. |
| `./fakes.sh test` | The same, driven by the tests in `uitest/`. Screenshots are in `build/shots/send`. About half an hour. `./fakes.sh test testDelete` runs one. |

A simulator has no LiDAR, so recording itself is only tested on a phone.

## Install on your phone

    ./phone.sh          # build, sign, install over the cable or Wi-Fi
    ./phone.sh test     # also let the app take one photo, copy it here and read it
    ./pull.sh           # copy every capture off the phone

`pull.sh` puts captures in `captures/`, or where `CAPTURES` says. They are pictures of the inside of a house: git ignores them.

## What is where

| | |
|---|---|
| `RoomCapture/` | The app. `Core/` uses no camera and no screen, so it also compiles on the Mac for the tests. |
| `Config/` | Settings of the build. |
| `coretest/`, `sendtest/`, `uitest/` | Tests of the core, of signing in and sending, and of the screens. |
| `fakes/` | Stand-ins for the login page and the catalog, in Go. |
| `reader/` | The invented room that `check.sh` uses, and what the reader must find in it. |
| `mactools/` | `main.swift` writes a transcript on the Mac with the app's own transcriber; `walk.py` says how well a walk was recorded. |
| `icon/` | `make.py` draws the icon. |
