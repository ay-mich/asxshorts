"""File cache utilities with locking and atomic operations."""

import contextlib
import logging
import os
import stat
import tempfile
import time
from datetime import date
from pathlib import Path
from typing import Any

from .errors import CacheError

logger = logging.getLogger(__name__)


class CacheManager:
    """Manages local file cache with atomic operations and file locking."""

    def __init__(
        self,
        cache_dir: str,
        lock_timeout: float = 30.0,
        stale_lock_seconds: float = 3600.0,
    ):
        """Initialize the CacheManager.

        Args:
            cache_dir: Directory path for storing cache files.
            lock_timeout: Maximum seconds to wait when acquiring a cache lock.
            stale_lock_seconds: Age in seconds after which a lock file is considered stale.
        """
        self.cache_dir = Path(cache_dir).expanduser().resolve()
        self.locks_dir = self.cache_dir / ".locks"
        self.lock_timeout = lock_timeout
        self.stale_lock_seconds = stale_lock_seconds
        # Lazy-create directories on first write/lock to avoid empty dirs

    @staticmethod
    def _parse_cache_date(path: Path) -> date | None:
        """Parse a YYYY-MM-DD date from a cache file path, or return None."""
        parts = path.stem.split("-")
        if len(parts) != 3:
            return None
        try:
            year, month, day = parts
            return date(int(year), int(month), int(day))
        except (ValueError, TypeError):
            return None

    def _get_cache_path(self, d: date) -> Path:
        """Get cache file path for a given date."""
        filename = f"{d.strftime('%Y-%m-%d')}.csv"
        return self.cache_dir / filename

    def _get_lock_path(self, d: date) -> Path:
        """Get lock file path for a given date."""
        filename = f"{d.strftime('%Y-%m-%d')}.csv.lock"
        return self.locks_dir / filename

    def _try_recover_stale_lock(self, lock_path: Path, stale_after: float) -> bool:
        """Remove a lock file if it is missing or older than stale_after seconds.

        Args:
            lock_path: Path to the lock file.
            stale_after: Age threshold in seconds for stale locks.

        Returns:
            True if the lock is now gone and acquisition should be retried immediately.
        """
        try:
            lock_stat = lock_path.stat()
        except FileNotFoundError:
            return True
        except OSError as e:
            logger.warning(f"Failed to stat lock file {lock_path}: {e}")
            return False

        if time.time() - lock_stat.st_mtime <= stale_after:
            return False

        try:
            lock_path.unlink(missing_ok=True)
            logger.warning(f"Removed stale lock: {lock_path}")
            return True
        except OSError as e:
            logger.warning(f"Failed to remove stale lock {lock_path}: {e}")
            return False

    def _acquire_lock(
        self,
        d: date,
        timeout: float | None = None,
        stale_after: float | None = None,
    ) -> bool:
        """Acquire file lock for atomic operations.

        Args:
            d: Cache date to lock.
            timeout: Maximum seconds to wait; defaults to ``self.lock_timeout``.
            stale_after: Age in seconds after which an existing lock is recovered;
                defaults to ``self.stale_lock_seconds``.

        Returns:
            True if the lock was acquired, False on timeout.
        """
        # Ensure lock directory exists lazily
        try:
            self.locks_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            logger.warning(f"Failed to create locks directory: {e}")
        lock_path = self._get_lock_path(d)
        effective_timeout = self.lock_timeout if timeout is None else timeout
        effective_stale = (
            self.stale_lock_seconds if stale_after is None else stale_after
        )
        deadline = time.time() + effective_timeout

        while True:
            try:
                # Try to create lock file exclusively
                with lock_path.open("x") as f:
                    f.write(str(os.getpid()))
                logger.debug(f"Acquired lock for {d}")
                return True
            except FileExistsError:
                if self._try_recover_stale_lock(lock_path, effective_stale):
                    continue
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                time.sleep(min(0.1, remaining))

        logger.warning(f"Failed to acquire lock for {d} within {effective_timeout}s")
        return False

    def _release_lock(self, d: date) -> None:
        """Release file lock."""
        lock_path = self._get_lock_path(d)
        try:
            lock_path.unlink(missing_ok=True)
            logger.debug(f"Released lock for {d}")
        except OSError as e:
            logger.warning(f"Failed to release lock for {d}: {e}")

    def has_cached(self, d: date) -> bool:
        """Check if data for date is cached."""
        cache_path = self._get_cache_path(d)
        try:
            file_stat = cache_path.stat()
        except OSError:
            return False
        return stat.S_ISREG(file_stat.st_mode) and file_stat.st_size > 0

    def read_cached(self, d: date) -> bytes | None:
        """Read cached data for date."""
        if not self.has_cached(d):
            return None

        cache_path = self._get_cache_path(d)
        try:
            with cache_path.open("rb") as f:
                content = f.read()
            logger.debug(f"Cache hit for {d}")
            return content
        except OSError as e:
            logger.warning(f"Failed to read cache for {d}: {e}")
            return None

    def write_cached(self, d: date, content: bytes) -> None:
        """Write data to cache atomically."""
        # Ensure cache directory exists lazily
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise CacheError(
                f"Failed to create cache directory: {e}", str(self.cache_dir)
            ) from e
        if not self._acquire_lock(d, timeout=self.lock_timeout):
            raise CacheError(f"Failed to acquire lock for caching {d}")

        tmp_path: Path | None = None
        try:
            cache_path = self._get_cache_path(d)

            # Write to temporary file first, then move atomically
            with tempfile.NamedTemporaryFile(
                dir=self.cache_dir, delete=False, suffix=".tmp"
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(content)

            # Atomic move
            tmp_path.replace(cache_path)
            logger.debug(f"Cached data for {d} ({len(content)} bytes)")

        except OSError as e:
            # Clean up temp file if it exists
            if tmp_path is not None:
                with contextlib.suppress(OSError):
                    tmp_path.unlink()
            raise CacheError(f"Failed to write cache for {d}: {e}") from e
        finally:
            self._release_lock(d)

    def clear_cache(self) -> None:
        """Remove all cached files."""
        try:
            if not self.cache_dir.exists():
                return
            for cache_file in self.cache_dir.glob("*.csv"):
                cache_file.unlink()
            logger.info("Cache cleared")
        except OSError as e:
            raise CacheError(f"Failed to clear cache: {e}") from e

    def list_cached_dates(self) -> list[date]:
        """Return sorted dates that have non-empty cached files."""
        try:
            if not self.cache_dir.exists():
                return []
            dates: list[date] = []
            for entry in self.cache_dir.glob("*.csv"):
                try:
                    file_stat = entry.stat()
                except FileNotFoundError:
                    continue
                if not (stat.S_ISREG(file_stat.st_mode) and file_stat.st_size > 0):
                    continue
                parsed = self._parse_cache_date(entry)
                if parsed is not None:
                    dates.append(parsed)
            return sorted(dates)
        except OSError as e:
            raise CacheError(f"Failed to list cached dates: {e}") from e

    def cache_stats(self) -> dict[str, Any]:
        """Get cache statistics."""
        try:
            if not self.cache_dir.exists():
                return {
                    "count": 0,
                    "size_bytes": 0,
                    "path": str(self.cache_dir),
                    "oldest_file": None,
                    "newest_file": None,
                }
            file_count = 0
            total_size = 0
            oldest_date: date | None = None
            newest_date: date | None = None

            for entry in self.cache_dir.glob("*.csv"):
                try:
                    file_stat = entry.stat()
                except FileNotFoundError:
                    # Skip entries removed concurrently after directory listing.
                    continue
                if not stat.S_ISREG(file_stat.st_mode):
                    continue
                file_count += 1
                total_size += file_stat.st_size

                d = self._parse_cache_date(entry)
                if d is not None:
                    if oldest_date is None or d < oldest_date:
                        oldest_date = d
                    if newest_date is None or d > newest_date:
                        newest_date = d

            return {
                "count": file_count,
                "size_bytes": total_size,
                "path": str(self.cache_dir),
                "oldest_file": oldest_date,
                "newest_file": newest_date,
            }
        except OSError as e:
            raise CacheError(f"Failed to get cache stats: {e}") from e

    def cleanup_stale_locks(
        self, max_age_seconds: int = 3600, *, dry_run: bool = False
    ) -> int:
        """Remove stale lock files older than max_age_seconds.

        Args:
            max_age_seconds: Lock age threshold in seconds.
            dry_run: When True, count stale locks without removing them.

        Returns:
            Number of stale lock files removed (or matched when dry_run is True).
        """
        count = 0
        try:
            if not self.locks_dir.exists():
                return 0
            current_time = time.time()
            for lock_file in self.locks_dir.glob("*.lock"):
                try:
                    file_stat = lock_file.stat()
                except FileNotFoundError:
                    continue
                if current_time - file_stat.st_mtime > max_age_seconds:
                    if dry_run:
                        count += 1
                    else:
                        lock_file.unlink(missing_ok=True)
                        count += 1
                        logger.debug(f"Removed stale lock: {lock_file}")
        except OSError as e:
            logger.warning(f"Failed to cleanup stale locks: {e}")
        return count
