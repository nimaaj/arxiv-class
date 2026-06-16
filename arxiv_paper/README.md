# arxiv-paper

A Python library that, given an arXiv ID, returns a single object exposing paper metadata, structured sections, and optional LaTeX source.

```python
from arxiv_paper import ArxivPaper

paper = ArxivPaper.from_id("2301.12345")

print(paper.metadata.title)
print(paper.metadata.authors)

intro = paper.section("introduction")
print(intro.text)
```

## Features

- **Flexible ID parsing** — new-style (`2301.12345`), old-style (`hep-th/9711200`), versioned, and full arXiv URLs
- **Hybrid section extraction** with automatic fallback:
  1. Native arXiv HTML (`arxiv.org/html/`) — post-2023 papers
  2. ar5iv (`ar5iv.org`) — older papers
  3. LaTeX source tarball + TexSoup — last resort
- **Fuzzy section lookup** — `paper.section("intro")`, `paper.section("concluding remarks")`, Roman-numeral prefixes stripped automatically
- **Pluggable backends** — swap metadata fetcher, section extractor, math renderer, or cache via constructor injection
- **On-disk cache** — raw bytes cached per paper so repeated calls never re-fetch
- **Corpus download script** — bulk-download thousands of papers to a SQLite database with rate-limit handling
- **Interactive corpus explorer** — Streamlit dashboard for browsing and visualising the database

## Installation

```bash
# Clone and install with uv
git clone https://github.com/nimaaj/arxiv-paper.git
cd arxiv-paper
uv sync
```

Dependencies are managed by `uv`; see `pyproject.toml`.

## Quick start

```python
from arxiv_paper import ArxivPaper

# Fetch metadata + sections (default)
paper = ArxivPaper.from_id("hep-th/9711200")
print(paper.section_backend)           # "ar5iv"
print(paper.metadata.primary_category) # "hep-th"

# Metadata only (fast, no HTML/source download)
paper = ArxivPaper.from_id("2301.12345", fetch_sections=False)

# Custom math rendering
from arxiv_paper.backends.math import UnicodeRenderer
paper = ArxivPaper.from_id("2301.12345", math_renderer=UnicodeRenderer())

# Bulk fetch — share one fetcher to avoid 429 rate-limit errors
from arxiv_paper.backends.metadata_arxiv import ArxivMetadataFetcher
fetcher = ArxivMetadataFetcher()
papers = [ArxivPaper.from_id(id_, metadata_fetcher=fetcher) for id_ in id_list]

# Serialise
paper.to_json()
paper.to_dict()
```

## Corpus tools

### Download a corpus

```bash
# Download 3000 hep-th papers into corpus.db
uv run python scripts/download_corpus.py

# Adjust count or output path
uv run python scripts/download_corpus.py -n 500 -o my.db

# Metadata-only (fast)
uv run python scripts/download_corpus.py --metadata-only

# Resume an interrupted run
uv run python scripts/download_corpus.py --resume
```

### Explore interactively

```bash
uv run streamlit run scripts/explore.py
# Optional: point at a different database
uv run streamlit run scripts/explore.py -- --db /path/to/other.db
```

Opens a dashboard with:
- **Overview** — papers per year, backend distribution, category breakdown, section statistics
- **Browse Papers** — searchable table with per-paper section tree viewer
- **Section Analysis** — canonical key frequencies, text-length distributions, backend quality comparison

### Ad-hoc analysis

```bash
uv run jupyter lab notebooks/explore.ipynb
```

## Development

```bash
uv run pytest                  # offline test suite
uv run pytest -m live          # live arXiv API harness
uv run ruff check src/         # lint
uv run ruff format src/        # format
uv run mypy --strict src/      # type check
```

## Documentation

See [`docs/api.md`](docs/api.md) for the full API reference covering all classes, methods, backends, protocols, and configuration options.

## Architecture

```
src/arxiv_paper/
├── paper.py          # ArxivPaper.from_id() — public entry point
├── models.py         # Pydantic data containers (no I/O)
├── ids.py            # ID parsing (new-style, old-style, URLs)
├── protocols.py      # Protocol interfaces for all backends
├── normalization.py  # Fuzzy section-name matching
├── section_map.py    # Canonical section alias map (data, not logic)
├── exceptions.py     # ArxivPaperError hierarchy
└── backends/
    ├── metadata_arxiv.py   # MetadataFetcher via arxiv.py
    ├── sections_html.py    # NativeHtml + Ar5iv + ChainedSectionExtractor
    ├── sections_latex.py   # LaTeX tarball + TexSoup fallback
    ├── math.py             # KeepTex / Unicode / Strip renderers
    └── cache_disk.py       # On-disk byte cache
```
