"""
arxiv_paper.exceptions
======================
All exceptions raised by the library form a single hierarchy rooted at
``ArxivPaperError``, so callers can catch them at any granularity:

    except ArxivPaperError:         # catch everything
    except InvalidArxivId:          # catch only bad IDs
"""
from __future__ import annotations


class ArxivPaperError(Exception):
    """Base class for all errors raised by arxiv_paper."""


class InvalidArxivId(ArxivPaperError):
    """Raised when a string cannot be parsed as a valid arXiv ID."""


class MetadataNotFound(ArxivPaperError):
    """Raised when the arXiv API returns no record for a given ID."""


class SourceUnavailable(ArxivPaperError):
    """Raised when source cannot be downloaded (PDF-only, withdrawn, network error)."""


class SectionExtractionFailed(ArxivPaperError):
    """Raised when every extractor in the chain returns None for a paper."""
