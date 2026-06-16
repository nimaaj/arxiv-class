# arXiv Paper Extraction Library: Implementation Spec

## 1. Purpose

Build a Python library that, given an arXiv ID, returns a single object exposing:

1. Full paper **metadata** (title, authors, abstract, categories, dates, DOI, etc.).
2. The paper's **LaTeX source** when available (extracted tarball on disk).
3. The paper's **sections** as structured, addressable text (Introduction, Discussion, etc.).

The object is the primary interface. Heavy I/O (source download, HTML fetch, section parsing) is lazy and cached. The design prioritizes **flexibility**: every external dependency (metadata fetch, section extraction, math rendering, caching) sits behind a swappable interface so backends can be added or replaced without touching the core model.

Target Python: 3.11+. Environment management: `uv`.

---

## 2. Dependencies and rationale

Do not reimplement arXiv API access or LaTeX rendering. Use existing, maintained tools.

| Concern | Library | Notes |
|---|---|---|
| Metadata + source download | `arxiv` (PyPI, lukasschwab/arxiv.py) | De-facto wrapper. `Search(id_list=[...])` -> `Client.results()` yields `Result` with metadata, `download_pdf`, `download_source`. Has a built-in politeness delay. v3.x as of 2026. |
| HTML parsing | `selectolax` (primary) or `lxml` | Fast CSS-selector parsing of LaTeXML-rendered HTML. `selectolax` preferred for speed; allow `lxml` as alternative. |
| LaTeX structural parsing (fallback) | `TexSoup` | Fault-tolerant, BeautifulSoup-style tree. Used only when no HTML is available. |
| LaTeX -> text conversion (fallback) | `pylatexenc` (`latex2text`) | Converts LaTeX bodies to unicode plain text. |
| Fuzzy section-name lookup | `rapidfuzz` | Map aliases ("intro", "I. Introduction") to canonical names. |
| HTTP (HTML fetches) | `httpx` | Async-capable, modern. Used for native-HTML and ar5iv fetches. |
| Models | `pydantic` v2 | Data shape only, not I/O orchestration. |

`uv` setup:

```bash
uv init arxiv_paper
cd arxiv_paper
uv add arxiv selectolax lxml texsoup pylatexenc rapidfuzz httpx pydantic
uv add --dev pytest pytest-vcr respx ruff mypy
```

---

## 3. Section extraction strategy (the hard part)

There are two fundamentally different routes. The library uses a **HTML-first hybrid** with graceful fallback.

### Route B (primary): parse pre-rendered HTML

LaTeXML has already done the structural work. Sections come out as clean `<section>` elements with headings and MathML. Two sources, tried in order:

1. **Native arXiv HTML**: `https://arxiv.org/html/{id}v{version}`.
   - Available only for papers submitted on or after **2023-12-01**, and only when conversion succeeded.
   - A failed conversion returns a non-article page; detect and fall through.
2. **ar5iv**: `https://ar5iv.org/abs/{id}` (redirects to the labs host).
   - Covers older papers (sources roughly through end of 2021, plus ongoing).
   - For papers with multiple revisions, **only v1 is available**. Record this limitation in the result.
   - Historically ~74% full conversion, ~97% partial. Treat partial conversions as usable but flag them.

### Route A (fallback): parse LaTeX source

Used only when both HTML sources fail. Download the source tarball via the `arxiv` library, extract, locate the main `.tex`, and parse with `TexSoup`. Convert section bodies to text with `pylatexenc`.

Known failure modes to handle explicitly (do not assume clean input):
- `\input{}` / `\include{}` splitting content across files. Resolve recursively from the main file.
- `\section` produced by custom macros (`\newcommand`). Best-effort only; flag low confidence.
- Single-file `.gz` vs multi-file tarball vs PDF-only submission (no source). Detect and degrade.
- Main-file detection: scan extracted files for `\documentclass`; if multiple, prefer the one containing `\begin{document}`.

