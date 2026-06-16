"""
arxiv_paper.models
==================
Pure Pydantic v2 data containers — **no I/O, no fetching** in validators.
All heavy lifting lives in the backends and the ``ArxivPaper`` orchestrator.
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class SectionBackend(StrEnum):
    """Which extraction route produced the sections for a paper."""

    native_html = "native_html"  # arxiv.org/html/{id}v{ver}  — post-2023-12-01
    ar5iv = "ar5iv"              # ar5iv.org/abs/{id}          — older papers, v1 only
    latex = "latex"              # source tarball + TexSoup    — fallback


class ArxivId(BaseModel):
    """A parsed, normalised arXiv identifier.

    Supports both ID schemes:
    - New-style:  ``2301.12345``, ``2301.12345v2``
    - Old-style:  ``hep-th/9711200``, ``math.AG/0309136v1``

    Also accepts full URLs (``https://arxiv.org/abs/...``).
    """

    raw: str        # the original string exactly as supplied by the caller
    identifier: str # normalised form without version, e.g. "2301.12345"
    version: int | None = None  # explicit version if provided, else None
    is_old_style: bool          # True for archive/YYMMNNN format

    @property
    def with_version(self) -> str:
        """Return ``identifier`` with version suffix appended, if known."""
        if self.version is not None:
            return f"{self.identifier}v{self.version}"
        return self.identifier

    @property
    def versioned_for_html(self) -> str:
        """Version string used in native-HTML URLs; defaults to v1 when unspecified."""
        v = self.version if self.version is not None else 1
        return f"{self.identifier}v{v}"


class Section(BaseModel):
    """A single section (or subsection) extracted from a paper.

    Sections form a tree: top-level sections contain ``children`` subsections,
    which may themselves have further nested children.
    """

    title: str              # printed heading text, e.g. "Introduction and Motivation"
    canonical: str | None = None  # normalised key if matched, e.g. "introduction"
    level: int = 1          # 1 = \\section, 2 = \\subsection, 3 = \\subsubsection
    number: str | None = None     # "2.1" if recoverable from the heading
    text: str               # rendered body text (math kept/stripped per MathRenderer)
    label: str | None = None      # LaTeX \\label or HTML id if recoverable
    children: list[Section] = Field(default_factory=list)

    def flat(self) -> list[Section]:
        """Return a depth-first flat list of this section and all descendants."""
        result = [self]
        for child in self.children:
            result.extend(child.flat())
        return result


class PaperMetadata(BaseModel):
    """Bibliographic metadata for one arXiv paper."""

    arxiv_id: ArxivId
    title: str
    authors: list[str]      # full name strings, e.g. ["Juan Maldacena"]
    abstract: str
    categories: list[str]   # all category tags, e.g. ["hep-th", "gr-qc"]
    primary_category: str   # first / primary category
    published: datetime     # date of first submission
    updated: datetime       # date of most recent revision
    doi: str | None = None
    journal_ref: str | None = None
    comment: str | None = None


class ExtractionResult(BaseModel):
    """The output of one successful ``SectionExtractor.extract()`` call."""

    sections: list[Section]
    backend: SectionBackend
    partial: bool = False           # True if conversion was known-incomplete
    notes: list[str] = Field(default_factory=list)  # human-readable caveats


class ArxivPaper(BaseModel):
    """Core data container for a fetched arXiv paper.

    Constructed via ``ArxivPaper.from_id()``; this base model carries only
    the data fields.  All behaviour (fetching, lookup, serialisation) lives
    in the ``ArxivPaper`` subclass defined in ``paper.py``.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    metadata: PaperMetadata
    sections: list[Section] | None = None       # None until extracted
    section_backend: SectionBackend | None = None
    section_partial: bool = False
    source_root: Path | None = None             # path to extracted tarball, if downloaded
