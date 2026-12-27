"""Custom exceptions and error helpers for asxshorts package."""

import math
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime


def parse_retry_after(raw_value: str | None) -> int:
    """Parse an HTTP Retry-After header (integer seconds or RFC 9110 HTTP-date).

    Args:
        raw_value: Raw header value, or None if absent.

    Returns:
        Non-negative delay in seconds, defaulting to 60 if missing or invalid.
    """
    if raw_value is None:
        return 60
    value = raw_value.strip()
    if not value:
        return 60
    try:
        return max(0, int(value))
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return 60
    if target.tzinfo is None:
        target = target.replace(tzinfo=UTC)
    delta = (target - datetime.now(UTC)).total_seconds()
    return max(0, math.ceil(delta))


class FetchError(Exception):
    """Base exception for fetch operations."""

    def __init__(
        self,
        message: str,
        date_requested: date | None = None,
        url: str | None = None,
    ):
        """Initialize FetchError.

        Args:
            message: Error message.
            date_requested: Date that was being fetched when error occurred.
            url: URL that was being accessed when error occurred.
        """
        super().__init__(message)
        self.date_requested = date_requested
        self.url = url


class NotFoundError(FetchError):
    """Data not found for specified date."""

    def __init__(self, date_requested: date | None = None, url: str | None = None):
        """Initialize NotFoundError.

        Args:
            date_requested: Date for which data was not found.
            url: URL that was checked for data.
        """
        if date_requested is not None:
            message = f"No data found for date {date_requested.strftime('%Y-%m-%d')}"
        else:
            message = "No data found"
        if url:
            message += f" at URL: {url}"
        super().__init__(message, date_requested, url)


class RateLimitError(FetchError):
    """Rate limit exceeded."""

    def __init__(
        self,
        message: str = "Rate limit exceeded",
        retry_after: int | None = None,
        date_requested: date | None = None,
        url: str | None = None,
    ):
        """Initialize RateLimitError.

        Args:
            message: Error message.
            retry_after: Number of seconds to wait before retrying.
            date_requested: Date that was being fetched when rate limited.
            url: URL that was being accessed when rate limited.
        """
        super().__init__(message, date_requested=date_requested, url=url)
        self.retry_after = retry_after


class ParseError(FetchError):
    """CSV parsing failed."""

    def __init__(
        self,
        message: str,
        date_requested: date | None = None,
        details: str | None = None,
    ):
        """Initialize ParseError.

        Args:
            message: Error message.
            date_requested: Date being parsed when error occurred.
            details: Additional error details.
        """
        full_message = message
        if details:
            full_message += f" Details: {details}"
        super().__init__(full_message, date_requested)
        self.details = details


class CacheError(FetchError):
    """Cache operation failed."""

    def __init__(self, message: str, cache_path: str | None = None):
        """Initialize CacheError.

        Args:
            message: Error message.
            cache_path: Path to cache file that caused the error.
        """
        super().__init__(message)
        self.cache_path = cache_path