The result records which backend produced the sections via a `SectionBackend` enum so downstream code can reason about confidence.

---

## 4. Architecture

Keep Pydantic models as **data containers**. Orchestration and I/O live in separate, injectable components. This is the core of the flexibility requirement.

```
arxiv_paper/
  __init__.py
  models.py          # Pydantic data models (no I/O)
  ids.py             # arXiv ID parsing/normalization
  paper.py           # ArxivPaper orchestrator (classmethod from_id)
  protocols.py       # interfaces (Protocol/ABC) for all backends
  backends/
    __init__.py
    metadata_arxiv.py    # MetadataFetcher impl using `arxiv`
    sections_html.py     # SectionExtractor impl: native HTML + ar5iv
    sections_latex.py    # SectionExtractor impl: tarball + TexSoup
    math.py              # MathRenderer impls (keep-tex / unicode / strip)
    cache_disk.py        # Cache impl: on-disk by {id}v{version}
  exceptions.py
  tests/
```

### 4.1 Interfaces (protocols.py)

Define narrow `Protocol`s so any backend can be swapped or composed. All fetchers are constructor-injected into `ArxivPaper.from_id` with sensible defaults.

```python
from typing import Protocol, runtime_checkable
from .models import PaperMetadata, Section, ArxivId

@runtime_checkable
class MetadataFetcher(Protocol):
    def fetch(self, arxiv_id: ArxivId) -> PaperMetadata: ...

@runtime_checkable
class SectionExtractor(Protocol):
    # Returns sections plus the backend tag, or None if this extractor
    # cannot handle the paper (caller falls through to the next).
    def extract(self, arxiv_id: ArxivId) -> "ExtractionResult | None": ...

@runtime_checkable
class MathRenderer(Protocol):
    # Transforms a raw LaTeX/MathML fragment into the desired text form.
    def render(self, fragment: str) -> str: ...

@runtime_checkable
class Cache(Protocol):
    def get(self, key: str) -> bytes | None: ...
    def set(self, key: str, value: bytes) -> None: ...
```

`SectionExtractor` returning `None` (rather than raising) is the fallback signal. A `ChainedSectionExtractor` tries a list of extractors in order and returns the first non-`None` result. This makes the native-HTML -> ar5iv -> LaTeX chain a configuration detail, not hard-coded control flow.

### 4.2 Math handling is pluggable

Three `MathRenderer` implementations ship by default; the chosen one is injected:
- `KeepTexRenderer` (default): preserve inline/display math as `$...$` / `$$...$$`. Reversible, safest for a physics audience.
- `UnicodeRenderer`: best-effort unicode via `pylatexenc` (lossy).
- `StripRenderer`: remove math entirely (for plain-text indexing / search).

Downstream code picks per use case without re-fetching.

---

## 5. Data models (models.py)

```python
from enum import Enum
from pathlib import Path
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

class SectionBackend(str, Enum):
    native_html = "native_html"
    ar5iv = "ar5iv"
    latex = "latex"

class ArxivId(BaseModel):
    raw: str
    identifier: str          # normalized, no version (e.g. "2301.12345" or "hep-th/9711200")
    version: int | None      # None if unspecified
    is_old_style: bool

    @property
    def with_version(self) -> str: ...

class Section(BaseModel):
    title: str               # as printed, e.g. "Introduction and Motivation"
    canonical: str | None    # normalized name if matched, e.g. "introduction"
    level: int               # 1=section, 2=subsection, 3=subsubsection
    number: str | None       # "2.1" if recoverable
    text: str                # rendered per the active MathRenderer
    label: str | None        # \label target if recoverable (for cross-refs)
    children: list["Section"] = Field(default_factory=list)

class PaperMetadata(BaseModel):
    arxiv_id: ArxivId
    title: str
    authors: list[str]
    abstract: str
    categories: list[str]
    primary_category: str
    published: datetime
    updated: datetime
    doi: str | None = None
    journal_ref: str | None = None
    comment: str | None = None

class ExtractionResult(BaseModel):
    sections: list[Section]
    backend: SectionBackend
    partial: bool = False    # true if conversion was known-incomplete (e.g. ar5iv partial)
    notes: list[str] = Field(default_factory=list)

class ArxivPaper(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    metadata: PaperMetadata
    sections: list[Section] | None = None
    section_backend: SectionBackend | None = None
    section_partial: bool = False
    source_root: Path | None = None   # extracted tarball dir, if downloaded
```

