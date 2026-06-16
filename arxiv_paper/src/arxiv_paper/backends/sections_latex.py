"""
arxiv_paper.backends.sections_latex
=====================================
Last-resort section extractor: download the LaTeX source tarball from arXiv,
parse it with ``TexSoup``, and convert bodies to plain text via ``pylatexenc``.

Parsing strategy
----------------
1. **TexSoup** with a broad ``skip_envs`` list — handles most well-formed LaTeX.
2. **TexSoup tolerance=1** — lenient re-try for slightly malformed source.
3. **Regex fallback** (``_extract_sections_regex``) — used when both TexSoup
   passes fail; less structured but robust to any LaTeX quirk.

Known limitations
-----------------
- ``\\input``/``\\include`` directives are resolved recursively, but only for
  files inside the same tarball.
- Plain-TeX documents (``\\input harvmac``, no ``\\documentclass``) are not
  supported; ``SourceUnavailable`` is raised by callers downstream.
- Math in section text is rendered by ``pylatexenc`` (lossy conversion).  Pass
  ``math_renderer=KeepTexRenderer()`` to ``ArxivPaper.from_id`` to preserve
  original LaTeX markers in the *extracted text* — but note that TexSoup's
  internal conversion is already lossy before the renderer is applied.
"""
from __future__ import annotations

import gzip
import io
import logging
import re
import tarfile
import tempfile
import time
from pathlib import Path

import arxiv
import httpx
from pylatexenc.latex2text import LatexNodes2Text
from TexSoup import TexSoup

from ..exceptions import SourceUnavailable
from ..models import ArxivId, ExtractionResult, Section, SectionBackend
from ..protocols import Cache

logger = logging.getLogger(__name__)

_CONVERTER = LatexNodes2Text()
_SECTION_CMDS = {"section", "subsection", "subsubsection"}
_LEVEL_MAP = {"section": 1, "subsection": 2, "subsubsection": 3}

# Environments whose *contents* TexSoup should not recurse into.
# This prevents math-mode tracking failures caused by complex tables and equations.
_TEXSOUP_SKIP_ENVS = (
    "tikzpicture", "pgfpicture", "pspicture",
    "figure", "figure*", "table", "table*",
    "tabular", "tabular*", "array", "longtable", "supertabular",
    "equation", "equation*", "align", "align*", "eqnarray", "eqnarray*",
    "gather", "gather*", "multline", "multline*", "subequations",
    "lstlisting", "verbatim", "verbatim*",
)

# $$...$$ display math sometimes confuses TexSoup's single-$ tracking
_DOUBLE_DOLLAR = re.compile(r"\$\$.*?\$\$", re.DOTALL)

# Regex used by the fallback extractor to find section headings
_SECTION_RE = re.compile(
    r"\\((?:sub)*)section\*?\s*(?:\[[^\]]*\])?\{([^}]*)\}",
    re.DOTALL,
)


# ──────────────────────────────────────────────────────
# Internal helpers
# ──────────────────────────────────────────────────────

def _latex_to_text(src: str) -> str:
    """Convert a LaTeX fragment to plain text; return *src* unchanged on failure."""
    try:
        return _CONVERTER.latex_to_text(src)
    except Exception:
        return src


def _prestrip(tex: str) -> str:
    """Strip ``$$...$$`` display math before passing to TexSoup."""
    return _DOUBLE_DOLLAR.sub("", tex)


def _resolve_input(path: Path, source_root: Path) -> str:
    """Read *path* and recursively inline ``\\input``/``\\include`` directives.

    Only files that exist inside *source_root* are inlined; missing targets
    are replaced with empty strings.
    """
    try:
        content = path.read_text(errors="replace")
    except OSError:
        return ""

    def _inline(m: re.Match[str]) -> str:
        target = m.group(1).strip()
        if not target.endswith(".tex"):
            target += ".tex"
        candidate = source_root / target
        return _resolve_input(candidate, source_root) if candidate.exists() else ""

    return re.sub(r"\\(?:input|include)\{([^}]+)\}", _inline, content)


def _find_main_tex(source_root: Path) -> Path | None:
    """Locate the main ``.tex`` file inside *source_root*.

    Heuristic (in order):
    1. The file containing both ``\\documentclass`` and ``\\begin{document}``.
    2. If multiple candidates, the one with the most ``\\section`` commands.
    3. Fall back to the first ``.tex`` file found.

    Returns ``None`` if no ``.tex`` files exist.
    """
    tex_files = list(source_root.rglob("*.tex"))
    if not tex_files:
        return None

    candidates = [
        f for f in tex_files
        if r"\documentclass" in f.read_text(errors="replace")
        and r"\begin{document}" in f.read_text(errors="replace")
    ]

    if not candidates:
        return tex_files[0]
    if len(candidates) == 1:
        return candidates[0]
    return max(candidates, key=lambda f: f.read_text(errors="replace").count(r"\section"))


def _extract_tarball(data: bytes, dest: Path) -> None:
    """Extract source archive bytes into *dest*.

    Supports:
    - Multi-file tarball (``tar.gz``, ``tar``, etc.)
    - Single-file gzip (one ``.tex`` file compressed directly)

    Raises:
        SourceUnavailable: If *data* is neither format (e.g. PDF-only paper).
    """
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
            tf.extractall(dest)
        return
    except tarfile.TarError:
        pass

    try:
        (dest / "main.tex").write_text(gzip.decompress(data).decode("utf-8", errors="replace"))
        return
    except Exception:
        pass

    raise SourceUnavailable("Source is neither a tarball nor a gzip .tex — likely PDF-only")


