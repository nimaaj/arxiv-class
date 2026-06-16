"""
arxiv_paper.paper
=================
The public entry point for the library.

``ArxivPaper.from_id()`` is the only function most users ever need::

    from arxiv_paper import ArxivPaper

    paper = ArxivPaper.from_id("2301.12345")
    intro = paper.section("introduction")
    print(intro.text)

All heavy dependencies (arxiv API, HTTP, TexSoup) are accessed through
injectable backends so the defaults can be swapped for testing or extension.
"""
from __future__ import annotations

import logging
import tempfile
import time
from pathlib import Path

import arxiv
import httpx
from pydantic import ConfigDict

from .backends.cache_disk import DiskCache
from .backends.math import KeepTexRenderer
from .backends.metadata_arxiv import ArxivMetadataFetcher
from .backends.sections_html import (
    Ar5ivSectionExtractor,
    ChainedSectionExtractor,
    NativeHtmlSectionExtractor,
)
from .backends.sections_latex import LatexSectionExtractor, _extract_tarball, _find_main_tex
from .exceptions import SectionExtractionFailed, SourceUnavailable
from .ids import parse_arxiv_id
from .models import ArxivPaper as _ArxivPaperModel
from .models import Section
from .normalization import _build_alias_map, assign_canonical, fuzzy_lookup
from .protocols import Cache, MathRenderer, MetadataFetcher, SectionExtractor

logger = logging.getLogger(__name__)


def _annotate_and_render(
    sections: list[Section],
    alias_map: dict[str, str],
    renderer: MathRenderer,
    threshold: float,
) -> None:
    """Recursively assign canonical keys and apply the math renderer in place."""
    for section in sections:
        section.canonical = assign_canonical(section.title, alias_map, threshold)
        section.text = renderer.render(section.text)
        _annotate_and_render(section.children, alias_map, renderer, threshold)