Use nested `Section.children` for hierarchy. Provide a flattened view via a helper if needed.

---

## 6. Public API (paper.py)

Lazy by default. `from_id` fetches metadata cheaply; sections and source load on demand or eagerly per flags.

```python
class ArxivPaper(BaseModel):
    ...

    @classmethod
    def from_id(
        cls,
        arxiv_id: str,
        *,
        fetch_sections: bool = True,
        fetch_source: bool = False,
        metadata_fetcher: MetadataFetcher | None = None,
        section_extractor: SectionExtractor | None = None,   # defaults to the chained HTML->ar5iv->latex
        math_renderer: MathRenderer | None = None,           # defaults to KeepTexRenderer
        cache: Cache | None = None,                          # defaults to on-disk cache
    ) -> "ArxivPaper":
        """Construct from an ID string. All backends are injectable; defaults
        give the HTML-first hybrid pipeline."""

    def section(self, name: str, *, threshold: float = 80.0) -> Section | None:
        """Fuzzy lookup by canonical name or printed title via rapidfuzz."""

    def has_source(self) -> bool: ...

    def ensure_source(self) -> Path:
        """Download + extract the tarball if not already present; return root."""

    def main_tex(self) -> Path | None:
        """Locate the main .tex file in the extracted source."""

    def to_dict(self) -> dict: ...      # plain serialization (model_dump)
    def to_json(self) -> str: ...
```

Usage examples to satisfy in tests:

```python
# Minimal: metadata + sections via the default hybrid pipeline.
paper = ArxivPaper.from_id("2301.12345")
intro = paper.section("introduction")
print(intro.text if intro else "no intro found")

# Keep math as unicode, no source download.
paper = ArxivPaper.from_id("hep-th/9711200", math_renderer=UnicodeRenderer())

# Force LaTeX-source route and pull the tarball.
from arxiv_paper.backends.sections_latex import LatexSectionExtractor
paper = ArxivPaper.from_id(
    "2401.00001",
    fetch_source=True,
    section_extractor=LatexSectionExtractor(),
)
print(paper.main_tex())

# Metadata only (fast).
meta = ArxivPaper.from_id("2301.12345", fetch_sections=False).metadata
```

---

## 7. ID parsing (ids.py)

Handle both schemes and optional version:
- New style: `2301.12345`, `2301.12345v2`.
- Old style: `hep-th/9711200`, `math.AG/0309136v1`.
- Accept full URLs (`https://arxiv.org/abs/2301.12345`) and bare IDs.

Normalize to `ArxivId`. Raise `InvalidArxivId` on unparseable input. Unit-test against a fixture list covering both schemes, versioned and unversioned, and URL forms.

---

## 8. Section-name normalization

Maintain a configurable alias map (do not hard-code into logic) mapping canonical keys to alias lists:

```python
CANONICAL_SECTIONS = {
    "introduction": ["introduction", "intro", "motivation", "introduction and motivation"],
    "discussion": ["discussion", "discussion and conclusions"],
    "conclusion": ["conclusion", "conclusions", "summary", "concluding remarks"],
    "methods": ["methods", "methodology", "setup", "model"],
    "results": ["results"],
    "related_work": ["related work", "background", "prior work"],
    ...
}
```

`Section.canonical` is filled by stripping leading numbering ("2.1", "II."), lowercasing, then `rapidfuzz` matching against the alias map above a threshold. Expose the map so users can extend it. `paper.section(name)` matches on both `canonical` and printed `title`.

