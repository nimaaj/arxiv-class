"""Live integration tests — require network. Run with: uv run pytest -m live"""
from __future__ import annotations

import json

import pytest

from validation.run import RESULTS_FILE, THRESHOLDS, build_sample, compute_metrics, run_paper


@pytest.mark.live
def test_live_validation() -> None:
    """Run the full live harness and assert acceptance thresholds."""
    sample = build_sample()
    assert sample, "Could not build a sample — check network / arxiv API"

    results = [run_paper(entry) for entry in sample]
    metrics = compute_metrics(results)

    unhandled_errors = sum(
        m.get("error", 0) for m in metrics.values() if isinstance(m, dict)
    )
    assert unhandled_errors == 0, f"Unhandled errors: {unhandled_errors}"

    for key, threshold in THRESHOLDS.items():
        if key in metrics and isinstance(metrics[key], dict):
            rate = metrics[key]["rate"]
            assert rate >= threshold, (
                f"{key}: {rate*100:.1f}% < threshold {threshold*100:.0f}%\n"
                f"Failures: {[r for r in results if r['checks'].get(key, '').startswith('fail')]}"
            )

    backends = set(metrics.get("backends_exercised", []))
    from arxiv_paper.models import SectionBackend
    required = {SectionBackend.native_html.value, SectionBackend.ar5iv.value, SectionBackend.latex.value}
    assert required.issubset(backends), f"Not all backends exercised. Got: {backends}"
