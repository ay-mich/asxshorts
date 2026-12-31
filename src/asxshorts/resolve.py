"""URL resolution for ASX short selling data files.

Resolvers include:
- AsicResolver: discovers CSV URLs via the official ASIC JSON index
- DefaultResolver: pattern-based resolution + lightweight HTML index fallback
- ConfigurableResolver: simple pattern-only resolver
"""

import logging
import re
from datetime import date
from typing import Any, Protocol
from urllib.parse import urljoin

import requests

from .errors import FetchError, NotFoundError, RateLimitError, parse_retry_after

logger = logging.getLogger(__name__)

_TARGET_DATE_KEYS = ("date", "dataDate", "fileDate")
_VERSION_KEYS = ("version", "ver")
_FILE_KEYS = ("file", "filename", "fileName", "href", "url")
_FILENAME_VERSION_RE = re.compile(r"-(\d+)-SSDailyAggShortPos\.csv", re.IGNORECASE)


def _entry_version_key(entry: dict[str, Any]) -> tuple[int, int, str]:
    """Return a sort key for ranking ASIC index entries by descending revision version."""
    for key in _VERSION_KEYS:
        raw_version = entry.get(key)
        if raw_version is None or isinstance(raw_version, bool):
            continue
        version_text = str(raw_version).strip()
        if not version_text:
            continue
        if version_text.isdigit():
            return (2, int(version_text), version_text)
        return (1, 0, version_text)

    for key in _FILE_KEYS:
        raw_file = entry.get(key)
        if isinstance(raw_file, str) and raw_file.strip():
            file_text = raw_file.strip()
            match = _FILENAME_VERSION_RE.search(file_text)
            if match:
                return (2, int(match.group(1)), file_text)
            return (0, 0, file_text)

    return (0, 0, "")


class UrlResolver(Protocol):
    """Protocol for URL resolution strategies."""

    def url_for(self, d: date) -> str:
        """Resolve URL for given date."""
        ...


def _rate_limit_error_from_response(
    resp: Any, requested_date: date | None, url: str
) -> RateLimitError:
    """Build a RateLimitError from an HTTP 429 response or mock."""
    headers = getattr(resp, "headers", None)
    raw_retry: str | None = None
    if headers is not None and hasattr(headers, "get"):
        raw_retry = headers.get("Retry-After") or headers.get("retry-after")
    retry_after = parse_retry_after(raw_retry)
    return RateLimitError(
        f"Rate limited, retry after {retry_after}s",
        retry_after=retry_after,
        date_requested=requested_date,
        url=url,
    )


class _DateAbsentFromIndex(NotFoundError):
    """A valid ASIC index explicitly excludes the requested date."""