---

## 9. Caching

- Key on `{identifier}v{version}` plus a content-type suffix (`meta`, `html`, `source`).
- Default `DiskCache` under a platform cache dir (e.g. `platformdirs.user_cache_dir("arxiv_paper")`).
- Cache raw bytes (the Atom metadata response, fetched HTML, downloaded tarball), not parsed objects, so parsing logic can change without invalidating fetches.
- Respect arXiv rate limits: the `arxiv` client's delay handles the metadata/source API; for HTML fetches add a small client-side delay and a descriptive `User-Agent`.

---

## 10. Errors (exceptions.py)

Define a small hierarchy so callers can handle precisely:

```python
class ArxivPaperError(Exception): ...
class InvalidArxivId(ArxivPaperError): ...
class MetadataNotFound(ArxivPaperError): ...
class SourceUnavailable(ArxivPaperError): ...     # PDF-only or withdrawn
class SectionExtractionFailed(ArxivPaperError): ...  # all backends returned None
```

Extractors return `None` to signal "cannot handle, try next"; they raise only on unexpected failure. `from_id` raises `SectionExtractionFailed` only when the whole chain yields nothing and `fetch_sections=True`.

---

## 11. Coding-practice requirements

- **Type everything.** Full annotations; `mypy --strict` must pass. Models are Pydantic v2.
- **No I/O in model validators.** Models validate shape only. Fetching lives in backends and the `from_id` orchestrator.
- **Dependency injection over hard-coding.** Every backend is a constructor argument with a default. No backend imports another backend directly; they are composed in `from_id` / `ChainedSectionExtractor`.
- **Fail soft, report clearly.** Prefer returning results with `partial=True` and populated `notes` over raising, except for genuinely unrecoverable states.
- **Determinism in tests.** Record HTTP with `pytest-vcr` / `respx` cassettes so the suite runs offline and is reproducible. Do not hit the live API in CI.
- **Lint/format.** `ruff` for lint + format. Keep functions small and single-purpose.
- **Logging, not prints.** Use the `logging` module; the `arxiv` library already logs under its own logger.
- **Docstrings** on all public methods, with the section-extraction confidence/partial semantics documented.

---

## 12. Test matrix (minimum)

Pick fixed IDs and record cassettes for each:

| Case | Example characteristics | Expected backend |
|---|---|---|
| Modern paper, clean HTML | submitted after 2023-12-01 | `native_html` |
| Older paper, ar5iv available | pre-2022 | `ar5iv` |
| ar5iv partial conversion | known-messy source | `ar5iv`, `partial=True` |
| HTML unavailable, source present | conversion failed | `latex` |
| PDF-only / no source | older scanned or PDF submission | metadata only, `SourceUnavailable` on `ensure_source` |
| Old-style ID | `hep-th/9711200` | any; tests ID parsing |
| Versioned ID | `2301.12345v2` | native HTML at that version |
| Multi-file source with `\input` | split sections | `latex`, sections reassembled |

Also unit-test: ID parsing fixtures, section-name fuzzy matching (including numbered/Roman-numeral prefixes), and each `MathRenderer` on representative fragments.

---

## 13. Implementation order (suggested)

1. `ids.py` + tests (pure, no I/O).
2. `models.py` (no logic).
3. `protocols.py`.
4. `backends/metadata_arxiv.py` using the `arxiv` library; wire `from_id` for metadata-only.
5. `backends/sections_html.py` (native HTML first, then ar5iv) + `ChainedSectionExtractor`.
6. `backends/math.py` renderers.
7. `backends/sections_latex.py` (TexSoup + pylatexenc) as the final fallback.
8. `backends/cache_disk.py`.
9. Section-name normalization + `paper.section()`.
10. Full cassette-backed test matrix; `mypy --strict` and `ruff` clean.
11. Live hep-th validation harness (section 14); iterate until acceptance thresholds are met.

