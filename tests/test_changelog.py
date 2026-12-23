"""One version's section of a changelog."""

from scripts.changelog import section

TEXT = """## [Unreleased]

### Added

## [1.0 (2)] - 2030-01-02

### Fixed

- A thing.

[unreleased]: https://example.com
"""


def test_section() -> None:
    """A section ends before the links, and one with headings only, or none at all, is empty."""
    assert section(TEXT, "1.0 (2)") == "### Fixed\n\n- A thing."
    assert section(TEXT, "Unreleased") == ""
    assert section(TEXT, "1.0 (1)") == ""
