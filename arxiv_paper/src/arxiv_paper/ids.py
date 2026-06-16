"""
arxiv_paper.ids
===============
Parse and normalise any accepted arXiv ID form into an ``ArxivId`` object.

Accepted forms
--------------
- New-style bare ID:    ``2301.12345``, ``2301.12345v2``
- Old-style bare ID:    ``hep-th/9711200``, ``math.AG/0309136v1``
- Full arXiv URL:       ``https://arxiv.org/abs/2301.12345``
- HTML URL:             ``https://arxiv.org/html/2301.12345v1``
- ar5iv URL:            ``https://ar5iv.org/abs/2301.12345``

All forms may carry an optional ``vN`` version suffix.
"""
from __future__ import annotations

import re

from .exceptions import InvalidArxivId
from .models import ArxivId

# YYMM.NNNN or YYMM.NNNNN (4-digit IDs up to 2014, 5-digit from 2015)
_NEW_STYLE = re.compile(r"^(\d{4}\.\d{4,5})(v(\d+))?$")
# archive/YYMMNNN  with optional sub-archive (e.g. math.AG)
_OLD_STYLE = re.compile(r"^([a-zA-Z][-a-zA-Z]+(\.[A-Z]{2})?/\d{7})(v(\d+))?$")
# Strip any leading URL prefix before the bare ID
_URL_PREFIX = re.compile(r"^https?://(?:arxiv\.org|ar5iv\.org)/(?:abs|html|pdf)/")


def parse_arxiv_id(raw: str) -> ArxivId:
    """Parse *raw* into a normalised ``ArxivId``.

    Args:
        raw: Any accepted arXiv identifier form (see module docstring).

    Returns:
        Populated ``ArxivId`` with ``identifier``, ``version``, and
        ``is_old_style`` filled in.

    Raises:
        InvalidArxivId: If *raw* cannot be recognised as a valid arXiv ID.
    """
    bare = _URL_PREFIX.sub("", raw.strip()).split("?")[0].rstrip("/")

    m = _NEW_STYLE.match(bare)
    if m:
        return ArxivId(
            raw=raw,
            identifier=m.group(1),
            version=int(m.group(3)) if m.group(3) else None,
            is_old_style=False,
        )

    m = _OLD_STYLE.match(bare)
    if m:
        return ArxivId(
            raw=raw,
            identifier=m.group(1),
            version=int(m.group(4)) if m.group(4) else None,
            is_old_style=True,
        )

    raise InvalidArxivId(f"Cannot parse arXiv ID: {raw!r}")