Validate against a handful of the implementer's own arXiv papers before treating the LaTeX fallback as done, since that route is the least reliable.

---

## 14. Live validation harness (hep-th acceptance test)

This is **separate** from the offline cassette suite in section 12. It hits the live arXiv API and HTML hosts to prove the library works end-to-end on real papers, and it is the gate the agent iterates against.

### 14.1 Goal and honest definition of "success"

Run every public function against a real, diverse sample of 10-20 hep-th papers and iterate **by fixing defects in the library** until acceptance thresholds are met.

Critical constraint, non-negotiable: **the agent must not reach the thresholds by weakening assertions, lowering thresholds, skipping papers, catching-and-ignoring errors, or hard-coding expected values.** The only acceptable way to raise a metric is to fix a genuine bug in the library. Some failures are *expected and correct* (e.g. a PDF-only paper raising `SourceUnavailable`); those count as passes, not failures. The harness must distinguish a real defect from legitimate unavailability, and the iteration loop fixes only the former.

### 14.2 Sample selection (must be diverse, not cherry-picked easy cases)

Build the sample **programmatically** from the live category so it is not curated to pass. Use the `arxiv` library with `query="cat:hep-th"` across multiple time windows to guarantee coverage of every section backend and both ID schemes:

- 4-6 **recent** papers (submitted after 2023-12-01): exercises the `native_html` route.
- 4-6 **2015-2021** papers: exercises the `ar5iv` route (and its v1-only limitation).
- 3-5 **pre-2007 old-style IDs** (e.g. `hep-th/97xxxxx`): exercises old-style ID parsing and the `latex`/PDF-only fallbacks. Sample these by date-filtered query, not by typing IDs from memory.
- At least 1 paper known to have **multi-file source** (`\input`/`\include`) if discoverable, and at least 1 **versioned** request (`...v1` vs latest).

Resolve the sample to a concrete list of IDs at the start of a run, **persist that list** (e.g. `validation/sample_ids.json`) with the resolved version and submission date per paper, and reuse it across iterations so runs are comparable. Sampling must be reproducible (fixed seed) but the seed/window must not be tuned to dodge hard papers.

### 14.3 Per-paper checks (all public functions)

For each sampled ID, the harness records a structured result. Checks, with their pass semantics:

| # | Check | Pass condition | Legitimate-failure (counts as pass) |
|---|---|---|---|
| 1 | `ArxivId` parse | Round-trips; `with_version` well-formed | none |
| 2 | Metadata fetch | `title`, `authors` (>=1), `abstract` (non-empty), `primary_category` populated; `primary_category` starts with `hep-th` or a cross-list | none |
| 3 | Section extraction | >=1 `Section` returned; `backend` set; if `partial`, `notes` explains why | All backends genuinely unavailable -> `SectionExtractionFailed`, recorded as `expected_unavailable` |
| 4 | Section sanity | Concatenated section text length is a reasonable fraction of the abstract+body; no section has empty `title` | Known-partial ar5iv conversions may trip the ratio -> record, do not fail |
| 5 | `paper.section("introduction")` | Returns a section whose `canonical`/`title` plausibly matches, **when** an intro-like heading exists in the extracted sections | Paper genuinely has no intro heading -> `None` is correct |
| 6 | `paper.section("discussion")` / `("conclusion")` | Same semantics as #5 | absent heading -> `None` is correct |
| 7 | Source: `has_source()` / `ensure_source()` / `main_tex()` | If source exists: extracts, `main_tex()` finds a file containing `\documentclass` + `\begin{document}` | PDF-only/withdrawn -> `SourceUnavailable` raised = pass |
| 8 | Math renderers | `KeepTexRenderer`, `UnicodeRenderer`, `StripRenderer` each run over a sampled section without raising; keep-tex output still contains `$`/math when input had math | none (must not raise) |
| 9 | Serialization | `to_dict()` / `to_json()` round-trip; `ArxivPaper(**model_dump())` reconstructs equal model | none |

