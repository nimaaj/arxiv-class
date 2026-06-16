"""
arxiv_paper.backends.sections_html
=====================================
HTML-based section extractors — the primary extraction route.

Two sources are tried in order by ``ChainedSectionExtractor``:

1. **Native arXiv HTML** (``arxiv.org/html/{id}v{ver}``)
   Available only for papers submitted after 2023-12-01 where LaTeXML
   conversion succeeded.  Detected by the presence of an ``<article>`` tag.

2. **ar5iv** (``ar5iv.org/abs/{id}``)
   Covers older papers (roughly pre-2022).  Only v1 is served, regardless of
   the paper's actual latest version — a limitation noted in the result.
   Historically ~74 % full conversion; partial conversions are flagged.

Both sources produce clean ``<section>`` elements with headings extracted by
``selectolax``; math stays as inline text (``$...$`` preserved where present).
"""
from __future__ import annotations

import logging
import re
import time

import httpx
from selectolax.parser import HTMLParser

from ..models import ArxivId, ExtractionResult, Section, SectionBackend
from ..protocols import Cache

logger = logging.getLogger(__name__)

_USER_AGENT = "arxiv_paper/0.1 (https://github.com/user/arxiv-paper; research use)"
_SECTION_NUM = re.compile(r"^([\d]+(?:\.[\d]+)*)[.\s]+(.+)$")


def _fetch_html(url: str, cache: Cache | None, cache_key: str) -> str | None:
    """Fetch *url* as text, using *cache* to avoid redundant requests.

    Returns ``None`` on any network error or non-200 response so callers can
    cleanly fall through to the next extractor.
    """
    if cache:
        hit = cache.get(cache_key)
        if hit:
            return hit.decode("utf-8", errors="replace")

    time.sleep(0.5)  # polite delay on every outbound HTML request
    try:
        r = httpx.get(url, headers={"User-Agent": _USER_AGENT}, timeout=30, follow_redirects=True)
    except httpx.RequestError as exc:
        logger.warning("HTTP error fetching %s: %s", url, exc)
        return None

    if r.status_code != 200:
        return None

    if cache:
        cache.set(cache_key, r.text.encode())
    return r.text


def _parse_sections(html: str, notes: list[str]) -> list[Section]:
    """Parse ``<section>`` elements from a LaTeXML-rendered HTML document.

    Heading level is inferred from the tag name (h2=1, h3=2, h4=3).
    Leading numeric prefixes like ``"2.1"`` are stripped from titles and
    stored separately as ``Section.number``.

    Notes about partial conversions (LaTeXML error markers) are appended to
    *notes* in-place.
    """
    tree = HTMLParser(html)
    article = tree.css_first("article")
    if not article:
        return []

    level_map = {"h2": 1, "h3": 2, "h4": 3}
    sections: list[Section] = []

    for node in article.css("section"):
        heading = node.css_first("h2, h3, h4")
        if not heading:
            continue

        title = heading.text(strip=True)
        number: str | None = None

        m = _SECTION_NUM.match(title)
        if m:
            number, title = m.group(1), m.group(2).strip()

        text = "\n\n".join(p.text(strip=True) for p in node.css("p"))

        sections.append(Section(
            title=title,
            level=level_map.get(heading.tag, 1),
            number=number,
            text=text,
            label=node.attributes.get("id"),
        ))

    if tree.css_first(".ltx_ERROR, .ltx_missing"):
        notes.append("LaTeXML reported conversion errors in this document")

    return sections


class NativeHtmlSectionExtractor:
    """Extract sections from ``arxiv.org/html/{id}v{ver}`` (post-2023-12-01).

    Returns ``None`` when the URL returns a non-article page (failed LaTeXML
    conversion) or when no ``<section>`` elements are found.
    """

    def __init__(self, cache: Cache | None = None) -> None:
        self._cache = cache

    def extract(self, arxiv_id: ArxivId) -> ExtractionResult | None:
        url = f"https://arxiv.org/html/{arxiv_id.versioned_for_html}"
        cache_key = f"{arxiv_id.identifier}v{arxiv_id.version or 1}+native_html"
        notes: list[str] = []

        html = _fetch_html(url, self._cache, cache_key)
        if not html or not HTMLParser(html).css_first("article"):
            logger.debug("Native HTML unavailable or missing <article> for %s", arxiv_id.identifier)
            return None

        sections = _parse_sections(html, notes)
        if not sections:
            return None

        return ExtractionResult(sections=sections, backend=SectionBackend.native_html, notes=notes)


class Ar5ivSectionExtractor:
    """Extract sections from ``ar5iv.org/abs/{id}`` (older papers, v1 only).

    ar5iv only serves v1 of each paper.  If a versioned ID with v>1 is
    requested, a note is added and ``partial=True`` is set.
    """

    def __init__(self, cache: Cache | None = None) -> None:
        self._cache = cache

    def extract(self, arxiv_id: ArxivId) -> ExtractionResult | None:
        url = f"https://ar5iv.org/abs/{arxiv_id.identifier}"
        cache_key = f"{arxiv_id.identifier}+ar5iv"
        notes: list[str] = []
        partial = False

        if arxiv_id.version and arxiv_id.version != 1:
            notes.append(f"ar5iv only serves v1; requested v{arxiv_id.version} may differ")
            partial = True

        html = _fetch_html(url, self._cache, cache_key)
        if not html or not HTMLParser(html).css_first("article"):
            return None

        if HTMLParser(html).css_first(".ar5iv-partial-conversion, [data-partial]"):
            partial = True
            notes.append("ar5iv reports partial conversion for this paper")

        sections = _parse_sections(html, notes)
        if not sections:
            return None

        return ExtractionResult(
            sections=sections, backend=SectionBackend.ar5iv, partial=partial, notes=notes
        )


class ChainedSectionExtractor:
    """Try a list of extractors in order; return the first non-``None`` result.

    Each extractor signals *"I cannot handle this paper"* by returning ``None``.
    Unexpected exceptions are logged and the chain continues to the next extractor.

    Args:
        extractors: Ordered list of objects implementing ``SectionExtractor``.
                    Default pipeline: NativeHtml → Ar5iv → Latex.
    """

    def __init__(self, extractors: list[object]) -> None:
        self._extractors = extractors

    def extract(self, arxiv_id: ArxivId) -> ExtractionResult | None:
        for extractor in self._extractors:
            try:
                result = extractor.extract(arxiv_id)  # type: ignore[attr-defined]
                if result is not None:
                    return result
            except Exception:
                logger.exception(
                    "%s raised unexpectedly for %s — trying next extractor",
                    type(extractor).__name__, arxiv_id.identifier,
                )
        return None
