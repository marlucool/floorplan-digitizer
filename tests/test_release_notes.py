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
        "# Changelog\n\n## [0.1.6]\n\n"
        "**Projects** now has a clearer dashboard and a simpler way to resume local drawings.\n\n"
        "*Drawing* keeps the source plan visible while people review candidate dimensions and geometry.\n"
    )
    notes = extract_release_notes(changelog, "planline-v0.1.6")
    assert notes.startswith("**Projects**")
    assert "*Drawing*" in notes


def test_indented_list_continuations_do_not_count_as_release_prose() -> None:
    changelog = (
        "# Changelog\n\n## [0.1.7]\n\n"
        "- Projects now has a clearer dashboard and a simpler way to resume local drawings.\n"
        "  This continuation is deliberately long enough to satisfy the prose threshold, "
        "but it is still part of the list item.\n"
        "- Drawing keeps the source plan visible while people review candidate dimensions.\n"
        "  This second continuation is also long enough to count as a paragraph by length, "
        "but must not be accepted as explanatory release prose.\n"
    )
    with pytest.raises(ReleaseNotesError, match="at least 2 explanatory prose paragraphs"):
        extract_release_notes(changelog, "planline-v0.1.7")



def test_fenced_examples_do_not_end_release_sections_or_count_as_prose() -> None:
    changelog = (
        "# Changelog\n\n## [0.1.8]\n\n"
        "The first paragraph explains the user-visible change in enough detail for a release reader.\n\n"
        "````python\n"
        "## [0.1.9]\n"
        "```\n"
        "This is still inside the four-backtick example and is not a closing fence.\n"
        "~~~\n"
        "The mismatched tilde fence must not close the Python example.\n"
        "````\n\n"
        "The second paragraph explains the compatibility and workflow impact for existing Planline users.\n\n"
        "## [0.1.7]\n"
        "Older notes are not part of this release.\n"
    )
    notes = extract_release_notes(changelog, "planline-v0.1.8")
    assert "first paragraph" in notes
    assert "second paragraph" in notes
    assert "0.1.9" not in notes
    assert "mismatched tilde" not in notes
    assert "Older notes" not in notes


@pytest.mark.parametrize("tag", ["planline-v0.1", "planline-v0.1.2.3"])
def test_release_tag_requires_exactly_three_numeric_components(tag: str) -> None:
    with pytest.raises(ReleaseNotesError, match="Invalid release tag"):
        extract_release_notes(VALID, tag)


def test_unreleased_heading_terminates_requested_release_section() -> None:
    changelog = (
        "# Changelog\n\n## [0.1.9] - 2026-12-10\n\n"
        "The first release paragraph explains the dashboard change and gives the user enough context.\n\n"
        "The second release paragraph explains the drawing workflow and its compatibility implications.\n\n"
        "## [Unreleased]\n\n"
        "This unreleased content must never leak into the previous tagged release notes.\n"
    )
    notes = extract_release_notes(changelog, "planline-v0.1.9")
    assert "unreleased content" not in notes.lower()


def test_unindented_lazy_list_continuations_do_not_count_as_release_prose() -> None:
    changelog = (
        "# Changelog\n\n## [0.2.0]\n\n"
        "- Projects now has a clearer dashboard and a simpler way to resume local drawings.\n"
        "This unindented lazy continuation is still part of the first list item and must be excluded.\n"
        "- Drawing keeps the source plan visible while people review candidate dimensions.\n"
        "This second unindented continuation is also list content and must be excluded.\n"
    )
    with pytest.raises(ReleaseNotesError, match="at least 2 explanatory prose paragraphs"):
        extract_release_notes(changelog, "planline-v0.2.0")


def test_indented_code_blocks_do_not_count_as_explanatory_prose() -> None:
    changelog = (
        "# Changelog\n\n## [0.2.1]\n\n"
        "    this is a code sample with enough characters to look like explanatory prose\n\n"
        "    this second code sample is also long enough to pass the size threshold\n"
    )
    with pytest.raises(ReleaseNotesError, match="at least 2 explanatory prose paragraphs"):
        extract_release_notes(changelog, "planline-v0.2.1")


def test_tab_indented_code_blocks_do_not_count_as_explanatory_prose() -> None:
    changelog = (
        "# Changelog\\n\\n## [0.2.2]\\n\\n"
        "\\tthis tab-indented code sample has enough characters to look like release prose\\n\\n"
        "\\tthis second tab-indented code sample must also be excluded\\n"
    )
    with pytest.raises(ReleaseNotesError, match="at least 2 explanatory prose paragraphs"):
        extract_release_notes(changelog, "planline-v0.2.2")