Per-paper record schema (write to `validation/results.json`):

```json
{
  "arxiv_id": "hep-th/9711200",
  "resolved_version": 3,
  "submitted": "1997-11-27",
  "section_backend": "ar5iv",
  "section_partial": true,
  "checks": {
    "id_parse": "pass",
    "metadata": "pass",
    "sections": "pass",
    "section_sanity": "pass",
    "lookup_intro": "pass",
    "lookup_discussion": "none_expected",
    "source": "expected_unavailable",
    "math_renderers": "pass",
    "serialization": "pass"
  },
  "notes": ["ar5iv reports partial conversion; 2 equations dropped"],
  "failures": []
}
```

Each check resolves to one of: `pass`, `fail` (real defect), `expected_unavailable` / `none_expected` (legitimate, counts toward success), or `error` (unhandled exception = always a defect).

### 14.4 Acceptance thresholds (aggregate)

Computed over the sample, counting `expected_unavailable` / `none_expected` as passes:

- ID parse, math renderers, serialization: **100%** (no legitimate reason to fail).
- Metadata fetch: **100%** (every live hep-th paper has metadata).
- Section extraction succeeds on **>= 85%** of papers; across the whole sample **all three backends** (`native_html`, `ar5iv`, `latex`) must each be exercised at least once, proving the fallback chain works rather than one route carrying everything.
- `paper.section()` lookup: correct result (matched section or correct `None`) on **>= 90%** of papers where an intro/discussion/conclusion heading is present in the extracted sections.
- Source handling: for every paper, either source extracts and `main_tex()` succeeds, **or** `SourceUnavailable` is raised cleanly. Unhandled exceptions: **0**.
- Total unhandled `error` results across all checks: **0**.

If a threshold cannot be met because of a genuine upstream limitation (e.g. ar5iv only serving v1, a specific paper's broken conversion), that must be **documented in the final report as a known limitation**, not hidden by adjusting the threshold. Reducing a threshold requires an explicit written justification in the report and is a last resort, not a shortcut.

### 14.5 Iteration protocol

1. Resolve and persist the sample (14.2).
2. Run the harness; write `validation/results.json` and a human-readable `validation/report.md`.
3. Triage every `fail` and `error`:
   - **Real defect** (parser bug, bad fallback logic, crash, wrong ID handling) -> fix the library.
   - **Legitimate unavailability** -> reclassify to `expected_unavailable` / `none_expected` only if the harness logic was wrong about expectations; document why.
4. Re-run. Repeat until thresholds in 14.4 hold.
5. Cap: **8 iterations.** If thresholds are not met by then, stop and write a report listing remaining failures, the suspected root cause of each, and whether each is a library defect or an upstream limitation. Do not silently pass.

Guardrails the agent must respect during iteration:
- Do not edit the harness to make checks weaker or to skip papers (changing the harness is allowed only to *correct* a wrong expectation, with a note explaining it).
- Do not catch broad exceptions in the library purely to suppress them; handle specific, understood cases.
- Do not pin the sample to a list known to be easy. The sample comes from the live category query each fresh run, with persistence only within an iteration cycle for comparability.
- The diff that achieves a passing run must be reviewable: real fixes to `ids.py`, the extractors, renderers, etc., not test/threshold edits.

### 14.6 Harness location and invocation

- Place under `validation/` (not `tests/`), so the offline CI suite stays fast and deterministic and this live suite is opt-in.
- Mark live tests with `@pytest.mark.live`; exclude from default `pytest` via config, run with `uv run pytest -m live` or a dedicated `uv run python -m validation.run`.
- Respect rate limits: rely on the `arxiv` client delay, add a client-side delay for HTML fetches, set a descriptive `User-Agent`, and cache fetched bytes (section 9) so re-runs across iterations do not re-hammer the API.
- The final deliverable of this section is a committed `validation/report.md` summarizing the sample, per-paper outcomes, which backend served each paper, aggregate metrics against thresholds, and any documented known limitations.
