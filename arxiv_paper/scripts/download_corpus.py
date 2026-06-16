#!/usr/bin/env python3
"""Download and process arXiv hep-th papers into a SQLite corpus database.

Usage
-----
    uv run python scripts/download_corpus.py                  # 3000 papers, corpus.db
    uv run python scripts/download_corpus.py -n 500 -o my.db  # 500 papers
    uv run python scripts/download_corpus.py --resume          # continue interrupted run
    uv run python scripts/download_corpus.py --metadata-only   # skip section extraction

Rate limiting
-------------
The script respects arXiv's policies:
  - arXiv metadata API : 3 s between requests (enforced by arxiv.Client)
  - HTML fetches (ar5iv / native HTML) : 1 s between requests (library default) + 0.5 s extra
  - Source downloads    : 2 s cooldown after each tarball fetch
  - Per-paper pause     : configurable --paper-delay (default 2 s after full processing)

At defaults, 3000 papers = roughly 4-7 hours depending on section-extraction hit rate.

The run is fully resumable: papers already in the DB are skipped, so you can Ctrl-C and
restart without re-hitting the API.
"""
from __future__ import annotations

import argparse
import json
import logging
import signal
import sqlite3
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator

import arxiv

# Add src/ to path when run as script
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from arxiv_paper.backends.cache_disk import DiskCache
from arxiv_paper.backends.metadata_arxiv import ArxivMetadataFetcher
from arxiv_paper.exceptions import (
    MetadataNotFound,
    SectionExtractionFailed,
    SourceUnavailable,
)
from arxiv_paper.paper import ArxivPaper

# ──────────────────────────────────────────────────────
# Logging
# ──────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("download_corpus")
logging.getLogger("arxiv_paper").setLevel(logging.WARNING)
logging.getLogger("arxiv").setLevel(logging.WARNING)
logging.getLogger("pylatexenc").setLevel(logging.ERROR)
logging.getLogger("httpx").setLevel(logging.WARNING)

# ──────────────────────────────────────────────────────
# Schema
# ──────────────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    arxiv_id        TEXT PRIMARY KEY,   -- e.g. "2301.12345v1"
    identifier      TEXT NOT NULL,       -- normalised, no version
    version         INTEGER,
    is_old_style    INTEGER NOT NULL,    -- 0/1
    title           TEXT,
    abstract        TEXT,
    authors         TEXT,               -- JSON array of strings
    categories      TEXT,               -- JSON array
    primary_category TEXT,
    published       TEXT,               -- ISO-8601
    updated         TEXT,
    doi             TEXT,
    journal_ref     TEXT,
    comment         TEXT,
    section_backend TEXT,               -- 'native_html' | 'ar5iv' | 'latex' | NULL
    section_partial INTEGER,            -- 0/1
    sections        TEXT,               -- JSON array of Section objects
    extraction_notes TEXT,              -- JSON array of notes
    fetch_status    TEXT NOT NULL,      -- 'ok' | 'no_sections' | 'error'
    error_msg       TEXT,
    fetched_at      TEXT NOT NULL       -- ISO-8601 UTC
);

CREATE TABLE IF NOT EXISTS run_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    target      INTEGER,
    inserted    INTEGER DEFAULT 0,
    skipped     INTEGER DEFAULT 0,
    errors      INTEGER DEFAULT 0,
    args        TEXT
);

