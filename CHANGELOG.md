# Changelog

This is the Home Assistant integration, House Catalog; the iPhone app has [its own changelog](app/CHANGELOG.md), and so has [the library](core/CHANGELOG.md).

The format is that of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.0] - 2026-12-21

### Added

- The catalog can turn on and off the lights and switches that you choose in the settings of House Catalog. The list is empty until you fill it, so nothing changes with the update.
- AI assistants may do the same only if you allow it, in the same place.

## [0.2.1] - 2026-12-21

### Fixed

- The catalog shows the version of House Catalog that you have now, not the one from the day you connected.

## [0.2.0] - 2026-12-21

### Changed

- Changes reach the catalog within about a second, over one connection that stays open. While nothing changes, nothing is sent. If no connection can be kept open, it sends as before and tries again later.
- What an admin changes in the catalog, such as pausing or connecting a device, arrives at once too.

## [0.1.2] - 2026-12-21

### Changed

- Approving in the browser can come straight back to a public address too, such as a name of your own. The catalog asks an admin once whether to save that address for the house.

## [0.1.1] - 2026-12-21

### Changed

- Approving in the browser comes straight back to your Home Assistant when you opened it at a local address. You no longer type the address.
- Lights, switches, fans, covers, valves and what a thermostat does are sent within 5 seconds of a change. Temperature, humidity and power stay on the one-minute report.

## [0.1.0] - 2026-12-21

### Added

- First version. It sends the devices of the Home Assistant rooms you choose, and their states, to a house catalog. The [README](custom_components/house_catalog/README.md) lists what is sent and what never is. It needs Home Assistant 2026.11 or later.

[unreleased]: https://github.com/R167/house-catalog/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/R167/house-catalog/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/R167/house-catalog/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/R167/house-catalog/compare/v0.1.2...v0.2.0
[0.1.2]: https://github.com/R167/house-catalog/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/R167/house-catalog/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/R167/house-catalog/releases/tag/v0.1.0
