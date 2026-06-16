# arxiv_paper — API Reference

A Python library that, given an arXiv ID, returns a single object exposing
paper metadata, extracted sections, and (optionally) the raw LaTeX source.

---

## Quick start

```python
from arxiv_paper import ArxivPaper

paper = ArxivPaper.from_id("2301.12345")

print(paper.metadata.title)
print(paper.metadata.authors)

intro = paper.section("introduction")
if intro:
    print(intro.text)

paper.to_json()   # full serialisation
```

For a **metadata-only** fetch (fast, no HTML/source download):

```python
paper = ArxivPaper.from_id("hep-th/9711200", fetch_sections=False)
```

---

## Installation

```bash
uv add arxiv selectolax lxml texsoup pylatexenc rapidfuzz httpx pydantic platformdirs
```

---

## `ArxivPaper`

The primary public class.  Inherits from `models.ArxivPaper` (a Pydantic
`BaseModel`) and adds behaviour.

### Class method: `from_id`

```python
ArxivPaper.from_id(
    arxiv_id: str,
    *,
    fetch_sections: bool = True,
    fetch_source:   bool = False,
    metadata_fetcher:   MetadataFetcher | None = None,
    section_extractor:  SectionExtractor | None = None,
    math_renderer:      MathRenderer | None = None,
    cache:              Cache | None = None,
    canonical_threshold: float = 80.0,
) -> ArxivPaper
```

The single entry point for the library.  Accepted ID forms:

| Form | Example |
|------|---------|
| New-style bare | `"2301.12345"` |
| New-style with version | `"2301.12345v2"` |
| Old-style bare | `"hep-th/9711200"` |
| Old-style with version | `"hep-th/9711200v3"` |
| Full arXiv URL | `"https://arxiv.org/abs/2301.12345"` |
| HTML URL | `"https://arxiv.org/html/2301.12345v1"` |
| ar5iv URL | `"https://ar5iv.org/abs/2301.12345"` |

**Parameters**

