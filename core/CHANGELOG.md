# Changelog

This is the library `house_capture`, which the skill can use.

The format is that of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.0] - 2026-12-24

### Added

- `around` picks the moments of a walk that together show the most around a photo, and leaves out those before something moved. The skill's new command `around` needs it.

## [0.3.0] - 2026-12-22

### Changed

- The skill's `walls` takes about half the time, because the points that lie near a wall are now picked in the library too. It keeps within the memory that is free.

## [0.2.0] - 2026-12-22

### Added

- First release. With it, the skill reads the point cloud of a walk about six times as fast, in less than half the memory. It is optional.

[unreleased]: https://github.com/R167/house-catalog/compare/core-0.4.0...HEAD
[0.4.0]: https://github.com/R167/house-catalog/compare/core-0.3.0...core-0.4.0
[0.3.0]: https://github.com/R167/house-catalog/compare/core-0.2.0...core-0.3.0
[0.2.0]: https://github.com/R167/house-catalog/releases/tag/core-0.2.0