class AsicResolver:
    """Resolve URLs using ASIC JSON index feed.

    Expects `base_url` like "https://download.asic.gov.au" and fetches
    "/short-selling/short-selling-data.json" which maps dates to versions and
    file names. Builds the final CSV URL using the standard filename pattern.
    """

    INDEX_PATH = "/short-selling/short-selling-data.json"
    CSV_DIR = "/short-selling/"

    def __init__(
        self,
        base_url: str,
        session: requests.Session,
        verify_head: bool = False,
        timeout: float = 20.0,
    ):
        """Create a resolver using the ASIC JSON feed.

        Args:
            base_url: Base URL such as "https://download.asic.gov.au".
            session: A configured ``requests.Session`` for HTTP calls.
            verify_head: When True, verify resolved URLs with a ``HEAD`` request
                even for unambiguous index hits. Defaults to False.
            timeout: HTTP request timeout in seconds for index and HEAD requests.
        """
        self.base_url = base_url.rstrip("/")
        self.session = session
        self.verify_head = verify_head
        self.timeout = timeout
        # Pre-indexed map from normalized date to entries sorted by descending version.
        self._index_cache: dict[date, list[dict[str, Any]]] | None = None
        self._can_confirm_absence = False

    def _load_index(
        self, requested_date: date | None = None
    ) -> dict[date, list[dict[str, Any]]]:
        """Fetch, normalize, and index the ASIC JSON feed once per instance."""
        index_url = self.base_url + self.INDEX_PATH
        try:
            resp = self.session.get(index_url, timeout=self.timeout)
            status_code = getattr(resp, "status_code", None)
            if isinstance(status_code, int):
                if status_code == 429:
                    raise _rate_limit_error_from_response(
                        resp, requested_date, index_url
                    )
                if status_code == 404:
                    raise NotFoundError(requested_date, url=index_url)
                if status_code >= 400:
                    raise FetchError(
                        f"HTTP {status_code} fetching ASIC index {index_url}",
                        date_requested=requested_date,
                        url=index_url,
                    )
            resp.raise_for_status()
            data = resp.json()
        except (NotFoundError, RateLimitError):
            raise
        except FetchError:
            raise
        except ValueError as e:
            # Malformed or non-JSON response (e.g., server without JSON index)
            raise NotFoundError(requested_date, url=index_url) from e
        except requests.RequestException as e:
            err_resp = getattr(e, "response", None)
            err_status = getattr(err_resp, "status_code", None)
            if err_status == 404:
                raise NotFoundError(requested_date, url=index_url) from e
            if err_status == 429:
                raise _rate_limit_error_from_response(
                    err_resp, requested_date, index_url
                ) from e
            raise FetchError(
                f"Failed to fetch ASIC index {index_url}: {e}",
                date_requested=requested_date,
                url=index_url,
            ) from e

        if isinstance(data, list):
            entries: list[object] = data
        elif isinstance(data, dict):
            raw_entries = data.get("data") or data.get("files") or []
            entries = raw_entries if isinstance(raw_entries, list) else []
        else:
            entries = []

        indexed: dict[date, list[dict[str, Any]]] = {}
        can_confirm_absence = bool(entries)

        for entry in entries:
            if not isinstance(entry, dict):
                can_confirm_absence = False
                continue
            raw_date = next((entry[k] for k in _TARGET_DATE_KEYS if k in entry), None)
            try:
                entry_date = date.fromisoformat(str(raw_date))
            except ValueError:
                can_confirm_absence = False
                continue
            indexed.setdefault(entry_date, []).append(entry)

        for date_entries in indexed.values():
            date_entries.sort(key=_entry_version_key, reverse=True)

        self._can_confirm_absence = can_confirm_absence
        self._index_cache = indexed
        return indexed

    def _entry_to_url(
        self, entry: dict[str, Any], date_str_yyyymmdd: str
    ) -> str | None:
        """Convert an ASIC index entry dict into a candidate CSV URL."""
        direct_url = next((entry[k] for k in _FILE_KEYS if entry.get(k)), None)
        if isinstance(direct_url, str) and direct_url.strip():
            try:
                return urljoin(self.base_url + self.CSV_DIR, direct_url.strip())
            except ValueError:
                return None

        version = next(
            (entry[k] for k in _VERSION_KEYS if entry.get(k) is not None), None
        )
        if not isinstance(version, (int, str)) or isinstance(version, bool):
            return None
        version_text = str(version).strip()
        if not version_text:
            return None
        fname = f"RR{date_str_yyyymmdd}-{version_text.zfill(2)}-SSDailyAggShortPos.csv"
        return self.base_url + self.CSV_DIR + fname

    def available_dates(self) -> list[date]:
        """Return sorted unique report dates available in the ASIC JSON index.

        Returns:
            Sorted list of unique report dates from the ASIC index.

        Raises:
            NotFoundError: If the ASIC JSON index cannot be fetched or parsed.
        """
        index = self._index_cache
        if index is None:
            index = self._load_index()
        return sorted(index.keys())

    def latest_date(self) -> date:
        """Return the most recent report date available in the ASIC JSON index.

        Returns:
            Most recent date present in the ASIC JSON index.

        Raises:
            NotFoundError: If the index is empty or cannot be fetched.
        """
        dates = self.available_dates()
        if not dates:
            raise NotFoundError(url=self.base_url + self.INDEX_PATH)
        return dates[-1]

    def url_for(self, d: date) -> str:
        """Resolve URL for given date via ASIC JSON index."""
        index = self._index_cache
        if index is None:
            index = self._load_index(d)

        date_entries = index.get(d)
        if not date_entries:
            if self._can_confirm_absence:
                raise _DateAbsentFromIndex(d)
            raise NotFoundError(d)

        date_str_yyyymmdd = d.strftime("%Y%m%d")
        candidates: list[str] = []
        for entry in date_entries:
            url = self._entry_to_url(entry, date_str_yyyymmdd)
            if url is not None and url not in candidates:
                candidates.append(url)

        if not candidates:
            raise NotFoundError(d)

        # Unambiguous single index hit avoids an extra HEAD round-trip unless requested.
        if len(candidates) == 1 and not self.verify_head:
            return candidates[0]

        for url in candidates:
            try:
                r = self.session.head(url, timeout=self.timeout)
                status_code = getattr(r, "status_code", None)
                if status_code == 200:
                    return url
                if isinstance(status_code, int) and status_code == 429:
                    raise _rate_limit_error_from_response(r, d, url)
            except requests.RequestException:
                # Fall through to try other candidates
                continue

        raise NotFoundError(d)