| Parameter | Default | Description |
|-----------|---------|-------------|
| `arxiv_id` | — | Any accepted ID form (see table above). |
| `fetch_sections` | `True` | Run the section-extraction pipeline.  Set `False` for fast metadata-only. |
| `fetch_source` | `False` | Also download and extract the LaTeX source tarball. |
| `metadata_fetcher` | `ArxivMetadataFetcher()` | Override the metadata backend.  **Share one instance across many calls** to avoid 429 rate-limit errors. |
| `section_extractor` | `ChainedSectionExtractor(...)` | Override the section pipeline.  Defaults to NativeHtml → Ar5iv → Latex. |
| `math_renderer` | `KeepTexRenderer()` | Controls how math in section text is rendered.  See [Math renderers](#math-renderers). |
| `cache` | `DiskCache()` | On-disk byte cache.  Pass an explicit `DiskCache(cache_dir=...)` to change location; pass `None` to disable. |
| `canonical_threshold` | `80.0` | Minimum fuzzy-match score (0–100) for assigning canonical section keys. |

**Raises**

| Exception | When |
|-----------|------|
| `InvalidArxivId` | `arxiv_id` cannot be parsed. |
| `MetadataNotFound` | The API returns no record. |
| `SectionExtractionFailed` | All extractors returned `None` and `fetch_sections=True`. |

**Bulk-fetch pattern** (avoids 429 errors):

```python
from arxiv_paper import ArxivPaper
from arxiv_paper.backends.metadata_arxiv import ArxivMetadataFetcher

fetcher = ArxivMetadataFetcher()   # one shared instance
for arxiv_id in id_list:
    paper = ArxivPaper.from_id(arxiv_id, metadata_fetcher=fetcher)
```

---

### Instance attributes

| Attribute | Type | Description |
|-----------|------|-------------|
| `metadata` | `PaperMetadata` | Always populated after `from_id`. |
| `sections` | `list[Section] \| None` | Top-level sections; `None` until extracted. |
| `section_backend` | `SectionBackend \| None` | Which extractor produced the sections. |
| `section_partial` | `bool` | `True` if the extraction was known-incomplete (e.g. ar5iv partial conversion). |
| `source_root` | `Path \| None` | Directory of the extracted tarball; `None` until `ensure_source()`. |

---

### Instance methods

#### `section(name, *, threshold=80.0) → Section | None`

Find a section by name using fuzzy matching.  Searches the full section tree
(subsections included) depth-first.

```python
intro   = paper.section("introduction")
methods = paper.section("methods", threshold=70)
conc    = paper.section("concluding remarks")
```

Matching order:
1. Canonical key match (`section.canonical == resolved_key`).
2. Fuzzy title match (`WRatio(name, section.title) ≥ threshold`).

Leading numbers and Roman numerals are stripped before matching, so
`"3. Discussion and Conclusions"` matches `"discussion"`.

Returns `None` if no section qualifies.

---

#### `has_source() → bool`

Return `True` if the LaTeX source has already been downloaded to `source_root`.

---

#### `ensure_source() → Path`

Download and extract the LaTeX source tarball; return the root directory.

Idempotent — if the source is already present (`has_source()` is `True`),
returns immediately without a network call.

```python
src_dir = paper.ensure_source()
print(list(src_dir.iterdir()))
```

**Raises** `SourceUnavailable` for PDF-only papers, withdrawn papers, or network errors.

---

#### `main_tex() → Path | None`

Return the path to the main `.tex` file inside `source_root`, or `None` if the
source has not been downloaded or no LaTeX entry-point is found.

```python
main = paper.main_tex()
if main:
    print(main.read_text()[:500])
```

---

#### `to_dict() → dict`

Serialise the paper to a plain Python dict (all values JSON-safe).

---

#### `to_json() → str`

Serialise the paper to a pretty-printed JSON string.

---

## Data models

### `PaperMetadata`

```python
class PaperMetadata(BaseModel):
    arxiv_id:         ArxivId
    title:            str
    authors:          list[str]    # full name strings
    abstract:         str
    categories:       list[str]    # all category tags, e.g. ["hep-th", "gr-qc"]
    primary_category: str
    published:        datetime     # date of first submission
    updated:          datetime     # date of most recent revision
    doi:              str | None
    journal_ref:      str | None
    comment:          str | None
```

---

### `ArxivId`

```python
class ArxivId(BaseModel):
    raw:          str        # original string as supplied
    identifier:   str        # normalised, no version: "2301.12345"
    version:      int | None # None if unspecified
    is_old_style: bool       # True for archive/YYMMNNN format
```

**Properties**

| Property | Returns |
|----------|---------|
| `with_version` | `"2301.12345v2"` (appends `v{n}` when version is known) |
| `versioned_for_html` | Same but defaults to `v1` when version is `None` |

---

### `Section`

```python
class Section(BaseModel):
    title:     str            # printed heading, e.g. "Introduction"
    canonical: str | None     # normalised key, e.g. "introduction"
    level:     int            # 1=section, 2=subsection, 3=subsubsection
    number:    str | None     # "2.1" if recoverable
    text:      str            # body text (math rendered per MathRenderer)
    label:     str | None     # LaTeX \label or HTML id
    children:  list[Section]  # nested subsections
```

**Method**

`section.flat() → list[Section]`  — depth-first flat list of this section and all descendants.

---

### `ExtractionResult`

Returned by `SectionExtractor.extract()`; consumed internally by `from_id`.

```python
class ExtractionResult(BaseModel):
    sections: list[Section]
    backend:  SectionBackend
    partial:  bool            # True if conversion was known-incomplete
    notes:    list[str]       # human-readable caveats
```

---

### `SectionBackend`  *(StrEnum)*

| Value | Source |
|-------|--------|
| `"native_html"` | `arxiv.org/html/{id}v{ver}` — post-2023-12-01 papers |
| `"ar5iv"` | `ar5iv.org/abs/{id}` — older papers, v1 only |
| `"latex"` | Source tarball + TexSoup — fallback |

---

## Exceptions

All exceptions inherit from `ArxivPaperError`, so you can catch them at any granularity.

```python
from arxiv_paper.exceptions import (
    ArxivPaperError,          # base — catches everything
    InvalidArxivId,           # bad ID string
    MetadataNotFound,         # API returned no record
    SourceUnavailable,        # PDF-only, withdrawn, or network error
    SectionExtractionFailed,  # all extractors returned None
)
```

---

## Protocols (swappable backends)

Every external dependency sits behind a `typing.Protocol`.  Pass any object
matching the interface to `from_id()`.

### `MetadataFetcher`

```python
class MetadataFetcher(Protocol):
    def fetch(self, arxiv_id: ArxivId) -> PaperMetadata: ...
```

**Default implementation:** `ArxivMetadataFetcher(delay_seconds=5.0)`

### `SectionExtractor`

```python
class SectionExtractor(Protocol):
    def extract(self, arxiv_id: ArxivId) -> ExtractionResult | None: ...
```

Return `None` to signal "I cannot handle this paper — try the next extractor."
Only raise for genuine unexpected failures.

**Default implementations:** `NativeHtmlSectionExtractor`, `Ar5ivSectionExtractor`,
`LatexSectionExtractor`, `ChainedSectionExtractor`.

### `MathRenderer`

```python
class MathRenderer(Protocol):
    def render(self, fragment: str) -> str: ...
```

Applied to every `Section.text` after extraction.

### `Cache`

```python
class Cache(Protocol):
    def get(self, key: str) -> bytes | None: ...
    def set(self, key: str, value: bytes) -> None: ...
```

**Default implementation:** `DiskCache` — stores raw bytes under the platform user-cache directory.

---

## Math renderers

| Class | Behaviour |
|-------|-----------|
| `KeepTexRenderer` | **Default.** Preserve `$...$` / `$$...$$` unchanged. |
| `UnicodeRenderer` | Convert via `pylatexenc` (lossy; best-effort). |
| `StripRenderer` | Remove all inline and display math. |

```python
from arxiv_paper.backends.math import UnicodeRenderer, StripRenderer

paper = ArxivPaper.from_id("2301.12345", math_renderer=UnicodeRenderer())
```

---

## Section-name normalisation

`paper.section(name)` resolves aliases and strips numbering before matching.
The canonical alias map lives in `arxiv_paper/section_map.py` and can be extended:

```python
from arxiv_paper.normalization import _build_alias_map, fuzzy_lookup

my_map = _build_alias_map(extra={
    "my_topic": ["my special section", "topic overview"],
})
section = fuzzy_lookup("my special section", paper.sections, alias_map=my_map)
```

**Built-in canonical keys and sample aliases**

| Canonical key | Sample aliases |
|---------------|----------------|
| `introduction` | "intro", "motivation", "introduction and motivation" |
| `related_work` | "related work", "background", "prior work", "literature review" |
| `methods` | "methods", "methodology", "setup", "model", "formalism" |
| `results` | "results", "experiments", "numerical results", "findings" |
| `discussion` | "discussion", "discussion and conclusions", "discussion and outlook" |
| `conclusion` | "conclusion", "conclusions", "summary", "concluding remarks", "outlook" |
| `appendix` | "appendix", "appendices", "supplementary material" |
| `acknowledgements` | "acknowledgements", "acknowledgments" |
| `references` | "references", "bibliography" |

---

## Caching

Raw bytes (HTML, source tarballs) are cached on disk, not parsed objects —
so the cache stays valid across library version upgrades.

Cache keys follow the pattern `{identifier}v{version}+{type}`:

| Content | Key example |
|---------|-------------|
| Native HTML | `2301.12345v1+native_html` |
| ar5iv HTML | `2301.12345+ar5iv` |
| Source tarball | `2301.12345v1+source` |

**Default location** (platform-specific):

| Platform | Path |
|----------|------|
| Linux | `~/.cache/arxiv_paper/` |
| macOS | `~/Library/Caches/arxiv_paper/` |
| Windows | `%LOCALAPPDATA%\arxiv_paper\Cache\` |

Override:

```python
from arxiv_paper.backends.cache_disk import DiskCache
from pathlib import Path

paper = ArxivPaper.from_id("2301.12345", cache=DiskCache(Path("/my/cache")))
```

Disable:

```python
paper = ArxivPaper.from_id("2301.12345", cache=None)  # no caching
```

---

## Section extraction pipeline

```
ArxivPaper.from_id()
    └── ChainedSectionExtractor.extract()
            ├── NativeHtmlSectionExtractor   → arxiv.org/html/{id}v{ver}
            │       returns None if no <article> tag (failed conversion)
            ├── Ar5ivSectionExtractor         → ar5iv.org/abs/{id}
            │       returns None if no <article> tag
            └── LatexSectionExtractor         → arxiv.org/src/{id}
                    ├── TexSoup (skip_envs mode)
                    ├── TexSoup (tolerance=1 mode)
                    └── regex fallback (_extract_sections_regex)
```

Each extractor returns `None` to signal "cannot handle" — the chain moves on.
Results carry `SectionBackend`, `partial`, and `notes` for transparency.

---

## ID parsing

```python
from arxiv_paper.ids import parse_arxiv_id

parsed = parse_arxiv_id("https://arxiv.org/abs/2301.12345v2")
parsed.identifier      # "2301.12345"
parsed.version         # 2
parsed.is_old_style    # False
parsed.with_version    # "2301.12345v2"
```

Raises `InvalidArxivId` on unrecognised input.

---

## Rate limiting

The library adds politeness delays at every outbound call:

| Call type | Delay | Enforced by |
|-----------|-------|-------------|
| arXiv metadata API | 5 s between requests | `arxiv.Client(delay_seconds=5)` |
| HTML fetch (ar5iv / native) | 0.5 s per request | `sections_html._fetch_html` |
| Source tarball download | 0.5 s per request | `LatexSectionExtractor._download_source` |

**Avoid 429 errors in bulk runs** by sharing one `ArxivMetadataFetcher` instance:

```python
fetcher = ArxivMetadataFetcher(delay_seconds=5)
for arxiv_id in ids:
    paper = ArxivPaper.from_id(arxiv_id, metadata_fetcher=fetcher)
```

On 429, `ArxivMetadataFetcher` automatically retries with backoff delays of
10 s, 30 s, 60 s, and 120 s before raising `MetadataNotFound`.

---

## Testing

```bash
uv run pytest              # offline cassette suite (no network)
uv run pytest -m live      # live harness against real arXiv API
uv run pytest tests/test_ids.py::test_parse_valid -v   # single test
```

---

## Corpus download script

`scripts/download_corpus.py` downloads and processes a configurable number of
hep-th papers into a SQLite database with full metadata and sections.

```bash
uv run python scripts/download_corpus.py              # 3000 papers → corpus.db
uv run python scripts/download_corpus.py -n 500       # 500 papers
uv run python scripts/download_corpus.py --metadata-only  # fast, no section extraction
uv run python scripts/download_corpus.py --resume     # continue an interrupted run
```

**Database schema** (`corpus.db`):

| Column | Type | Description |
|--------|------|-------------|
| `arxiv_id` | TEXT PK | e.g. `"2301.12345v1"` |
| `identifier` | TEXT | Normalised, no version |
| `version` | INTEGER | `NULL` if unspecified |
| `is_old_style` | INTEGER | 0/1 |
| `title` | TEXT | |
| `abstract` | TEXT | |
| `authors` | TEXT | JSON array of strings |
| `categories` | TEXT | JSON array |
| `primary_category` | TEXT | |
| `published` | TEXT | ISO-8601 |
| `updated` | TEXT | ISO-8601 |
| `doi` | TEXT | |
| `journal_ref` | TEXT | |
| `section_backend` | TEXT | `"native_html"` / `"ar5iv"` / `"latex"` / `NULL` |
| `section_partial` | INTEGER | 0/1 |
| `sections` | TEXT | JSON array of Section objects |
| `extraction_notes` | TEXT | JSON array of strings |
| `fetch_status` | TEXT | `"ok"` / `"no_sections"` / `"error"` |
| `error_msg` | TEXT | Set when `fetch_status = "error"` |
| `fetched_at` | TEXT | ISO-8601 UTC |

Quick query examples:

```python
import sqlite3, json

conn = sqlite3.connect("corpus.db")

# All papers with sections extracted via LaTeX backend
rows = conn.execute(
    "SELECT arxiv_id, title FROM papers WHERE section_backend='latex'"
).fetchall()

# Sections for a specific paper
row = conn.execute(
    "SELECT sections FROM papers WHERE arxiv_id=?", ("2301.12345v1",)
).fetchone()
sections = json.loads(row[0])
print(sections[0]["title"], sections[0]["text"][:200])
```
