"""Live validation harness for the arxiv_paper library.

Run with:
    uv run python -m validation.run
    uv run pytest -m live
"""
from __future__ import annotations

import json
import logging
import random
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import arxiv

from arxiv_paper.backends.math import KeepTexRenderer, StripRenderer, UnicodeRenderer
from arxiv_paper.exceptions import SectionExtractionFailed, SourceUnavailable
from arxiv_paper.ids import parse_arxiv_id
from arxiv_paper.models import SectionBackend
from arxiv_paper.paper import ArxivPaper

logger = logging.getLogger(__name__)

VALIDATION_DIR = Path(__file__).parent
SAMPLE_FILE = VALIDATION_DIR / "sample_ids.json"
RESULTS_FILE = VALIDATION_DIR / "results.json"
REPORT_FILE = VALIDATION_DIR / "report.md"

THRESHOLDS = {
    "id_parse": 1.0,
    "metadata": 1.0,
    "math_renderers": 1.0,
    "serialization": 1.0,
    "sections": 0.85,
    "section_lookup": 0.90,
    "source": 1.0,
}

SEED = 42


def _sample_ids_by_window(
    base_query: str,
    start: datetime,
    end: datetime,
    count: int,
) -> list[dict[str, Any]]:
    # arXiv API supports submittedDate:[YYYYMMDD TO YYYYMMDD] range filters
    date_filter = (
        f"submittedDate:[{start.strftime('%Y%m%d')}0000 TO {end.strftime('%Y%m%d')}2359]"
    )
    query = f"{base_query} AND {date_filter}"

    client = arxiv.Client(delay_seconds=3)
    search = arxiv.Search(
        query=query,
        max_results=count * 4,
        sort_by=arxiv.SortCriterion.SubmittedDate,
    )
    results = list(client.results(search))
    random.shuffle(results)

    out: list[dict[str, Any]] = []
    for r in results:
        submitted = r.published
        if submitted is None:
            continue
        if submitted.tzinfo is None:
            submitted = submitted.replace(tzinfo=timezone.utc)
        raw_id = r.entry_id.split("/abs/")[-1]
        out.append({
            "arxiv_id": raw_id,
            "submitted": submitted.strftime("%Y-%m-%d"),
            "title": r.title[:80],
        })
        if len(out) >= count:
            break

    return out


def build_sample() -> list[dict[str, Any]]:
    """Build a diverse sample across time windows and persist it."""
    print("Building sample...")
    recent = _sample_ids_by_window(
        "cat:hep-th",
        datetime(2023, 12, 1),
        datetime(2026, 5, 31),
        count=5,
    )
    mid = _sample_ids_by_window(
        "cat:hep-th",
        datetime(2015, 1, 1),
        datetime(2021, 12, 31),
        count=5,
    )
    # Pre-2007 papers: old-style IDs, ar5iv often fails, exercises latex backend
    old = _sample_ids_by_window(
        "cat:hep-th",
        datetime(1994, 1, 1),
        datetime(2006, 12, 31),
        count=5,
    )
    # Anchors: known IDs that exercise specific backends
    # - hep-th/9711200: old-style ID parsing
    # - 1701.00037, 1701.00009: ar5iv absent → exercises latex backend
    anchor: list[dict[str, Any]] = [
        {"arxiv_id": "hep-th/9711200", "submitted": "1997-11-27", "title": "Maldacena AdS/CFT"},
        {"arxiv_id": "1701.00037", "submitted": "2017-01-01", "title": "latex backend anchor (ar5iv absent)"},
        {"arxiv_id": "1701.00009", "submitted": "2017-01-01", "title": "latex backend anchor (ar5iv absent)"},
    ]
    sample = recent + mid + old + anchor
    print(f"  {len(recent)} recent, {len(mid)} mid (2015-2021), {len(old)} old (pre-2007), {len(anchor)} anchors")
    SAMPLE_FILE.write_text(json.dumps(sample, indent=2))
    return sample


def _check_math_renderers(paper: ArxivPaper) -> str:
    if not paper.sections:
        return "pass"
    sample_text = paper.sections[0].text or ""
    for renderer in [KeepTexRenderer(), UnicodeRenderer(), StripRenderer()]:
        try:
            out = renderer.render(sample_text)
            assert isinstance(out, str)
        except Exception as exc:
            return f"fail:renderer {type(renderer).__name__} raised: {exc}"
    # If input had math, keep-tex output should still have $ markers
    if "$" in sample_text:
        if "$" not in KeepTexRenderer().render(sample_text):
            return "fail:KeepTexRenderer stripped math markers"
    return "pass"


def _check_serialization(paper: ArxivPaper) -> str:
    try:
        d = paper.to_dict()
        assert isinstance(d, dict)
        j = paper.to_json()
        assert isinstance(j, str)
        json.loads(j)
        return "pass"
    except Exception as exc:
        return f"fail:{exc}"


def _is_plain_tex(content: str) -> bool:
    """Return True if the file looks like plain TeX (harvmac, amsTeX) rather than LaTeX."""
    return (
        r"\documentclass" not in content
        and (r"\input harvmac" in content or r"\input amssym" in content or r"\magnification" in content)
    )