class DefaultResolver:
    """Default URL resolver with pattern matching and HTML fallback."""

    def __init__(
        self,
        base_url: str,
        session: requests.Session,
        timeout: float = 10.0,
    ):
        """Initialize the DefaultResolver.

        Args:
            base_url: Base URL for the ASX website.
            session: HTTP session for making requests.
            timeout: HTTP request timeout in seconds.
        """
        self.base_url = base_url.rstrip("/")
        self.session = session
        self.timeout = timeout

        # Common ASX file patterns
        self.patterns = [
            "/data/short-selling/{date}.csv",
            "/data/short-selling/short-selling-{date}.csv",
            "/data/short-selling/{date}-short-selling.csv",
            "/asxdata/short-selling/{date}.csv",
            "/short-selling/{date}.csv",
        ]

    def url_for(self, d: date) -> str:
        """Resolve URL for given date using patterns and fallback."""
        date_str = d.strftime("%Y%m%d")
        date_dash = d.strftime("%Y-%m-%d")

        # Try common patterns first
        for pattern in self.patterns:
            for date_format in [date_str, date_dash]:
                url = self.base_url + pattern.format(date=date_format)
                if self._url_exists(url):
                    logger.debug(f"Found URL via pattern: {url}")
                    return url

        # Fallback to HTML index parsing
        index_url = self._find_via_index(d)
        if index_url:
            logger.debug(f"Found URL via index: {index_url}")
            return index_url

        raise NotFoundError(d)

    def _url_exists(self, url: str) -> bool:
        """Check if URL exists with HEAD request."""
        try:
            response = self.session.head(url, timeout=self.timeout)
            return response.status_code == 200
        except requests.RequestException:
            return False

    def _find_via_index(self, d: date) -> str | None:
        """Find URL by parsing HTML index pages."""
        date_str = d.strftime("%Y%m%d")
        date_dash = d.strftime("%Y-%m-%d")
        date_patterns = [date_str, date_dash, d.strftime("%d%m%Y")]

        # Common index page locations
        index_urls = [
            f"{self.base_url}/data/short-selling/",
            f"{self.base_url}/asxdata/short-selling/",
            f"{self.base_url}/short-selling/",
            f"{self.base_url}/data/",
        ]

        for index_url in index_urls:
            try:
                response = self.session.get(index_url, timeout=self.timeout)
                if response.status_code != 200:
                    continue

                html_content = response.text
                found_url = self._parse_html_for_date(
                    html_content, date_patterns, index_url
                )
                if found_url:
                    return found_url

            except requests.RequestException as e:
                logger.debug(f"Failed to fetch index {index_url}: {e}")
                continue

        return None

    def _parse_html_for_date(
        self, html: str, date_patterns: list[str], base_url: str
    ) -> str | None:
        """Parse HTML content to find CSV links for target date."""
        # Look for CSV links containing any of our date patterns
        csv_link_pattern = r'href=["\']([^"\']*\.csv[^"\']*)["\']'
        csv_links = re.findall(csv_link_pattern, html, re.IGNORECASE)

        for link in csv_links:
            for date_pattern in date_patterns:
                if date_pattern in link:
                    # Convert relative URLs to absolute
                    if link.startswith("http"):
                        return str(link)
                    else:
                        return str(urljoin(base_url, link))

        # Also try looking for date patterns in link text
        for date_pattern in date_patterns:
            # Pattern to find links with date in the text
            text_pattern = rf'<a[^>]*href=["\']([^"\']*)["\'][^>]*>[^<]*{re.escape(date_pattern)}[^<]*</a>'
            matches = re.findall(text_pattern, html, re.IGNORECASE)
            for match in matches:
                if match.endswith(".csv") or "csv" in match.lower():
                    return str(urljoin(base_url, match))

        return None


