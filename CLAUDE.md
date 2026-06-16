# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a Python library (`arxiv_paper`) that, given an arXiv ID, returns a single object exposing paper metadata, LaTeX source, and parsed sections. The full implementation spec lives in [arxiv_paper_spec.md](arxiv_paper_spec.md).

## Setup

```bash
uv init arxiv_paper
cd arxiv_paper
uv add arxiv selectolax lxml texsoup pylatexenc rapidfuzz httpx pydantic platformdirs
uv add --dev pytest pytest-vcr respx ruff mypy
```

## Commands

```bash
uv run pytest                        # offline cassette suite only
uv run pytest -m live                # live validation harness (hits real arXiv API)
uv run python -m validation.run      # alternative live harness entry point
uv run ruff check src/               # lint
uv run ruff format src/              # format
uv run mypy --strict src/            # type check (must pass clean)
```

Run a single test: `uv run pytest tests/test_ids.py::test_old_style_id -v`

## Architecture

The library is intentionally split into **data models** and **injectable backends** — they must never be mixed:

- `models.py` — Pydantic v2 data containers only. No I/O, no fetching in validators.
- `protocols.py` — `Protocol` definitions for `MetadataFetcher`, `SectionExtractor`, `MathRenderer`, `Cache`. Every external dependency is behind one of these interfaces.
- `paper.py` — `ArxivPaper.from_id()` orchestrator. Accepts all backends as constructor arguments with sensible defaults. Backends are composed here, never imported into each other.
- `ids.py` — ID parsing/normalization for both new-style (`2301.12345`) and old-style (`hep-th/9711200`) formats, with optional version suffix and full URL acceptance.
- `backends/` — concrete implementations, one concern per file:
  - `metadata_arxiv.py` — wraps `lukasschwab/arxiv.py` (v3.x)
  - `sections_html.py` — HTML-first extraction: tries native `arxiv.org/html/{id}v{ver}` (papers after 2023-12-01 only), falls back to `ar5iv.org/abs/{id}` (v1 only, may be partial)
  - `sections_latex.py` — tarball download → TexSoup parse → pylatexenc render; handles `\input`/`\include` recursion, multi-file source, single-file `.gz`
  - `math.py` — three `MathRenderer` impls: `KeepTexRenderer` (default, preserves `$...$`), `UnicodeRenderer` (lossy via pylatexenc), `StripRenderer`
  - `cache_disk.py` — caches raw bytes (not parsed objects) keyed by `{id}v{version}+type`
- `exceptions.py` — `ArxivPaperError` hierarchy: `InvalidArxivId`, `MetadataNotFound`, `SourceUnavailable`, `SectionExtractionFailed`

### Fallback chain

`ChainedSectionExtractor` tries a list of `SectionExtractor`s in order; each returns `None` to signal "cannot handle" (fall through) or raises on unexpected failure. The default chain is: `HtmlSectionExtractor` → `Ar5ivSectionExtractor` → `LatexSectionExtractor`. Results carry a `SectionBackend` enum and `partial: bool` + `notes: list[str]` for transparency.

### Section lookup

`paper.section(name)` does fuzzy matching via `rapidfuzz` against `Section.canonical` (normalized) and printed `title`. The canonical map (`CANONICAL_SECTIONS`) is data, not logic — keep it in a separate config dict so callers can extend it.

## Key Constraints

- **`mypy --strict` must pass.** Full annotations everywhere.
- **No I/O in Pydantic validators.** Fetching lives only in backends and `from_id`.
- **Backends do not import each other.** Composition happens in `from_id` / `ChainedSectionExtractor`.
- **Extractors return `None`, not raise, to signal "skip me".** Only raise on genuine errors.
- **Log with `logging`, never `print`.**
- **Cache raw bytes**, not parsed objects — parsing logic changes, fetched bytes don't.
- **Rate limiting**: the `arxiv` client handles its own delay; add a client-side delay + descriptive `User-Agent` for HTML fetches.

## Testing

**Offline suite** (`tests/`): all HTTP recorded via `pytest-vcr` / `respx` cassettes. Must run fully offline and reproducibly. Cover: ID parsing fixtures (both schemes, versioned, URL), section-name fuzzy matching with numbered/Roman-numeral prefixes, each `MathRenderer` on representative fragments, and the 8 paper scenarios in the spec (§12).

**Live validation harness** (`validation/`): marked `@pytest.mark.live`, excluded from default `pytest` run. Hits real arXiv API against 10-20 hep-th papers spanning all three backend routes. Persists resolved sample to `validation/sample_ids.json`; writes results to `validation/results.json` and `validation/report.md`. Acceptance thresholds (§14.4): 100% on ID parse/math/serialization/metadata; ≥85% section extraction with all three backends exercised; ≥90% correct `section()` lookup; 0 unhandled exceptions. Max 8 iterations; do not weaken assertions to hit thresholds — fix library defects instead.

## Implementation Order

Follow §13 of the spec: `ids.py` → `models.py` → `protocols.py` → `metadata_arxiv.py` → `sections_html.py` + `ChainedSectionExtractor` → `math.py` → `sections_latex.py` → `cache_disk.py` → section normalization + `paper.section()` → cassette test matrix → live harness.
