"""Tests for scripts/release_version.py."""

import subprocess

import pytest
import release_version
from release_version import ReleaseError, version_to_release

TAGS = ["v1.0.0", "v2.2.0", "v2.2.1", "nightly", "v3.0.0-rc1"]


def _changelog(*sections):
    return "\n\n".join(
        [
            "# Changelog",
            "## [Unreleased]",
            *sections,
            "## [2.2.1] - 2026-12-26",
            "### Changed",
            "- Old",
            "## [2.0.0] - 2026-12-06",
            "### Breaking",
            "- `[env]` Old",
        ]
    )


def test_only_unreleased_entries_release_nothing():
    """Entries under Unreleased, even breaking ones, do not make a release."""
    changelog = _changelog().replace(
        "## [Unreleased]", "## [Unreleased]\n\n### Breaking\n\n- `[env]` New"
    )
    assert version_to_release(changelog, TAGS) is None


@pytest.mark.parametrize("version", ["2.2.2", "2.3.0", "2.10.0", "3.0.0"])
def test_a_new_higher_version_is_released(version):
    """The breaking section of an older release does not count against the new one."""
    changelog = _changelog(f"## [{version}] - 2026-12-27", "### Changed", "- New")
    assert version_to_release(changelog, TAGS) == version


def test_versions_are_compared_as_numbers():
    """2.9.0 is lower than 2.10.0, although it sorts after it as text."""
    changelog = _changelog("## [2.9.0] - 2026-12-27")
    with pytest.raises(ReleaseError, match="not higher than the newest release 2.10.0"):
        version_to_release(changelog, TAGS + ["v2.10.0"])


@pytest.mark.parametrize("version", ["2.1.9", "1.9.0"])
def test_a_lower_version_is_rejected(version):
    """A version below the newest tag fails."""
    with pytest.raises(ReleaseError, match="not higher"):
        version_to_release(_changelog(f"## [{version}] - 2026-12-27"), TAGS)


def test_a_breaking_release_needs_a_major_bump():
    """A breaking deployment change is refused in a minor release and accepted in a major one."""
    section = "### Breaking\n\n- `[env]` New"
    with pytest.raises(ReleaseError, match="at least 3.0.0"):
        version_to_release(_changelog("## [2.3.0] - 2026-12-27", section), TAGS)
    assert version_to_release(_changelog("## [3.0.0] - 2026-12-27", section), TAGS) == "3.0.0"


@pytest.mark.parametrize(
    "heading",
    [
        "## [2.3] - 2026-12-27",
        "## [v2.3.0] - 2026-12-27",
        "## 2.3.0",
        "## [2.3.0-rc1]",
        "## [02.3.0]",
        "## [unreleased]",
    ],
)
def test_a_malformed_heading_is_rejected(heading):
    """Anything but X.Y.Z fails instead of being skipped in favor of the next heading."""
    with pytest.raises(ReleaseError, match="not of the form"):
        version_to_release(_changelog(heading), TAGS)


def test_a_changelog_without_versions_is_rejected():
    """There is nothing to compare."""
    with pytest.raises(ReleaseError, match="no version heading"):
        version_to_release("# Changelog\n\n## [Unreleased]\n", TAGS)


def test_the_first_release_needs_no_earlier_tag():
    """Without any release tag every valid version is new."""
    assert version_to_release("## [Unreleased]\n\n## [1.0.0] - 2026-12-05\n", []) == "1.0.0"


@pytest.mark.parametrize(
    "heading, status, stdout",
    [("## [2.3.0] - 2026-12-27", 0, "2.3.0\n"), ("", 0, ""), ("## [2.1.9] - 2026-12-27", 1, "")],
)
def test_main_prints_only_the_version_to_stdout(
    heading, status, stdout, tmp_path, monkeypatch, capsys
):
    """The workflow captures stdout as the version, so messages and errors must not end up there."""
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(_changelog(heading), encoding="utf-8")
    newest = heading[4:9] if heading else "2.2.1"
    (tmp_path / "pyproject.toml").write_text(f'[project]\nversion = "{newest}"\n')
    monkeypatch.setattr(
        release_version.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, stdout="\n".join(TAGS)),
    )
    assert release_version.main(changelog) == status
    assert capsys.readouterr().out == stdout


def test_a_breaking_release_below_1_0_needs_a_minor_bump():
    """Semantic Versioning allows breaking changes in minor releases below 1.0.0."""
    section = "\n\n### Breaking\n\n- New"
    with pytest.raises(ReleaseError, match="at least 0.3.0"):
        version_to_release("## [0.2.1]" + section, ["v0.2.0"])
    assert version_to_release("## [0.3.0]" + section, ["v0.2.0"]) == "0.3.0"


def test_pyproject_must_have_the_same_version(tmp_path, capsys):
    """Otherwise the program in the image would report another version than its tag."""
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("## [999.0.0] - 2026-12-30\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.1.0"\n')
    assert release_version.main(changelog) == 1
    assert "pyproject.toml has version 0.1.0" in capsys.readouterr().err
