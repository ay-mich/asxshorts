"""Main ShortsClient for fetching ASX short selling data."""

import logging
import stat
import time
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import requests
from pydantic import ValidationError
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .cache import CacheManager
from .errors import (
    FetchError,
    NotFoundError,
    ParseError,
    RateLimitError,
    parse_retry_after,
)
from .models import (
    CacheStats,
    CleanupResult,
    ClientSettings,
    FetchResult,
    MissingDateInfo,
    MissingDateReason,
    RangeResult,
    ShortRecord,
    format_bytes,
)
from .parse import parse_csv_content, validate_records

# Expose DefaultResolver symbol for tests that patch it, even though
# the client uses CompositeResolver by default.
from .resolve import (
    CompositeResolver,
    UrlResolver,
)
from .resolve import (
    DefaultResolver as DefaultResolver,
)

logger = logging.getLogger(__name__)
_parse_retry_after = parse_retry_after


class ShortsClient:
    """Client for fetching ASX short selling data with caching."""

    def __init__(
        self,
        *,
        settings: ClientSettings | None = None,
        session: requests.Session | None = None,
        resolver: UrlResolver | None = None,
        **kwargs: Any,
    ) -> None:
        """Initialize the ShortsClient.

        Args:
            settings: Client settings (will be created from kwargs if not provided)
            session: Custom requests session
            resolver: Custom URL resolver
            **kwargs: Settings passed to ClientSettings if settings not provided
        """
        # Initialize settings
        if settings is None:
            self.settings = ClientSettings(**kwargs)
        else:
            self.settings = settings

        # Initialize components
        self.cache = CacheManager(
            self.settings.cache_dir,
            lock_timeout=self.settings.cache_lock_timeout,
        )
        self._adapter_retries_enabled = (
            session is None and self.settings.http_adapter_retries
        )
        self.session = session or self._create_session()
        if resolver is not None:
            self.resolver = resolver
        else:
            # Prefer ASIC JSON-based resolution with DefaultResolver fallback
            self.resolver = CompositeResolver(
                self.settings.base_url,
                self.session,
                timeout=self.settings.timeout,
            )

        logger.debug(
            f"Initialized ShortsClient with cache_dir={self.settings.cache_dir}, base_url={self.settings.base_url}"
        )

    # Intentionally avoid configuring global logging in a library.
    # The CLI configures logging; library users can configure as desired.

    def _create_session(self) -> requests.Session:
        """Create configured requests session with retry logic."""
        session = requests.Session()

        # Set headers
        session.headers.update(
            {
                "User-Agent": self.settings.user_agent,
                "Accept": "text/csv,text/plain,*/*",
                "Accept-Encoding": "gzip, deflate",
            }
        )

        # Configure retry strategy
        if self.settings.http_adapter_retries:
            retry_strategy = Retry(
                total=self.settings.retries,
                status_forcelist=[429, 500, 502, 503, 504],
                backoff_factor=self.settings.backoff,
                allowed_methods=["HEAD", "GET", "OPTIONS"],
            )
            adapter = HTTPAdapter(max_retries=retry_strategy)
        else:
            # Disable adapter-level retries to avoid double backoff when using
            # the client's explicit retry loop in _fetch_with_retry.
            adapter = HTTPAdapter(max_retries=0)
        session.mount("http://", adapter)
        session.mount("https://", adapter)

        return session

    def _fetch_with_retry(self, url: str, date_requested: date | None = None) -> bytes:
        """Fetch URL content with exponential backoff retry."""
        last_exception: Exception | None = None
        max_attempts = (
            1
            if getattr(self, "_adapter_retries_enabled", False)
            else self.settings.retries + 1
        )

        for attempt in range(max_attempts):
            try:
                logger.debug(f"Fetching {url} (attempt {attempt + 1})")

                response = self.session.get(url, timeout=self.settings.timeout)

                status_code = response.status_code

                # Handle rate limiting
                if status_code == 429:
                    raw_retry_after = response.headers.get(
                        "Retry-After"
                    ) or response.headers.get("retry-after")
                    retry_after = _parse_retry_after(raw_retry_after)
                    raise RateLimitError(
                        f"Rate limited, retry after {retry_after}s",
                        retry_after=retry_after,
                        date_requested=date_requested,
                        url=url,
                    )

                # Fail immediately on permanent client errors
                if status_code == 404:
                    raise NotFoundError(date_requested=date_requested, url=url)

                if (
                    isinstance(status_code, int)
                    and 400 <= status_code < 500
                    and status_code != 408
                ):
                    raise FetchError(
                        f"Client error HTTP {status_code} fetching {url}",
                        date_requested=date_requested,
                        url=url,
                    )

                response.raise_for_status()

                logger.debug(
                    f"Successfully fetched {url} ({len(response.content)} bytes)"
                )
                return response.content

            except requests.exceptions.RequestException as e:
                last_exception = e
                resp = getattr(e, "response", None)
                resp_status = getattr(resp, "status_code", None)
                if resp_status == 404:
                    raise NotFoundError(date_requested=date_requested, url=url) from e
                if (
                    isinstance(resp_status, int)
                    and 400 <= resp_status < 500
                    and resp_status not in (408, 429)
                ):
                    raise FetchError(
                        f"Client error HTTP {resp_status} fetching {url}: {e}",
                        date_requested=date_requested,
                        url=url,
                    ) from e

                if attempt < max_attempts - 1:
                    sleep_time = self.settings.backoff * (2**attempt)
                    logger.warning(
                        f"Request failed (attempt {attempt + 1}): {e}. Retrying in {sleep_time}s"
                    )
                    time.sleep(sleep_time)
                else:
                    logger.error(f"All retry attempts failed for {url}")

        raise FetchError(
            f"Failed to fetch {url} after {max_attempts} attempts: {last_exception}",
            date_requested=date_requested,
            url=url,
        )

    @staticmethod
    def _parse_records(content: bytes, report_date: date) -> list[ShortRecord]:
        """Apply the same parsing and validation to cached and downloaded data."""
        records = parse_csv_content(content, report_date)
        validated = validate_records(records, report_date)
        if records and not validated:
            raise ParseError(
                "Invalid short position record: no valid records found",
                report_date,
            )
        try:
            return [ShortRecord(**record) for record in validated]
        except ValidationError as exc:
            raise ParseError(
                "Invalid short position record", report_date, str(exc)
            ) from exc

    def fetch_day(self, d: date, *, force: bool = False) -> FetchResult:
        """Fetch short selling data for a single day.

        Args:
            d: Date to fetch data for
            force: If True, bypass cache and fetch fresh data

        Returns:
            FetchResult containing the data and metadata

        Raises:
            NotFoundError: If data is not available for the date
            FetchError: If there's an error fetching the data
        """
        logger.info(f"Fetching short selling data for {d}")
        start_time = time.perf_counter()

        # Check cache first (unless forced)
        if not force:
            cached_content = self.cache.read_cached(d)
            if cached_content:
                logger.debug(f"Using cached data for {d}")
                record_models = self._parse_records(cached_content, d)
                elapsed_ms = (time.perf_counter() - start_time) * 1000.0
                return FetchResult(
                    fetch_date=d,
                    record_count=len(record_models),
                    from_cache=True,
                    fetch_time_ms=elapsed_ms,
                    url=None,
                    records=record_models,
                )

        # Resolve URL for the date
        try:
            url = self.resolver.url_for(d)
        except NotFoundError:
            logger.warning(f"No URL found for {d}")
            raise

        # Fetch content
        try:
            content = self._fetch_with_retry(url)
        except NotFoundError as exc:
            if exc.date_requested is None:
                raise NotFoundError(d, url=exc.url or url) from exc
            raise
        except FetchError as exc:
            if exc.date_requested is None:
                exc.date_requested = d
            if exc.url is None:
                exc.url = url
            raise

        record_models = self._parse_records(content, d)

        # Cache the raw content
        try:
            self.cache.write_cached(d, content)
        except Exception as e:
            logger.warning(f"Failed to cache data for {d}: {e}")

        logger.info(f"Successfully fetched {len(record_models)} records for {d}")
        elapsed_ms = (time.perf_counter() - start_time) * 1000.0
        return FetchResult(
            fetch_date=d,
            record_count=len(record_models),
            from_cache=False,
            fetch_time_ms=elapsed_ms,
            url=url,
            records=record_models,
        )

    def _classify_not_found(self, d: date) -> MissingDateInfo:
        """Classify a NotFoundError into an evidence-backed MissingDateInfo."""
        if d.weekday() >= 5:
            return MissingDateInfo(
                date=d,
                reason=MissingDateReason.WEEKEND,
                detail="Weekend; ASIC does not publish short-selling reports on weekends",
            )
        today = datetime.now(ZoneInfo("Australia/Sydney")).date()
        lag_days = self.settings.publish_lag_days
        if (today - timedelta(days=lag_days)) <= d <= today:
            return MissingDateInfo(
                date=d,
                reason=MissingDateReason.PENDING_PUBLICATION,
                detail=(
                    f"Within ASIC's {lag_days}-day publication lag window "
                    "(not yet published)"
                ),
            )
        return MissingDateInfo(
            date=d,
            reason=MissingDateReason.UNKNOWN,
            detail="No report available (possible public holiday or historical gap)",
        )

    def latest_available_date(self) -> date:
        """Discover the most recent report date published by the active resolver.

        Returns:
            Most recent published report date.

        Raises:
            FetchError: If the active resolver does not support date discovery or
                returns an invalid date value.
            NotFoundError: If no published report dates are available.
        """
        latest_fn = getattr(self.resolver, "latest_date", None)
        if callable(latest_fn):
            latest = latest_fn()
            if not isinstance(latest, date) or isinstance(latest, datetime):
                raise FetchError(
                    f"Active resolver {type(self.resolver).__name__} returned "
                    f"invalid latest date: {latest!r}"
                )
            return latest

        available_fn = getattr(self.resolver, "available_dates", None)
        if callable(available_fn):
            raw_dates = available_fn()
            dates: list[date] = [
                d
                for d in raw_dates
                if isinstance(d, date) and not isinstance(d, datetime)
            ]
            if not dates:
                raise NotFoundError()
            return max(dates)

        resolver_name = type(self.resolver).__name__
        raise FetchError(
            f"Active resolver {resolver_name} does not support date discovery"
        )

    def fetch_latest(self, *, force: bool = False) -> FetchResult:
        """Discover and fetch the most recently published short selling report.

        Args:
            force: If True, bypass cache and fetch fresh data.

        Returns:
            FetchResult containing the data and metadata for the latest report.

        Raises:
            FetchError: If the active resolver does not support date discovery or
                fetching fails.
            NotFoundError: If no published report dates are available.
        """
        latest_date = self.latest_available_date()
        return self.fetch_day(latest_date, force=force)

    def fetch_range(
        self, start_date: date, end_date: date, *, force: bool = False
    ) -> RangeResult:
        """Fetch short selling data for a date range.

        Args:
            start_date: Start date (inclusive)
            end_date: End date (inclusive)
            force: If True, bypass cache and fetch fresh data

        Returns:
            RangeResult containing the data and metadata

        Raises:
            ValueError: If start_date > end_date
            FetchError: If there's an error fetching data
        """
        if start_date > end_date:
            raise ValueError("start_date must be <= end_date")

        logger.info(f"Fetching short selling data from {start_date} to {end_date}")
        overall_start = time.perf_counter()

        results: dict[date, FetchResult] = {}
        failed_dates: list[date] = []
        missing_dates: list[MissingDateInfo] = []
        current_date = start_date

        while current_date <= end_date:
            try:
                fetch_result = self.fetch_day(current_date, force=force)
                results[current_date] = fetch_result
            except NotFoundError:
                logger.warning(f"No data available for {current_date}")
                failed_dates.append(current_date)
                missing_dates.append(self._classify_not_found(current_date))
            except RateLimitError as e:
                logger.warning(f"Rate limited fetching data for {current_date}: {e}")
                failed_dates.append(current_date)
                missing_dates.append(
                    MissingDateInfo(
                        date=current_date,
                        reason=MissingDateReason.RATE_LIMITED,
                        detail=str(e),
                    )
                )
            except ParseError as e:
                logger.error(f"Failed to parse data for {current_date}: {e}")
                failed_dates.append(current_date)
                missing_dates.append(
                    MissingDateInfo(
                        date=current_date,
                        reason=MissingDateReason.PARSE_ERROR,
                        detail=str(e),
                    )
                )
            except FetchError as e:
                logger.error(f"Failed to fetch data for {current_date}: {e}")
                failed_dates.append(current_date)
                missing_dates.append(
                    MissingDateInfo(
                        date=current_date,
                        reason=MissingDateReason.REQUEST_ERROR,
                        detail=str(e),
                    )
                )
            except requests.RequestException as e:
                logger.error(f"Request error fetching data for {current_date}: {e}")
                failed_dates.append(current_date)
                missing_dates.append(
                    MissingDateInfo(
                        date=current_date,
                        reason=MissingDateReason.REQUEST_ERROR,
                        detail=str(e),
                    )
                )
            except Exception as e:
                logger.error(f"Failed to fetch data for {current_date}: {e}")
                failed_dates.append(current_date)
                missing_dates.append(
                    MissingDateInfo(
                        date=current_date,
                        reason=MissingDateReason.UNKNOWN,
                        detail=str(e),
                    )
                )

            current_date += timedelta(days=1)

        total_records = sum(result.record_count for result in results.values())
        logger.info(
            f"Successfully fetched data for {len(results)} dates with {total_records} total records"
        )

        total_elapsed_ms = (time.perf_counter() - overall_start) * 1000.0
        return RangeResult(
            start_date=start_date,
            end_date=end_date,
            total_records=total_records,
            successful_dates=list(results.keys()),
            failed_dates=failed_dates,
            missing_dates=missing_dates,
            total_fetch_time_ms=total_elapsed_ms,
            results=results,
        )

    def clear_cache(self) -> None:
        """Clear all cached files."""
        logger.info("Clearing cache")
        self.cache.clear_cache()

    def cached_dates(self) -> list[date]:
        """Return sorted dates currently available in the local cache.

        Returns:
            Sorted list of cached report dates.
        """
        return self.cache.list_cached_dates()

    def cache_stats(self) -> CacheStats:
        """Get cache statistics.

        Returns:
            CacheStats object with cache information
        """
        stats = self.cache.cache_stats()
        return CacheStats(**stats)

    def cleanup_cache(
        self, max_age_days: int | None = None, *, dry_run: bool = False
    ) -> CleanupResult:
        """Remove cached files older than max_age_days.

        Args:
            max_age_days: Maximum age in days; defaults to
                ``self.settings.max_cache_age_days`` when ``None``.
            dry_run: When ``True``, count matching files and locks without
                deleting anything.

        Returns:
            CleanupResult summarizing matched/removed files, bytes, and locks.

        Raises:
            ValueError: If ``max_age_days`` is negative.
        """
        effective_max_age = (
            self.settings.max_cache_age_days if max_age_days is None else max_age_days
        )
        if effective_max_age < 0:
            raise ValueError("max_age_days must be non-negative")

        action = "Previewing" if dry_run else "Cleaning up"
        logger.info(f"{action} cache files older than {effective_max_age} days")

        cutoff_time = time.time() - (effective_max_age * 24 * 3600)
        cache_dir = self.cache.cache_dir

        matched_files = 0
        removed_files = 0
        bytes_matched = 0
        bytes_freed = 0

        for cache_file in cache_dir.glob("*.csv"):
            try:
                file_stat = cache_file.stat()
            except FileNotFoundError:
                continue
            except OSError as e:
                logger.warning(f"Failed to stat {cache_file}: {e}")
                continue

            if isinstance(file_stat.st_mode, int) and not stat.S_ISREG(
                file_stat.st_mode
            ):
                continue

            if file_stat.st_mtime < cutoff_time:
                file_size = (
                    file_stat.st_size if isinstance(file_stat.st_size, int) else 0
                )
                matched_files += 1
                bytes_matched += file_size
                if not dry_run:
                    try:
                        cache_file.unlink()
                        removed_files += 1
                        bytes_freed += file_size
                        logger.debug(f"Removed old cache file: {cache_file}")
                    except OSError as e:
                        logger.warning(f"Failed to remove {cache_file}: {e}")

        lock_count_raw = self.cache.cleanup_stale_locks(dry_run=dry_run)
        lock_count = lock_count_raw if isinstance(lock_count_raw, int) else 0
        stale_locks_matched = lock_count
        stale_locks_removed = 0 if dry_run else lock_count

        if dry_run:
            logger.info(
                f"Dry run matched {matched_files} old cache files "
                f"({format_bytes(bytes_matched)})"
            )
        else:
            logger.info(
                f"Removed {removed_files} old cache files ({format_bytes(bytes_freed)})"
            )

        return CleanupResult(
            max_age_days=effective_max_age,
            dry_run=dry_run,
            matched_files=matched_files,
            removed_files=removed_files,
            bytes_matched=bytes_matched,
            bytes_freed=bytes_freed,
            stale_locks_matched=stale_locks_matched,
            stale_locks_removed=stale_locks_removed,
        )

    def __enter__(self) -> "ShortsClient":
        """Context manager entry."""
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Context manager exit - cleanup resources."""
        if hasattr(self.session, "close"):
            self.session.close()
