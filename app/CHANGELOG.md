# Changelog

This is Room Capture, the iPhone app, listed by version and build. After build 218, builds are named by the day and which build of that day, such as `1.0 (2026.1223.1)`.

The format is that of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [1.0 (2026.1224.2)] - 2026-12-24

### Changed

- The Capture button is larger: it takes all the space of the buttons that were there before the walk.

### Fixed

- The camera's picture no longer zooms in and moves down when you start a walk.
- The camera screen shows the whole photo. Before, the photo also had a strip on the left and right that you couldn't see, widest during a walk.

## [1.0 (2026.1224.1)] - 2026-12-24

### Changed

- Help says how much two walks must overlap so that they can be joined: start in a room that another walk has too, and film two walls that meet there before you go through the door. It also says to keep an outdoor walk in one piece.

### Fixed

- In large rooms the dots of a walk stayed faint, whatever you did, and looked as if they had stopped. Now a dot also turns bright when you scan that spot for about a second from 6 feet or closer.
- Faint dots are easier to see, also on a white wall.
- When the dots go off because the iPhone is hot or storage is low, the screen says so, and that the walk is still being recorded. Before, they just stopped.

## [1.0 (2026.1223.3)] - 2026-12-23

### Added

- "Show a close-up after each photo", in Settings: for two seconds after you tap Capture or Take photo, see up close what was under the crosshair. If you can't read a label, take it again. Off at first.

### Fixed

- The crosshair is now exactly on the spot that the app measures. It was a little too low.
- When a capture was moved to another house in the catalog, Captures shows the house it is in now, and "Upload again" sends it there. If that house isn't shared with you, the app says so. Before, it said that the capture was deleted.

## [1.0 (2026.1223.2)] - 2026-12-23

### Added

- Hold the photo button to say what the photo shows. Start talking when the phone taps and the button turns red. The sound is recorded only while you hold it, for up to a minute, and a quick tap still takes a photo without sound.
- In Captures, a photo shows what you said, and you can add or change a note until it is uploaded.
- A new Settings screen, in Help:
  - Default house: where your captures go. The upload screen shows the house, and you can choose another one there for just those uploads.
  - "Upload on Wi-Fi only": uploads wait for Wi-Fi and then continue. Off at first.
  - "Show a map after each walk": when you tap Stop, see the walls, the floor and your path, then keep going or finish. Off at first.
  - Photo size (8 or 12 MP) and video size (small, standard or large), with the space that each takes. Until you choose, both stay as they were.
  - Units: the distance on the camera screen in feet and inches or in meters. At first it is what your iPhone's region uses.
- A hint to point at a wall or floor nearby, when nothing near was scanned for a few seconds.
- Help says how to split a house into several walks, and when to let your iPhone cool down.

### Changed

- A capture keeps the house that was chosen when you tapped Upload, also after an error or a restart. Every upload shows its house.
- A new house no longer clears your choice. If your default house is no longer shared with you, the app says so and asks.
- A walk on a hot iPhone keeps its video and depth to the end, with fewer pictures a second. Before, the video stopped after a minute and the app took photos by itself instead.
- The camera screen is drawn 30 times a second instead of 60, so that the iPhone warms up more slowly.

## [1.0 (2026.1223.1)] - 2026-12-23

### Added

- While you walk, dots appear on what is scanned. A bright dot means that spot is done; a faint one means go closer or look longer.
- The bar at the top says Recording with the time, or Paused.
- A hint appears when you turn too fast or when it is too dark.
- A walk saves how much battery and time the dots took.

### Changed

- The build number is now the day and which build of that day, such as 2026.1223.1.

## [1.0 (218)] - 2026-12-23

### Added

- A walk saves the compass readings, as a hint for which way things face. The app never asks for your location.
- A capture says with which settings it was made (format 1.4).
- Help says to go close to a label with small print, and to open closets and look behind open doors.

### Changed

- Photos are saved as HEIC at 8 MP, where they were JPEG at 12 MP, and take less space.
- The video of a walk has 15 pictures a second instead of 10, and takes more space for it.

## [1.0 (33)] - 2026-12-21

### Added

- When the only thing missing is that you let the app in to the catalog, a button opens the page where you do that.

## [1.0 (31)] - 2026-12-21

### Fixed

- If no house is shared with you, the app says so, not that the iPhone has no access.
- A very long name no longer makes the catalog refuse an upload.
- When the catalog refuses something, the app says what was wrong.

## [1.0 (30)] - 2026-12-21

### Fixed

- Tapping Upload right after stopping an upload no longer leaves the captures waiting in the queue.

## [1.0 (28)] - 2026-12-21

### Added

- A welcome screen says what the app does before iOS asks for the camera and the microphone. You can open it again from Help.
- The message about the microphone has a Cancel button.

### Changed

- Plainer wording on every screen. Send is now called Upload.

### Removed

- The app is no longer offered on Apple Vision Pro, because it needs an iPhone's LiDAR.

### Fixed

- In the background, the camera stops unless a walk is being recorded.
- If you may only view a house, you are told so when you upload.
- When iOS refuses to let an upload go on in the background, the app asks again the next time.
- When a photo comes without a usable camera position, the picture from the video at that moment is saved instead.

## [1.0 (10)] - 2026-12-16

### Added

- First build. Walk through a room and talk: the app saves photos, depth, video, the path of the camera, a mesh of the surfaces and what you say.
- Tap Capture, or press a volume button, to save a photo of a thing and its exact place. You can also take a single photo without a walk.
- Share a capture, or send it to your house catalog after signing in.

[unreleased]: https://github.com/R167/house-catalog/compare/app-1.0-2026.1224.2...HEAD
[1.0 (2026.1224.2)]: https://github.com/R167/house-catalog/compare/app-1.0-2026.1224.1...app-1.0-2026.1224.2
[1.0 (2026.1224.1)]: https://github.com/R167/house-catalog/compare/app-1.0-2026.1223.3...app-1.0-2026.1224.1
[1.0 (2026.1223.3)]: https://github.com/R167/house-catalog/compare/app-1.0-2026.1223.2...app-1.0-2026.1223.3
[1.0 (2026.1223.2)]: https://github.com/R167/house-catalog/compare/app-1.0-2026.1223.1...app-1.0-2026.1223.2
[1.0 (2026.1223.1)]: https://github.com/R167/house-catalog/compare/app-1.0-218...app-1.0-2026.1223.1
[1.0 (218)]: https://github.com/R167/house-catalog/compare/app-1.0-33...app-1.0-218
[1.0 (33)]: https://github.com/R167/house-catalog/compare/app-1.0-31...app-1.0-33
[1.0 (31)]: https://github.com/R167/house-catalog/compare/app-1.0-30...app-1.0-31
[1.0 (30)]: https://github.com/R167/house-catalog/compare/app-1.0-28...app-1.0-30
[1.0 (28)]: https://github.com/R167/house-catalog/compare/app-1.0-10...app-1.0-28
[1.0 (10)]: https://github.com/R167/house-catalog/releases/tag/app-1.0-10
