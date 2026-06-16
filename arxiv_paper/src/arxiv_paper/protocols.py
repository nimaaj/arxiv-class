"""
arxiv_paper.protocols
=====================
Structural interfaces (``typing.Protocol``) for every swappable backend.

All backends are constructor-injected into ``ArxivPaper.from_id()``.  Any
object satisfying the method signature — without inheriting from anything —
qualifies.  Use ``isinstance(obj, MetadataFetcher)`` (etc.) for runtime
checks; ``@runtime_checkable`` makes this work.

Implementing a custom backend
------------------------------
Define a class with the required method(s) and pass an instance to
``ArxivPaper.from_id()``::

    class MyFetcher:
        def fetch(self, arxiv_id: ArxivId) -> PaperMetadata:
            ...

    paper = ArxivPaper.from_id("2301.12345", metadata_fetcher=MyFetcher())
"""
from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import ArxivId, ExtractionResult, PaperMetadata


@runtime_checkable
class MetadataFetcher(Protocol):
    """Retrieves bibliographic metadata for one paper."""

    def fetch(self, arxiv_id: ArxivId) -> PaperMetadata:
        """Return metadata for *arxiv_id*, raising ``MetadataNotFound`` if absent."""
        ...


@runtime_checkable
class SectionExtractor(Protocol):
    """Extracts structured sections from one paper.

    Return ``None`` to signal *"I cannot handle this paper"* — the
    ``ChainedSectionExtractor`` will try the next extractor in the list.
    Only raise on genuine unexpected failures.
    """

    def extract(self, arxiv_id: ArxivId) -> ExtractionResult | None:
        ...


@runtime_checkable
class MathRenderer(Protocol):
    """Transforms a text fragment containing LaTeX math into a desired form.

    Three implementations ship by default (see ``backends/math.py``):
    - ``KeepTexRenderer``  — preserve ``$...$`` unchanged  (default)
    - ``UnicodeRenderer``  — convert to best-effort unicode via pylatexenc
    - ``StripRenderer``    — remove all math entirely
    """

    def render(self, fragment: str) -> str:
        ...


@runtime_checkable
class Cache(Protocol):
    """Key/value byte-store used to avoid redundant network fetches."""

    def get(self, key: str) -> bytes | None:
        """Return cached bytes for *key*, or ``None`` if not present."""
        ...

    def set(self, key: str, value: bytes) -> None:
        """Store *value* under *key*, overwriting any existing entry."""
        ...