CREATE INDEX IF NOT EXISTS idx_primary_category ON papers (primary_category);
CREATE INDEX IF NOT EXISTS idx_published        ON papers (published);
CREATE INDEX IF NOT EXISTS idx_section_backend  ON papers (section_backend);
CREATE INDEX IF NOT EXISTS idx_fetch_status     ON papers (fetch_status);
"""

# ──────────────────────────────────────────────────────
# Date windows for temporal diversity
# Papers are sampled from each window proportionally.
# ──────────────────────────────────────────────────────
DATE_WINDOWS: list[tuple[str, str, str]] = [
    # (label, start YYYYMMDD, end YYYYMMDD)
    ("2024-2026 (native_html era)",   "20240101", "20260531"),
    ("2021-2023 (transition)",        "20210101", "20231130"),
    ("2017-2020 (ar5iv era)",         "20170101", "20201231"),
    ("2013-2016 (ar5iv era)",         "20130101", "20161231"),
    ("2008-2012 (ar5iv sparse)",      "20080101", "20121231"),
    ("pre-2007 (old-style IDs)",      "19910101", "20071231"),
]


# ──────────────────────────────────────────────────────
# Database helpers
# ──────────────────────────────────────────────────────
@contextmanager
def open_db(path: Path) -> Generator[sqlite3.Connection, None, None]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    conn.commit()
    try:
        yield conn
    finally:
        conn.commit()
        conn.close()


def already_fetched(conn: sqlite3.Connection, arxiv_id: str) -> bool:
    # Only skip papers that were successfully processed — retry errors (e.g. past 429s)
    row = conn.execute(
        "SELECT 1 FROM papers WHERE arxiv_id = ? AND fetch_status != 'error'",
        (arxiv_id,),
    ).fetchone()
    return row is not None


def insert_paper(conn: sqlite3.Connection, row: dict) -> None:
    cols = ", ".join(row.keys())
    placeholders = ", ".join("?" for _ in row)
    conn.execute(
        f"INSERT OR REPLACE INTO papers ({cols}) VALUES ({placeholders})",
        list(row.values()),
    )
    conn.commit()


# ──────────────────────────────────────────────────────
# ID collection
# ──────────────────────────────────────────────────────
_COLLECT_BACKOFFS = (30, 60, 120, 300)


def _collect_window(
    label: str,
    query: str,
    per_window: int,
    arxiv_client: arxiv.Client,
    seen: set[str],
) -> list[str]:
    """Collect IDs from one date window with 429-aware retry backoff."""
    search = arxiv.Search(
        query=query,
        max_results=per_window * 3,
        sort_by=arxiv.SortCriterion.SubmittedDate,
    )
    for attempt, backoff in enumerate([0] + list(_COLLECT_BACKOFFS)):
        if backoff:
            log.warning(
                "429 during collection — waiting %ds before retry %d/%d (window: %s)",
                backoff, attempt, len(_COLLECT_BACKOFFS), label,
            )
            time.sleep(backoff)
        try:
            window_ids: list[str] = []
            for result in arxiv_client.results(search):
                raw = result.entry_id.split("/abs/")[-1]
                if raw not in seen:
                    seen.add(raw)
                    window_ids.append(raw)
                if len(window_ids) >= per_window:
                    break
            return window_ids
        except Exception as exc:
            if "429" in str(exc) and attempt < len(_COLLECT_BACKOFFS):
                continue
            log.warning("Collection error for window %s: %s", label, exc)
            return []
    return []


def collect_ids(
    target: int,
    per_window: int,
    arxiv_client: arxiv.Client,
    ids_cache_path: Path | None = None,
) -> list[str]:
    """Collect up to `target` paper IDs spread across date windows.

    If ids_cache_path is given, saves the collected list there on success and
    reuses it on subsequent calls — avoiding re-querying the API for IDs.
    """
    if ids_cache_path and ids_cache_path.exists():
        cached = json.loads(ids_cache_path.read_text())
        if len(cached) >= target:
            log.info("Reusing %d cached IDs from %s", len(cached[:target]), ids_cache_path)
            return cached[:target]

    ids: list[str] = []
    seen: set[str] = set()

    for label, start, end in DATE_WINDOWS:
        query = f"cat:hep-th AND submittedDate:[{start}0000 TO {end}2359]"
        log.info("Collecting from window: %s (need %d)", label, per_window)
        window_ids = _collect_window(label, query, per_window, arxiv_client, seen)
        log.info("  collected %d IDs from %s", len(window_ids), label)
        ids.extend(window_ids)
        if len(ids) >= target:
            break

    ids = ids[:target]
    if ids_cache_path:
        ids_cache_path.write_text(json.dumps(ids, indent=2))
        log.info("Saved %d IDs to %s", len(ids), ids_cache_path)

    return ids


# ──────────────────────────────────────────────────────
# Processing
# ──────────────────────────────────────────────────────
def section_to_dict(section: object) -> dict:
    """Recursively convert a Section to a plain dict for JSON storage."""
    from arxiv_paper.models import Section

    if not isinstance(section, Section):
        return {}
    return {
        "title": section.title,
        "canonical": section.canonical,
        "level": section.level,
        "number": section.number,
        "text": section.text,
        "label": section.label,
        "children": [section_to_dict(c) for c in section.children],
    }


def process_paper(
    arxiv_id_str: str,
    cache: DiskCache,
    fetcher: ArxivMetadataFetcher,
    metadata_only: bool = False,
) -> dict:
    """Fetch and process a single paper; return a DB row dict."""
    now = datetime.now(timezone.utc).isoformat()

    try:
        paper = ArxivPaper.from_id(
            arxiv_id_str,
            fetch_sections=not metadata_only,
            fetch_source=False,
            cache=cache,
            metadata_fetcher=fetcher,
        )
    except SectionExtractionFailed:
        # Sections unavailable but metadata succeeded — degrade gracefully
        paper = ArxivPaper.from_id(
            arxiv_id_str,
            fetch_sections=False,
            cache=cache,
            metadata_fetcher=fetcher,
        )
        return _build_row(paper, status="no_sections", notes=["all extractors returned None"], now=now)
    except MetadataNotFound as exc:
        return _error_row(arxiv_id_str, str(exc), now)
    except Exception as exc:
        log.warning("Unexpected error for %s: %s", arxiv_id_str, exc)
        return _error_row(arxiv_id_str, str(exc), now)

    return _build_row(paper, status="ok", notes=[], now=now)


def _build_row(paper: ArxivPaper, status: str, notes: list[str], now: str) -> dict:
    meta = paper.metadata
    arxiv_id = meta.arxiv_id

    sections_json: str | None = None
    extraction_notes: list[str] = notes

    if paper.sections:
        sections_json = json.dumps(
            [section_to_dict(s) for s in paper.sections],
            ensure_ascii=False,
        )

    return {
        "arxiv_id": arxiv_id.with_version,
        "identifier": arxiv_id.identifier,
        "version": arxiv_id.version,
        "is_old_style": int(arxiv_id.is_old_style),
        "title": meta.title,
        "abstract": meta.abstract,
        "authors": json.dumps(meta.authors, ensure_ascii=False),
        "categories": json.dumps(meta.categories, ensure_ascii=False),
        "primary_category": meta.primary_category,
        "published": meta.published.isoformat(),
        "updated": meta.updated.isoformat(),
        "doi": meta.doi,
        "journal_ref": meta.journal_ref,
        "comment": meta.comment,
        "section_backend": paper.section_backend.value if paper.section_backend else None,
        "section_partial": int(paper.section_partial),
        "sections": sections_json,
        "extraction_notes": json.dumps(extraction_notes, ensure_ascii=False),
        "fetch_status": status,
        "error_msg": None,
        "fetched_at": now,
    }


def _error_row(arxiv_id_str: str, error: str, now: str) -> dict:
    return {
        "arxiv_id": arxiv_id_str,
        "identifier": arxiv_id_str.split("v")[0],
        "version": None,
        "is_old_style": 0,
        "title": None,
        "abstract": None,
        "authors": None,
        "categories": None,
        "primary_category": None,
        "published": None,
        "updated": None,
        "doi": None,
        "journal_ref": None,
        "comment": None,
        "section_backend": None,
        "section_partial": 0,
        "sections": None,
        "extraction_notes": None,
        "fetch_status": "error",
        "error_msg": error[:500],
        "fetched_at": now,
    }


# ──────────────────────────────────────────────────────
# Main
# ──────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-n", "--count", type=int, default=3000, help="Target number of papers (default: 3000)")
    parser.add_argument("-o", "--output", type=Path, default=Path("corpus.db"), help="SQLite output path (default: corpus.db)")
    parser.add_argument("--metadata-only", action="store_true", help="Skip section extraction (much faster)")
    parser.add_argument("--paper-delay", type=float, default=1.0, help="Extra seconds to pause after each paper (default: 1.0)")
    parser.add_argument("--api-delay", type=float, default=5.0, help="Seconds between arxiv API calls (default: 5.0)")
    parser.add_argument("--resume", action="store_true", help="Skip papers already in the database (default: True if DB exists)")
    parser.add_argument("--ids-file", type=Path, default=None, help="Path to a text file of arXiv IDs (one per line) instead of querying")
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING"])
    args = parser.parse_args()

    logging.getLogger().setLevel(args.log_level)

    db_path: Path = args.output
    resume = args.resume or db_path.exists()
    cache = DiskCache()
    # One shared fetcher for the entire run — its internal delay_seconds applies
    # between every consecutive API call.  Creating a new instance per paper
    # resets the counter and causes 429s.
    fetcher = ArxivMetadataFetcher(delay_seconds=args.api_delay)
    arxiv_client = arxiv.Client(delay_seconds=args.api_delay)

    # Graceful shutdown on Ctrl-C
    shutdown = False
    def _handle_sigint(sig: int, frame: object) -> None:
        nonlocal shutdown
        if not shutdown:
            log.info("Interrupt received — finishing current paper then stopping. Press again to force quit.")
            shutdown = True
        else:
            sys.exit(1)
    signal.signal(signal.SIGINT, _handle_sigint)

    per_window = max(1, args.count // len(DATE_WINDOWS))

    with open_db(db_path) as conn:
        # Record run start
        run_id = conn.execute(
            "INSERT INTO run_log (started_at, target, args) VALUES (?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(), args.count, json.dumps(vars(args), default=str)),
        ).lastrowid
        conn.commit()

        # Collect IDs — persisted to <output>.ids.json so the API is only queried once
        ids_cache = db_path.with_suffix(".ids.json")
        if args.ids_file:
            log.info("Reading IDs from %s", args.ids_file)
            ids = [line.strip() for line in args.ids_file.read_text().splitlines() if line.strip()]
            ids = ids[:args.count]
        else:
            log.info("Collecting %d IDs across %d date windows…", args.count, len(DATE_WINDOWS))
            ids = collect_ids(args.count, per_window, arxiv_client, ids_cache_path=ids_cache)

        total = len(ids)
        log.info("Collected %d paper IDs. Starting processing…", total)
        if resume:
            already = sum(1 for pid in ids if already_fetched(conn, pid))
            log.info("  %d already in DB — will skip", already)

        inserted = skipped = errors = 0
        start_time = time.time()

        for i, arxiv_id_str in enumerate(ids, 1):
            if shutdown:
                log.info("Stopping early at paper %d/%d", i, total)
                break

            # Skip if already processed
            if resume and already_fetched(conn, arxiv_id_str):
                skipped += 1
                continue

            # Progress line
            elapsed = time.time() - start_time
            rate = (inserted + errors) / elapsed if elapsed > 0 else 0
            eta_s = (total - i) / rate if rate > 0 else float("inf")
            eta_str = f"{eta_s/3600:.1f}h" if eta_s != float("inf") else "?"
            log.info(
                "[%d/%d] %s  (done=%d skip=%d err=%d  rate=%.2f/min  ETA=%s)",
                i, total, arxiv_id_str,
                inserted + skipped, skipped, errors,
                rate * 60, eta_str,
            )

            row = process_paper(arxiv_id_str, cache, fetcher, metadata_only=args.metadata_only)
            insert_paper(conn, row)

            if row["fetch_status"] == "error":
                errors += 1
                log.warning("  error: %s", row["error_msg"])
            elif row["fetch_status"] == "no_sections":
                inserted += 1
                log.info("  ok (no sections) — %s", arxiv_id_str)
            else:
                inserted += 1
                n_secs = len(json.loads(row["sections"] or "[]"))
                log.info("  ok — backend=%s sections=%d", row["section_backend"], n_secs)

            # Update run_log counters
            conn.execute(
                "UPDATE run_log SET inserted=?, skipped=?, errors=? WHERE id=?",
                (inserted, skipped, errors, run_id),
            )
            conn.commit()

            # Politeness delay between papers
            if args.paper_delay > 0 and not shutdown:
                time.sleep(args.paper_delay)

        # Mark run complete
        conn.execute(
            "UPDATE run_log SET finished_at=?, inserted=?, skipped=?, errors=? WHERE id=?",
            (datetime.now(timezone.utc).isoformat(), inserted, skipped, errors, run_id),
        )
        conn.commit()

    # ── Summary ───────────────────────────────────────
    elapsed_total = time.time() - start_time
    log.info("")
    log.info("═══ Done ══════════════════════════════════════")
    log.info("  Database    : %s", db_path)
    log.info("  Inserted    : %d", inserted)
    log.info("  Skipped     : %d (already in DB)", skipped)
    log.info("  Errors      : %d", errors)
    log.info("  Total time  : %.1f min", elapsed_total / 60)
    log.info("  Avg per paper: %.1f s", elapsed_total / max(1, inserted + errors))
    log.info("═══════════════════════════════════════════════")

    _print_db_stats(db_path)


def _print_db_stats(db_path: Path) -> None:
    """Print a short summary of what's in the database."""
    with sqlite3.connect(db_path) as conn:
        total = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
        by_status = conn.execute(
            "SELECT fetch_status, COUNT(*) FROM papers GROUP BY fetch_status"
        ).fetchall()
        by_backend = conn.execute(
            "SELECT COALESCE(section_backend, 'none'), COUNT(*) FROM papers GROUP BY section_backend"
        ).fetchall()
        avg_len = conn.execute(
            "SELECT AVG(LENGTH(abstract)) FROM papers WHERE abstract IS NOT NULL"
        ).fetchone()[0]

    log.info("")
    log.info("Database stats (%s):", db_path)
    log.info("  Total papers : %d", total)
    log.info("  By status    : %s", dict(by_status))
    log.info("  By backend   : %s", dict(by_backend))
    log.info("  Avg abstract : %.0f chars", avg_len or 0)


if __name__ == "__main__":
    main()
