from __future__ import annotations

import pytest

from arxiv_paper.exceptions import InvalidArxivId
from arxiv_paper.ids import parse_arxiv_id


@pytest.mark.parametrize(
    "raw, identifier, version, is_old_style",
    [
        # New-style, no version
        ("2301.12345", "2301.12345", None, False),
        # New-style, with version
        ("2301.12345v2", "2301.12345", 2, False),
        # Old-style, no version
        ("hep-th/9711200", "hep-th/9711200", None, True),
        # Old-style, with version
        ("hep-th/9711200v3", "hep-th/9711200", 3, True),
        # Old-style with sub-archive
        ("math.AG/0309136", "math.AG/0309136", None, True),
        ("math.AG/0309136v1", "math.AG/0309136", 1, True),
        # Full arXiv URLs
        ("https://arxiv.org/abs/2301.12345", "2301.12345", None, False),
        ("https://arxiv.org/abs/2301.12345v2", "2301.12345", 2, False),
        ("https://arxiv.org/abs/hep-th/9711200", "hep-th/9711200", None, True),
        # ar5iv URL
        ("https://ar5iv.org/abs/2301.12345", "2301.12345", None, False),
        # HTML URL
        ("https://arxiv.org/html/2301.12345v1", "2301.12345", 1, False),
    ],
)
def test_parse_valid(
    raw: str, identifier: str, version: int | None, is_old_style: bool
) -> None:
    parsed = parse_arxiv_id(raw)
    assert parsed.identifier == identifier
    assert parsed.version == version
    assert parsed.is_old_style == is_old_style


def test_with_version_property() -> None:
    parsed = parse_arxiv_id("2301.12345v2")
    assert parsed.with_version == "2301.12345v2"


def test_with_version_no_version() -> None:
    parsed = parse_arxiv_id("2301.12345")
    assert parsed.with_version == "2301.12345"


def test_versioned_for_html_defaults_to_v1() -> None:
    parsed = parse_arxiv_id("2301.12345")
    assert parsed.versioned_for_html == "2301.12345v1"


@pytest.mark.parametrize(
    "bad",
    [
        "not-an-id",
        "12345",
        "hep-th",
        "",
        "2301",
        "https://example.com/2301.12345",
    ],
)
def test_parse_invalid(bad: str) -> None:
    with pytest.raises(InvalidArxivId):
        parse_arxiv_id(bad)
