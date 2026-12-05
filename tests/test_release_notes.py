from __future__ import annotations

import pytest

from scripts.build_release_notes import ReleaseNotesError, extract_release_notes


VALID = """# Changelog

## [0.1.3] - 2026-12-01

First substantive paragraph about the Projects dashboard and its simple entry points. It describes the visible change and its purpose.

Second substantive paragraph about the local Drawing and OCR workflows, including human verification of dimension readings and local dataset handling.

## [0.1.1] - 2026-11-20

Older release notes that must not be included.
"""


def test_extract_release_notes_selects_only_the_exact_version_section() -> None:
    notes = extract_release_notes(VALID, "planline-v0.1.3")
    assert "Projects dashboard" in notes
    assert "human verification" in notes
    assert "Older release notes" not in notes
    assert notes.endswith("\n")


def test_release_tag_must_use_planline_version_format() -> None:
    with pytest.raises(ReleaseNotesError, match="Invalid release tag"):
        extract_release_notes(VALID, "v0.1.2")


def test_missing_version_fails_instead_of_using_pr_titles() -> None:
    with pytest.raises(ReleaseNotesError, match="no section for version 0.1.4"):
        extract_release_notes(VALID, "planline-v0.1.4")


def test_one_short_paragraph_is_not_sufficient_release_notes() -> None:
    changelog = "# Changelog\n\n## [0.1.4]\n\nOnly one brief paragraph.\n"
    with pytest.raises(ReleaseNotesError, match="at least 2 explanatory prose paragraphs"):
        extract_release_notes(changelog, "planline-v0.1.4")


def test_bullet_only_notes_are_rejected() -> None:
    changelog = (
        "# Changelog\n\n## [0.1.5]\n\n"
        "- Projects dashboard and responsive layout changed substantially for users.\n"
        "- Drawing and OCR review now expose clearer local workflows and feedback.\n"
    )
    with pytest.raises(ReleaseNotesError, match="PR titles and bullet-only notes"):
        extract_release_notes(changelog, "planline-v0.1.5")

 
 
def test_emphasis_at_the_start_of_prose_is_preserved() -> None:
    changelog = (
        "# Changelog\\n\\n## [0.1.6]\\n\\n"
        "**Projects** now has a clearer dashboard and a simpler way to resume local drawings.\\n\\n"
        "*Drawing* keeps the source plan visible while people review candidate dimensions and geometry.\\n"
    )
    notes = extract_release_notes(changelog, "planline-v0.1.6")
    assert notes.startswith("**Projects**")
    assert "*Drawing*" in notes


def test_indented_list_continuations_do_not_count_as_release_prose() -> None:
    changelog = (
        "# Changelog\\n\\n## [0.1.7]\\n\\n"
        "- Projects now has a clearer dashboard and a simpler way to resume local drawings.\\n"
        "  This continuation is deliberately long enough to satisfy the prose threshold, "
        "but it is still part of the list item.\\n"
        "- Drawing keeps the source plan visible while people review candidate dimensions.\\n"
        "  This second continuation is also long enough to count as a paragraph by length, "
        "but must not be accepted as explanatory release prose.\\n"
    )
    with pytest.raises(ReleaseNotesError, match="at least 2 explanatory prose paragraphs"):
        extract_release_notes(changelog, "planline-v0.1.7")
