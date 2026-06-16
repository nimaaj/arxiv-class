from __future__ import annotations

import pytest

from arxiv_paper.normalization import _build_alias_map, assign_canonical, fuzzy_lookup
from arxiv_paper.models import Section


@pytest.mark.parametrize(
    "title, expected_canonical",
    [
        ("Introduction", "introduction"),
        ("introduction", "introduction"),
        ("Intro", "introduction"),
        ("motivation", "introduction"),
        # Numbered prefixes
        ("1. Introduction", "introduction"),
        ("2.1 Methods", "methods"),
        ("II. Conclusions", "conclusion"),
        ("I. Introduction and Motivation", "introduction"),
        # Roman numerals
        ("IV. Results and Analysis", "results"),
        # Discussion variants
        ("Discussion", "discussion"),
        ("Discussion and Conclusions", "discussion"),
        ("Summary", "conclusion"),
        ("Conclusions", "conclusion"),
        ("Concluding Remarks", "conclusion"),
        # Related work
        ("Related Work", "related_work"),
        ("Background", "related_work"),
        # Methods
        ("Methodology", "methods"),
        ("Setup", "methods"),
        # References
        ("References", "references"),
        ("Bibliography", "references"),
    ],
)
def test_assign_canonical(title: str, expected_canonical: str) -> None:
    alias_map = _build_alias_map()
    result = assign_canonical(title, alias_map)
    assert result == expected_canonical, f"Expected {expected_canonical!r} for {title!r}, got {result!r}"


def test_unrecognised_title_returns_none() -> None:
    alias_map = _build_alias_map()
    result = assign_canonical("Exotic Quantum Gravity Effects", alias_map)
    assert result is None


def test_fuzzy_lookup_finds_introduction() -> None:
    sections = [
        Section(title="1. Introduction", text="This paper introduces..."),
        Section(title="2. Methods", text="We use the following..."),
    ]
    alias_map = _build_alias_map()
    result = fuzzy_lookup("introduction", sections, alias_map=alias_map)
    assert result is not None
    assert isinstance(result, Section)
    assert "Introduction" in result.title


def test_fuzzy_lookup_returns_none_when_absent() -> None:
    sections = [
        Section(title="Methods", text="..."),
        Section(title="Results", text="..."),
    ]
    alias_map = _build_alias_map()
    result = fuzzy_lookup("introduction", sections, alias_map=alias_map)
    assert result is None


def test_fuzzy_lookup_on_empty_sections() -> None:
    alias_map = _build_alias_map()
    result = fuzzy_lookup("introduction", [], alias_map=alias_map)
    assert result is None