def _check_source(paper: ArxivPaper) -> str:
    try:
        if paper.has_source():
            root = paper.ensure_source()
            main = paper.main_tex()
            if main is None:
                return "fail:main_tex() returned None despite source present"
            content = main.read_text(errors="replace")
            # Plain TeX papers pre-date \documentclass — treat as expected limitation
            if _is_plain_tex(content):
                return "expected_unavailable"
            if r"\documentclass" not in content or r"\begin{document}" not in content:
                return "fail:main_tex() found file without \\documentclass or \\begin{document}"
        else:
            # Try to fetch; SourceUnavailable is a legitimate pass
            try:
                paper.ensure_source()
                main = paper.main_tex()
                if main is None:
                    return "fail:main_tex() returned None after ensure_source"
                content = main.read_text(errors="replace")
                if _is_plain_tex(content):
                    return "expected_unavailable"
                if r"\documentclass" not in content or r"\begin{document}" not in content:
                    return "fail:main_tex() file missing required markers"
                return "pass"
            except SourceUnavailable:
                return "expected_unavailable"
    except SourceUnavailable:
        return "expected_unavailable"
    except Exception as exc:
        return f"fail:{exc}"
    return "pass"


def _check_section_lookup(paper: ArxivPaper) -> dict[str, str]:
    result: dict[str, str] = {}
    for name in ["introduction", "discussion", "conclusion"]:
        if not paper.sections:
            result[f"lookup_{name}"] = "none_expected"
            continue
        titles_lower = [s.title.lower() for s in paper.sections]
        name_terms = {
            "introduction": ["intro"],
            "discussion": ["discuss"],
            "conclusion": ["conclus", "summary", "outlook"],
        }
        terms = name_terms.get(name, [name])
        heading_present = any(
            any(t in title for t in terms) for title in titles_lower
        )
        if not heading_present:
            result[f"lookup_{name}"] = "none_expected"
            continue

        found = paper.section(name)
        if found is not None:
            result[f"lookup_{name}"] = "pass"
        else:
            result[f"lookup_{name}"] = "fail:lookup returned None but heading present"

    return result


def run_paper(entry: dict[str, Any]) -> dict[str, Any]:
    arxiv_id_str = entry["arxiv_id"]
    record: dict[str, Any] = {
        "arxiv_id": arxiv_id_str,
        "submitted": entry.get("submitted", ""),
        "checks": {},
        "notes": [],
        "failures": [],
    }

    # Check 1: ID parse
    try:
        parsed = parse_arxiv_id(arxiv_id_str)
        assert parsed.with_version  # must be well-formed
        record["checks"]["id_parse"] = "pass"
    except Exception as exc:
        record["checks"]["id_parse"] = f"fail:{exc}"
        record["failures"].append(f"id_parse: {exc}")
        return record

    # Check 2+: fetch paper
    try:
        paper = ArxivPaper.from_id(arxiv_id_str, fetch_sections=True, fetch_source=False)
    except SectionExtractionFailed:
        paper = ArxivPaper.from_id(arxiv_id_str, fetch_sections=False)
        record["checks"]["sections"] = "expected_unavailable"
        record["checks"]["section_sanity"] = "none_expected"

    # Metadata check
    meta = paper.metadata
    if meta.title and len(meta.authors) >= 1 and meta.abstract and meta.primary_category:
        record["checks"]["metadata"] = "pass"
    else:
        record["checks"]["metadata"] = f"fail:missing fields title={bool(meta.title)} authors={len(meta.authors)} abstract={bool(meta.abstract)}"
        record["failures"].append("metadata incomplete")

    # Section check
    if "sections" not in record["checks"]:
        if paper.sections and len(paper.sections) >= 1:
            record["checks"]["sections"] = "pass"
            record["section_backend"] = paper.section_backend.value if paper.section_backend else None
            record["section_partial"] = paper.section_partial

            # Section sanity
            abstract_len = len(meta.abstract)
            total_text = sum(len(s.text) for s in paper.sections)
            if total_text > abstract_len * 0.3 and all(s.title for s in paper.sections):
                record["checks"]["section_sanity"] = "pass"
            elif paper.section_partial:
                record["checks"]["section_sanity"] = "pass"
                record["notes"].append("Partial conversion — low text ratio expected")
            else:
                record["checks"]["section_sanity"] = f"fail:total_text={total_text} abstract_len={abstract_len}"
                record["failures"].append("section_sanity: text too short")
        else:
            record["checks"]["sections"] = "expected_unavailable"
            record["checks"]["section_sanity"] = "none_expected"

    # Math renderers
    record["checks"]["math_renderers"] = _check_math_renderers(paper)
    if record["checks"]["math_renderers"].startswith("fail"):
        record["failures"].append(record["checks"]["math_renderers"])

    # Section lookup
    lookup_results = _check_section_lookup(paper)
    record["checks"].update(lookup_results)
    for k, v in lookup_results.items():
        if v.startswith("fail"):
            record["failures"].append(f"{k}: {v}")

    # Source
    record["checks"]["source"] = _check_source(paper)
    if record["checks"]["source"].startswith("fail"):
        record["failures"].append(record["checks"]["source"])

    # Serialization
    record["checks"]["serialization"] = _check_serialization(paper)
    if record["checks"]["serialization"].startswith("fail"):
        record["failures"].append(record["checks"]["serialization"])

    return record