class ArxivPaper(_ArxivPaperModel):
    """An arXiv paper with metadata, extracted sections, and source access.

    Construct via ``ArxivPaper.from_id()``; do not instantiate directly.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    @classmethod
    def from_id(
        cls,
        arxiv_id: str,
        *,
        fetch_sections: bool = True,
        fetch_source: bool = False,
        metadata_fetcher: MetadataFetcher | None = None,
        section_extractor: SectionExtractor | None = None,
        math_renderer: MathRenderer | None = None,
        cache: Cache | None = None,
        canonical_threshold: float = 80.0,
    ) -> ArxivPaper:
        """Fetch a paper by arXiv ID and return a populated ``ArxivPaper``.

        Args:
            arxiv_id:
                Any accepted ID form: ``"2301.12345"``, ``"hep-th/9711200v2"``,
                ``"https://arxiv.org/abs/2301.12345"``, etc.
            fetch_sections:
                If ``True`` (default), run the section-extraction pipeline.
                Set to ``False`` for a fast metadata-only fetch.
            fetch_source:
                If ``True``, also download and extract the LaTeX source
                tarball (implies a slow network call; see ``ensure_source``).
            metadata_fetcher:
                Override the default ``ArxivMetadataFetcher``.  Pass a shared
                instance when fetching many papers to avoid 429 rate-limits.
            section_extractor:
                Override the default ``ChainedSectionExtractor`` pipeline
                (NativeHtml → Ar5iv → Latex).
            math_renderer:
                Controls how math in section text is rendered.
                Defaults to ``KeepTexRenderer`` (preserves ``$...$``).
                Use ``UnicodeRenderer`` for approximate unicode conversion, or
                ``StripRenderer`` to remove math entirely.
            cache:
                Override the default on-disk ``DiskCache``.  Pass ``None``
                explicitly to disable caching entirely (not recommended for
                bulk use — every call re-fetches HTML and source).
            canonical_threshold:
                Minimum fuzzy-match score (0–100) for assigning canonical
                section keys.  Lower values map more headings; higher values
                are stricter.  Default is 80.

        Returns:
            Populated ``ArxivPaper`` with ``metadata`` always filled and
            ``sections`` filled when ``fetch_sections=True``.

        Raises:
            InvalidArxivId:          *arxiv_id* cannot be parsed.
            MetadataNotFound:        The API returns no record for this ID.
            SectionExtractionFailed: All extractors returned ``None`` and
                                     ``fetch_sections=True``.
        """
        disk_cache = cache if cache is not None else DiskCache()
        renderer = math_renderer or KeepTexRenderer()
        fetcher = metadata_fetcher or ArxivMetadataFetcher()

        parsed_id = parse_arxiv_id(arxiv_id)
        paper = cls(metadata=fetcher.fetch(parsed_id))

        if fetch_sections:
            extractor = section_extractor or ChainedSectionExtractor([
                NativeHtmlSectionExtractor(cache=disk_cache),
                Ar5ivSectionExtractor(cache=disk_cache),
                LatexSectionExtractor(cache=disk_cache),
            ])
            result = extractor.extract(parsed_id)
            if result is None:
                raise SectionExtractionFailed(
                    f"All section extractors failed for {parsed_id.identifier}"
                )
            alias_map = _build_alias_map()
            _annotate_and_render(result.sections, alias_map, renderer, canonical_threshold)
            paper.sections = result.sections
            paper.section_backend = result.backend
            paper.section_partial = result.partial

        if fetch_source:
            paper.ensure_source()

        return paper

    # ──────────────────────────────────────────────────────
    # Section lookup
    # ──────────────────────────────────────────────────────

    def section(self, name: str, *, threshold: float = 80.0) -> Section | None:
        """Find a section by canonical name or printed title using fuzzy matching.

        Searches the full section tree (subsections included) depth-first.

        Args:
            name:      Query, e.g. ``"introduction"``, ``"3. Methods"``,
                       ``"Concluding Remarks"``.
            threshold: Minimum rapidfuzz ``WRatio`` score (0–100).

        Returns:
            The best-matching ``Section``, or ``None`` if nothing qualifies.

        Examples::

            intro  = paper.section("introduction")
            conc   = paper.section("conclusion")
            methods = paper.section("methods", threshold=70)
        """
        if not self.sections:
            return None
        return fuzzy_lookup(name, self.sections, alias_map=_build_alias_map(), threshold=threshold)

    # ──────────────────────────────────────────────────────
    # Source access
    # ──────────────────────────────────────────────────────

    def has_source(self) -> bool:
        """Return ``True`` if the LaTeX source has already been downloaded."""
        return self.source_root is not None and self.source_root.exists()

    def ensure_source(self) -> Path:
        """Download and extract the LaTeX source tarball; return the root directory.

        Idempotent — returns immediately if the source is already present.

        Returns:
            Path to the directory containing the extracted source files.

        Raises:
            SourceUnavailable: Source cannot be downloaded (PDF-only paper,
                               withdrawn, or network error).
        """
        if self.has_source():
            assert self.source_root is not None
            return self.source_root

        query_id = self.metadata.arxiv_id.with_version
        results = list(arxiv.Client().results(arxiv.Search(id_list=[query_id])))
        if not results:
            raise SourceUnavailable(f"No arXiv record found for {query_id}")

        source_url = results[0].source_url()
        time.sleep(0.5)
        try:
            resp = httpx.get(
                source_url,
                headers={"User-Agent": "arxiv_paper/0.1 (research use)"},
                follow_redirects=True,
                timeout=60,
            )
        except httpx.RequestError as exc:
            raise SourceUnavailable(f"Could not download source for {query_id}") from exc

        if resp.status_code != 200:
            raise SourceUnavailable(f"Source fetch returned HTTP {resp.status_code} for {query_id}")

        src_root = Path(tempfile.mkdtemp(prefix="arxiv_paper_"))
        _extract_tarball(resp.content, src_root)
        self.source_root = src_root
        return src_root

    def main_tex(self) -> Path | None:
        """Return the path to the main ``.tex`` file, or ``None`` if source is absent.

        Calls ``ensure_source()`` implicitly if source has not been downloaded.
        Returns ``None`` when no ``.tex`` file with a ``\\documentclass`` is found
        (e.g. plain-TeX documents).
        """
        if not self.has_source():
            return None
        assert self.source_root is not None
        return _find_main_tex(self.source_root)

    # ──────────────────────────────────────────────────────
    # Serialisation
    # ──────────────────────────────────────────────────────

    def to_dict(self) -> dict:  # type: ignore[override]
        """Serialise the paper to a plain Python dict (JSON-safe values)."""
        return self.model_dump(mode="json")

    def to_json(self) -> str:
        """Serialise the paper to a pretty-printed JSON string."""
        return self.model_dump_json(indent=2)
