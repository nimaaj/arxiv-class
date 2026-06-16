"""
arxiv_paper.backends.cache_disk
================================
On-disk byte cache keyed by a string (e.g. ``"2301.12345v1+native_html"``).

Raw **bytes** are cached, not parsed objects — this means the cache stays
valid even when parsing logic changes between library versions.

The default storage location follows the platform conventions via
``platformdirs.user_cache_dir("arxiv_paper")``:
- Linux:   ``~/.cache/arxiv_paper/``
- macOS:   ``~/Library/Caches/arxiv_paper/``
- Windows: ``%LOCALAPPDATA%\\arxiv_paper\\Cache\\``

Passing a custom ``DiskCache(cache_dir=Path("/tmp/my_cache"))`` to
``ArxivPaper.from_id(cache=...)`` overrides this.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import platformdirs

logger = logging.getLogger(__name__)


class DiskCache:
    """Simple filesystem key→bytes store.

    Cache files are named ``{sanitised_key}_{hash16}.bin`` to avoid path
    length limits and special-character issues while keeping names readable.
    """

    def __init__(self, cache_dir: Path | None = None) -> None:
        """
        Args:
            cache_dir: Root directory for cache files.  Uses the platform
                       user-cache directory by default.
        """
        self._root = cache_dir or Path(platformdirs.user_cache_dir("arxiv_paper"))
        self._root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        h = hashlib.sha256(key.encode()).hexdigest()[:16]
        safe = key.replace("/", "_").replace(" ", "_")[:64]
        return self._root / f"{safe}_{h}.bin"

    def get(self, key: str) -> bytes | None:
        """Return cached bytes for *key*, or ``None`` on a cache miss."""
        p = self._path(key)
        if p.exists():
            logger.debug("Cache hit: %s", key)
            return p.read_bytes()
        return None

    def set(self, key: str, value: bytes) -> None:
        """Write *value* to the cache under *key*, replacing any existing entry."""
        self._path(key).write_bytes(value)
        logger.debug("Cache set: %s (%d bytes)", key, len(value))