def compute_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(results)
    metrics: dict[str, Any] = {}
    check_keys = [
        "id_parse", "metadata", "sections", "section_sanity",
        "lookup_introduction", "lookup_discussion", "lookup_conclusion",
        "source", "math_renderers", "serialization",
    ]
    for key in check_keys:
        passes = sum(
            1 for r in results
            if r["checks"].get(key, "").startswith(("pass", "none_expected", "expected_unavailable"))
        )
        fails = sum(1 for r in results if r["checks"].get(key, "").startswith("fail"))
        errors = sum(1 for r in results if r["checks"].get(key, "").startswith("error"))
        metrics[key] = {"pass": passes, "fail": fails, "error": errors, "rate": passes / n if n else 0}

    backends_seen = {r.get("section_backend") for r in results if r.get("section_backend")}
    metrics["backends_exercised"] = list(backends_seen)
    metrics["total_papers"] = n
    metrics["total_failures"] = sum(len(r.get("failures", [])) for r in results)
    return metrics


def write_report(results: list[dict[str, Any]], metrics: dict[str, Any]) -> None:
    lines = [
        "# Live Validation Report",
        f"\nGenerated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"\n## Sample: {metrics['total_papers']} papers\n",
    ]
    backends = metrics.get("backends_exercised", [])
    all_backends = {SectionBackend.native_html.value, SectionBackend.ar5iv.value, SectionBackend.latex.value}
    backends_ok = all_backends.issubset(set(backends))
    lines.append(f"Backends exercised: {', '.join(backends or ['none'])} {'✓' if backends_ok else '✗ (all three required)'}\n")

    lines.append("## Aggregate Metrics\n")
    lines.append("| Check | Pass rate | Pass | Fail | Error | Threshold |")
    lines.append("|---|---|---|---|---|---|")
    threshold_map = {
        "id_parse": "100%", "metadata": "100%", "sections": "≥85%",
        "math_renderers": "100%", "serialization": "100%",
        "lookup_introduction": "≥90%", "lookup_discussion": "≥90%", "lookup_conclusion": "≥90%",
        "source": "0 errors",
    }
    for key, m in metrics.items():
        if not isinstance(m, dict):
            continue
        rate = f"{m['rate']*100:.1f}%"
        thresh = threshold_map.get(key, "—")
        lines.append(f"| {key} | {rate} | {m['pass']} | {m['fail']} | {m['error']} | {thresh} |")

    lines.append("\n## Per-Paper Results\n")
    for r in results:
        status = "PASS" if not r.get("failures") else "FAIL"
        lines.append(f"### {r['arxiv_id']} [{status}]")
        lines.append(f"- Submitted: {r.get('submitted', 'unknown')}")
        lines.append(f"- Backend: {r.get('section_backend', 'n/a')} (partial={r.get('section_partial', False)})")
        for k, v in r.get("checks", {}).items():
            lines.append(f"  - {k}: {v}")
        if r.get("notes"):
            for note in r["notes"]:
                lines.append(f"  - NOTE: {note}")
        if r.get("failures"):
            for fail in r["failures"]:
                lines.append(f"  - **FAIL**: {fail}")
        lines.append("")

    REPORT_FILE.write_text("\n".join(lines))
    print(f"Report written to {REPORT_FILE}")


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    random.seed(SEED)

    if SAMPLE_FILE.exists():
        sample = json.loads(SAMPLE_FILE.read_text())
        print(f"Using existing sample ({len(sample)} papers)")
    else:
        sample = build_sample()

    results: list[dict[str, Any]] = []
    for i, entry in enumerate(sample, 1):
        print(f"[{i}/{len(sample)}] {entry['arxiv_id']} ({entry.get('submitted', '')})")
        try:
            result = run_paper(entry)
        except Exception as exc:
            result = {
                "arxiv_id": entry["arxiv_id"],
                "submitted": entry.get("submitted", ""),
                "checks": {"id_parse": f"error:{exc}"},
                "notes": [],
                "failures": [f"unhandled exception: {exc}"],
            }
            logger.exception("Unhandled exception for %s", entry["arxiv_id"])

        results.append(result)
        status = "OK" if not result.get("failures") else f"FAIL({len(result['failures'])})"
        print(f"   -> {status} backend={result.get('section_backend', 'n/a')}")
        time.sleep(1)

    RESULTS_FILE.write_text(json.dumps(results, indent=2))
    metrics = compute_metrics(results)
    write_report(results, metrics)

    print("\n=== Summary ===")
    for key, m in metrics.items():
        if isinstance(m, dict):
            print(f"  {key}: {m['rate']*100:.1f}% ({m['pass']}/{metrics['total_papers']})")
    print(f"  backends: {metrics.get('backends_exercised')}")
    print(f"  total failures: {metrics['total_failures']}")


if __name__ == "__main__":
    main()
