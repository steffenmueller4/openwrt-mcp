#!/usr/bin/env python3
"""Print the version CHANGELOG.md releases, or nothing if it is already tagged.

Usage: release_version.py [<changelog>]

The topmost version heading (`## [X.Y.Z]`, below `## [Unreleased]`) is compared
with the `vX.Y.Z` tags of the local git repository, so the caller has to fetch
the tags first. A version without a tag is a new release: it must be higher than
every existing one and bump the major version when its section has a
`### Breaking` heading (below 1.0.0 the minor version is enough). pyproject.toml
next to the changelog must name the same version. Exits 1 when it breaks one of
these rules.

Only the version goes to stdout; everything meant for a person goes to stderr.
"""

import pathlib
import re
import subprocess
import sys
import tomllib

UNRELEASED = "## [Unreleased]"
BREAKING = "### Breaking"
NUMBER = r"(0|[1-9][0-9]*)"
SEMVER = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"

Version = tuple[int, int, int]


class ReleaseError(Exception):
    """The changelog does not describe a valid release."""


def format_version(version: Version) -> str:
    """Render (1, 2, 3) as "1.2.3"."""
    return ".".join(str(part) for part in version)


def newest_section(changelog: str) -> tuple[Version, bool]:
    """Return the topmost released version and whether its section lists breaking changes."""
    heading = None
    breaking = False
    for line in (raw.rstrip() for raw in changelog.splitlines()):
        if line.startswith("## ") and line != UNRELEASED:
            if heading is not None:
                break
            heading = line
        elif heading is not None and line == BREAKING:
            breaking = True
    if heading is None:
        raise ReleaseError("The changelog has no version heading")
    match = re.match(rf"## \[{SEMVER}\](?: |$)", heading)
    if match is None:
        raise ReleaseError(
            f"The topmost version heading '{heading}' is not of the form '## [X.Y.Z] - YYYY-MM-DD'"
        )
    major, minor, patch = (int(part) for part in match.groups())
    return (major, minor, patch), breaking


def released_versions(tags: list[str]) -> set[Version]:
    """Return the versions of all vX.Y.Z tags; any other tag is ignored."""
    matches = (re.fullmatch(rf"v{SEMVER}", tag) for tag in tags)
    return {(int(m[1]), int(m[2]), int(m[3])) for m in matches if m}


def version_to_release(changelog: str, tags: list[str]) -> str | None:
    """Return the version to tag, or None when the topmost one is tagged already."""
    version, breaking = newest_section(changelog)
    released = released_versions(tags)
    if version in released:
        return None
    if released:
        newest = max(released)
        if version < newest:
            raise ReleaseError(
                f"Version {format_version(version)} is not higher than the newest "
                f"release {format_version(newest)}"
            )
        # Semantic Versioning allows breaking changes in minor releases below 1.0.0.
        needed = (newest[0] + 1, 0, 0) if newest[0] else (0, newest[1] + 1, 0)
        if breaking and version < needed:
            raise ReleaseError(
                f"Version {format_version(version)} has a '{BREAKING}' section, so it must be "
                f"at least {format_version(needed)}"
            )
    return format_version(version)


def main(changelog: pathlib.Path) -> int:
    """Print the version to release, if any; 1 if the changelog breaks a rule."""
    tags = subprocess.run(
        ["git", "tag", "--list"], check=True, capture_output=True, text=True
    ).stdout.split()
    try:
        text = changelog.read_text(encoding="utf-8")
        version = version_to_release(text, tags)
        newest = format_version(newest_section(text)[0])
        project = tomllib.loads(changelog.with_name("pyproject.toml").read_text(encoding="utf-8"))
        if project["project"]["version"] != newest:
            raise ReleaseError(
                f"pyproject.toml has version {project['project']['version']}, but the newest "
                f"version in the changelog is {newest}"
            )
    except ReleaseError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    if version is None:
        print(
            "The topmost changelog version is already tagged, nothing to release", file=sys.stderr
        )
    else:
        print(f"New release: {version}", file=sys.stderr)
        print(version)
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 2:
        sys.exit(__doc__)
    sys.exit(main(pathlib.Path(sys.argv[1] if len(sys.argv) == 2 else "CHANGELOG.md")))