def _build_section_tree(headings: list[tuple[int, str, str, int, int]]) -> list[Section]:
    """Build a nested ``Section`` tree from a flat list of heading tuples.

    Args:
        headings: List of ``(level, title, body_text, body_start, body_end)``
                  tuples in document order.

    Returns:
        Top-level sections with nested ``children``.
    """
    sections: list[Section] = []
    current: dict[int, Section] = {}

    for level, title, text, *_ in headings:
        section = Section(title=title, level=level, text=text)
        current[level] = section
        if level == 1:
            sections.append(section)
        elif level - 1 in current:
            current[level - 1].children.append(section)
        else:
            sections.append(section)

    return sections


def _parse_with_texsoup(tex: str) -> list[Section]:
    """Parse *tex* with TexSoup and return a section tree.

    Tries ``skip_envs`` mode first, then ``tolerance=1`` on failure.
    Returns an empty list if both attempts fail.
    """
    for kwargs in [
        {"skip_envs": _TEXSOUP_SKIP_ENVS},
        {"tolerance": 1},
    ]:
        try:
            soup = TexSoup(tex, **kwargs)
            headings: list[tuple[int, str, str, int, int]] = []
            for node in soup.descendants:
                name = getattr(node, "name", None)
                if name not in _SECTION_CMDS:
                    continue
                try:
                    title = _latex_to_text(str(list(node.args)[0])).strip()
                except Exception:
                    continue
                headings.append((_LEVEL_MAP[name], title, "", 0, 0))
            if headings:
                return _build_section_tree(headings)
        except Exception as exc:
            logger.warning("TexSoup parse attempt failed: %s", exc)

    return []


def _parse_with_regex(tex: str) -> list[Section]:
    """Regex-based fallback: find ``\\section`` headings and slice body text.

    Less precise than TexSoup but immune to malformed LaTeX.
    """
    matches = list(_SECTION_RE.finditer(tex))
    if not matches:
        return []

    headings: list[tuple[int, str, str, int, int]] = []
    for i, m in enumerate(matches):
        level = 1 + m.group(1).count("sub")
        title = _latex_to_text(m.group(2)).strip()
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(tex)
        text = _latex_to_text(tex[body_start:body_end]).strip()
        headings.append((level, title, text, body_start, body_end))

    return _build_section_tree(headings)


# ──────────────────────────────────────────────────────
# Public extractor
# ──────────────────────────────────────────────────────

class LatexSectionExtractor:
    """Download the LaTeX source tarball and extract sections from it.

    This is the last extractor in the default chain; it runs only when both
    ``NativeHtmlSectionExtractor`` and ``Ar5ivSectionExtractor`` return ``None``.

    Args:
        cache: Optional byte-cache.  Source tarballs (sometimes > 10 MB) are
               cached under the key ``"{id}v{ver}+source"`` to avoid redundant
               downloads across runs.
    """

    def __init__(self, cache: Cache | None = None) -> None:
        self._cache = cache
        self._client = arxiv.Client()

    def extract(self, arxiv_id: ArxivId) -> ExtractionResult | None:
        """Return sections parsed from source, or ``None`` if unavailable."""
        query_id = arxiv_id.with_version if arxiv_id.version else arxiv_id.identifier
        cache_key = f"{arxiv_id.with_version}+source"
        notes: list[str] = []

        raw = self._cache.get(cache_key) if self._cache else None

        if raw is None:
            raw = self._download_source(query_id)
            if raw is None:
                return None
            if self._cache:
                self._cache.set(cache_key, raw)

        with tempfile.TemporaryDirectory() as tmpdir:
            src_root = Path(tmpdir)
            try:
                _extract_tarball(raw, src_root)
            except SourceUnavailable as exc:
                logger.debug("Source not extractable for %s: %s", query_id, exc)
                return None

            main = _find_main_tex(src_root)
            if main is None:
                notes.append("No .tex files found in source tarball")
                return None

            full_text = _resolve_input(main, src_root)
            stripped = _prestrip(full_text)

            sections = _parse_with_texsoup(stripped)
            if not sections:
                notes.append("Falling back to regex-based section extraction")
                sections = _parse_with_regex(full_text)

            if not sections:
                return None

            if any(s.text.strip() == "" for s in sections):
                notes.append("Some sections have empty text — possible macro-defined headings")

        return ExtractionResult(sections=sections, backend=SectionBackend.latex, notes=notes)

    def _download_source(self, query_id: str) -> bytes | None:
        """Fetch the source tarball for *query_id* from arXiv; return raw bytes."""
        results = list(self._client.results(arxiv.Search(id_list=[query_id])))
        if not results:
            return None

        source_url = results[0].source_url()
        logger.debug("Downloading source from %s", source_url)
        time.sleep(0.5)
        try:
            resp = httpx.get(
                source_url,
                headers={"User-Agent": "arxiv_paper/0.1 (research use)"},
                follow_redirects=True,
                timeout=60,
            )
        except httpx.RequestError as exc:
            logger.debug("Source download failed for %s: %s", query_id, exc)
            return None

        if resp.status_code != 200:
            logger.debug("Source fetch HTTP %s for %s", resp.status_code, query_id)
            return None
        return resp.content
