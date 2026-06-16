"""
arxiv_paper.backends.metadata_arxiv
=====================================
``MetadataFetcher`` implementation backed by ``lukasschwab/arxiv.py`` (v3+).

**Important — share one instance across papers:**
``arxiv.Client`` enforces a per-instance delay between API calls.  Creating a
new ``ArxivMetadataFetcher`` for every paper resets that counter and will
trigger HTTP 429 rate-limit responses.  Pass a single shared instance::

    fetcher = ArxivMetadataFetcher()
    for arxiv_id in id_list:
        paper = ArxivPaper.from_id(arxiv_id, metadata_fetcher=fetcher)
"""
from __future__ import annotations

import logging
import time

import arxiv

from ..exceptions import MetadataNotFound
from ..models import ArxivId, PaperMetadata

logger = logging.getLogger(__name__)

# Backoff delays (seconds) on successive 429 responses: 10 s, 30 s, 60 s, 2 min
_RETRY_DELAYS = (10, 30, 60, 120)


class ArxivMetadataFetcher:
    """Fetch arXiv metadata via the official API with automatic 429 retry.

    Args:
        delay_seconds: Minimum seconds between consecutive API requests.
                       The arXiv API recommends ≥ 3 s; default is 5 s.
    """

    def __init__(self, delay_seconds: float = 5.0) -> None:
        self._client = arxiv.Client(delay_seconds=delay_seconds)

    def fetch(self, arxiv_id: ArxivId) -> PaperMetadata:
        """Retrieve metadata for *arxiv_id*.

        Retries on HTTP 429 with exponential backoff (up to 4 attempts).

        Args:
            arxiv_id: Parsed arXiv identifier.

        Returns:
            Populated ``PaperMetadata``.

        Raises:
            MetadataNotFound: If the API returns no results after all retries.
        """
        query_id = arxiv_id.with_version if arxiv_id.version else arxiv_id.identifier
        logger.debug("Fetching metadata for %s", query_id)
        search = arxiv.Search(id_list=[query_id])

        for attempt, backoff in enumerate([0, *_RETRY_DELAYS]):
            if backoff:
                logger.warning(
                    "429 from arXiv API — backing off %ds (attempt %d/%d)",
                    backoff, attempt, len(_RETRY_DELAYS),
                )
                time.sleep(backoff)
            try:
                results = list(self._client.results(search))
                break
            except Exception as exc:
                if "429" in str(exc) and attempt < len(_RETRY_DELAYS):
                    continue
                raise
        else:
            raise MetadataNotFound(
                f"arXiv API returned 429 for {query_id!r} after all retries"
            )

        if not results:
            raise MetadataNotFound(f"No arXiv record found for {query_id!r}")

        r = results[0]
        categories = list(r.categories)
        primary = r.primary_category or (categories[0] if categories else "")

        return PaperMetadata(
            arxiv_id=arxiv_id,
            title=r.title,
            authors=[str(a) for a in r.authors],
            abstract=r.summary,
            categories=categories,
            primary_category=primary,
            published=r.published,
            updated=r.updated,
            doi=r.doi or None,
            journal_ref=r.journal_ref or None,
            comment=r.comment or None,
        )