class CompositeResolver:
    """Try ASIC index resolution first, then default heuristics."""

    def __init__(
        self,
        base_url: str,
        session: requests.Session,
        verify_head: bool = False,
        timeout: float | None = None,
    ):
        """Initialize a composite resolver that tries ASIC first then defaults.

        Args:
            base_url: Base URL for the target website.
            session: HTTP session used by both underlying resolvers.
            verify_head: Passed to ``AsicResolver`` to control optional HEAD checks.
            timeout: Optional HTTP request timeout in seconds propagated to both
                underlying resolvers. When omitted, each resolver uses its default.
        """
        self.base_url = base_url.rstrip("/")
        self.session = session
        self.timeout = timeout
        asic_timeout = 20.0 if timeout is None else timeout
        default_timeout = 10.0 if timeout is None else timeout
        self.asic = AsicResolver(
            self.base_url,
            self.session,
            verify_head=verify_head,
            timeout=asic_timeout,
        )
        self.default = DefaultResolver(
            self.base_url,
            self.session,
            timeout=default_timeout,
        )

    def available_dates(self) -> list[date]:
        """Return sorted unique report dates discovered from the ASIC index.

        Returns:
            Sorted list of unique report dates from the ASIC index.

        Raises:
            NotFoundError: If the ASIC JSON index cannot be fetched or parsed.
        """
        return self.asic.available_dates()

    def latest_date(self) -> date:
        """Return the most recent report date discovered from the ASIC index.

        Returns:
            Most recent date present in the ASIC JSON index.

        Raises:
            NotFoundError: If the ASIC index is empty or cannot be fetched.
        """
        return self.asic.latest_date()

    def url_for(self, d: date) -> str:
        """Resolve URL by trying ASIC index first, then default heuristics.

        Skip fallback only when a usable index confirms the date is absent.
        """
        try:
            return self.asic.url_for(d)
        except _DateAbsentFromIndex:
            raise
        except NotFoundError:
            return self.default.url_for(d)

    def _parse_html_for_date(
        self, html: str, date_patterns: list[str], base_url: str
    ) -> str | None:
        """Delegate HTML parsing to the fallback resolver."""
        return self.default._parse_html_for_date(html, date_patterns, base_url)


class ConfigurableResolver:
    """Configurable resolver that allows custom patterns and base URLs."""

    def __init__(
        self,
        base_url: str,
        session: requests.Session,
        patterns: list[str] | None = None,
        timeout: float = 10.0,
    ):
        """Initialize the ConfigurableResolver.

        Args:
            base_url: Base URL for the ASX website.
            session: HTTP session for making requests.
            patterns: Custom URL patterns to try. If None, uses default patterns.
            timeout: HTTP request timeout in seconds.
        """
        self.base_url = base_url.rstrip("/")
        self.session = session
        self.timeout = timeout
        self.patterns = patterns or [
            "/data/short-selling/{date}.csv",
            "/short-selling/{date}.csv",
        ]

    def url_for(self, d: date) -> str:
        """Resolve URL using configured patterns."""
        date_formats = [
            d.strftime("%Y%m%d"),
            d.strftime("%Y-%m-%d"),
            d.strftime("%d%m%Y"),
        ]

        for pattern in self.patterns:
            for date_format in date_formats:
                url = self.base_url + pattern.format(date=date_format)
                try:
                    response = self.session.head(url, timeout=self.timeout)
                    if response.status_code == 200:
                        return url
                except requests.RequestException:
                    continue

        raise NotFoundError(d)
