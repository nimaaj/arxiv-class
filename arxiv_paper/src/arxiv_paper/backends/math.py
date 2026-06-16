"""
arxiv_paper.backends.math
=========================
Three ``MathRenderer`` implementations covering the most common use cases.

Pass any renderer to ``ArxivPaper.from_id(math_renderer=...)``::

    from arxiv_paper.backends.math import UnicodeRenderer
    paper = ArxivPaper.from_id("2301.12345", math_renderer=UnicodeRenderer())
    print(paper.sections[0].text)   # α + β = γ  instead of  $\\alpha + \\beta = \\gamma$

The renderer is applied to every section's ``text`` field after extraction.
"""
from __future__ import annotations

import re

from pylatexenc.latex2text import LatexNodes2Text


class KeepTexRenderer:
    """Preserve math exactly as-is (``$...$`` / ``$$...$$``).

    This is the **default** renderer.  It is safe for any audience that can
    read LaTeX and makes the text fully reversible.
    """

    def render(self, fragment: str) -> str:
        """Return *fragment* unchanged."""
        return fragment


class UnicodeRenderer:
    """Convert LaTeX math to best-effort unicode via ``pylatexenc``.

    Lossy — complex expressions may be garbled or dropped.  Good for plain-text
    indexing or display where approximate rendering is acceptable.
    """

    def __init__(self) -> None:
        self._converter = LatexNodes2Text()

    def render(self, fragment: str) -> str:
        """Return *fragment* with LaTeX math converted to unicode where possible."""
        try:
            return self._converter.latex_to_text(fragment)
        except Exception:
            return fragment  # fall back to original on parse failure


class StripRenderer:
    """Remove all inline (``$...$``) and display (``$$...$$``) math.

    Useful for full-text search indices where math symbols add noise.
    """

    _DISPLAY = re.compile(r"\$\$.+?\$\$", re.DOTALL)
    _INLINE = re.compile(r"\$.+?\$", re.DOTALL)

    def render(self, fragment: str) -> str:
        """Return *fragment* with all math expressions removed."""
        return self._INLINE.sub("", self._DISPLAY.sub("", fragment))
