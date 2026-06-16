"""
arxiv_paper.normalization
=========================
Section-name normalisation and fuzzy lookup via ``rapidfuzz``.

The alias map (``CANONICAL_SECTIONS`` in ``section_map.py``) is data, not
logic, so callers can extend it without touching any code::

    from arxiv_paper.normalization import _build_alias_map
    my_map = _build_alias_map(extra={"my_topic": ["my alias", "other name"]})
    paper.section("my alias", alias_map=my_map)
"""
from __future__ import annotations

import re

from rapidfuzz import fuzz, process

from .models import Section
from .section_map import CANONICAL_SECTIONS

# Matches leading section numbering like "2.1", "II.", "A.", "IV."
_LEADING_NUM = re.compile(r"^[\dIVXivx]+(?:\.[\dIVXivx]+)*[.\s]+")


def _strip_numbering(title: str) -> str:
    """Remove leading section numbers (``2.1``, ``II.``, ``A.``) from *title*."""
    return _LEADING_NUM.sub("", title).strip()


def _build_alias_map(
    extra: dict[str, list[str]] | None = None,
) -> dict[str, str]:
    """Build a flat ``{alias_lowercase: canonical_key}`` lookup map.

    Args:
        extra: Additional ``{canonical_key: [alias, ...]}`` entries to merge
               into the default ``CANONICAL_SECTIONS`` map.  Existing keys are
               extended, new keys are added.

    Returns:
        Flat dict mapping every known alias (lower-cased) to its canonical key.
    """
    combined = dict(CANONICAL_SECTIONS)
    if extra:
        for key, aliases in extra.items():
            combined[key] = combined.get(key, []) + aliases

    flat: dict[str, str] = {}
    for canonical, aliases in combined.items():
        flat[canonical.lower()] = canonical
        for alias in aliases:
            flat[alias.lower()] = canonical
    return flat


def assign_canonical(
    title: str,
    alias_map: dict[str, str] | None = None,
    threshold: float = 80.0,
) -> str | None:
    """Map a section *title* to its canonical key using exact then fuzzy matching.

    Leading numbers and Roman numerals (``2.1``, ``IV.``) are stripped before
    matching, so ``"3. Discussion and Conclusions"`` maps to ``"discussion"``.

    Args:
        title:     Raw section heading, possibly with numbering prefix.
        alias_map: Pre-built alias map; constructed from defaults if omitted.
        threshold: Minimum ``rapidfuzz.WRatio`` score (0–100) for a fuzzy match.

    Returns:
        A canonical key string (e.g. ``"introduction"``), or ``None`` if no
        alias matches above *threshold*.
    """
    if alias_map is None:
        alias_map = _build_alias_map()

    normalized = _strip_numbering(title).lower().strip()
    if not normalized:
        return None

    if normalized in alias_map:
        return alias_map[normalized]

    match = process.extractOne(normalized, list(alias_map.keys()), scorer=fuzz.WRatio)
    if match and match[1] >= threshold:
        return alias_map[match[0]]
    return None


def _flatten(sections: list[Section]) -> list[Section]:
    """Return a depth-first flat list of *sections* and all their descendants."""
    result: list[Section] = []
    for s in sections:
        result.append(s)
        result.extend(_flatten(s.children))
    return result


def fuzzy_lookup(
    name: str,
    sections: list[Section],
    alias_map: dict[str, str] | None = None,
    threshold: float = 80.0,
) -> Section | None:
    """Find the first section matching *name* by canonical key or printed title.

    Searches the full section tree depth-first (subsections included).
    Matching order:
    1. Canonical key match — ``section.canonical == resolved_key``
    2. Fuzzy title match   — ``WRatio(name, section.title) >= threshold``

    Args:
        name:      Query string, e.g. ``"introduction"`` or ``"3. Methods"``.
        sections:  Top-level section list (children searched automatically).
        alias_map: Pre-built alias map; constructed from defaults if omitted.
        threshold: Minimum fuzzy-match score (0–100).

    Returns:
        The first matching ``Section``, or ``None`` if nothing qualifies.
    """
    if alias_map is None:
        alias_map = _build_alias_map()

    canonical_query = assign_canonical(name, alias_map, threshold)
    normalized_query = _strip_numbering(name).lower().strip()

    for section in _flatten(sections):
        if canonical_query and section.canonical == canonical_query:
            return section
        title_norm = _strip_numbering(section.title).lower().strip()
        if fuzz.WRatio(normalized_query, title_norm) >= threshold:
            return section
    return None
