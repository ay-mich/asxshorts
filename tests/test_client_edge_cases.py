"""Edge case tests for client.py to improve coverage."""

import time
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from unittest.mock import Mock, patch

import pytest
import requests

from asxshorts.client import ShortsClient
from asxshorts.errors import FetchError, NotFoundError, ParseError, RateLimitError
from asxshorts.models import ClientSettings, FetchResult, ShortRecord


@pytest.fixture
def mock_session():
    """Create a mock requests session."""
    return Mock(spec=requests.Session)


@pytest.fixture
def mock_resolver():
    """Create a mock URL resolver."""
    resolver = Mock()
    resolver.url_for.return_value = "https://example.com/test.csv"
    return resolver


@pytest.fixture
def mock_cache():
    """Create a mock cache manager."""
    return Mock()


def test_client_init_with_settings():
    """Test client initialization with provided settings."""
    settings = ClientSettings(cache_dir="/custom/cache", cache_lock_timeout=5.5)

    with patch("asxshorts.client.CacheManager") as mock_cache_class:
        with patch("asxshorts.client.DefaultResolver") as mock_resolver_class:
            client = ShortsClient(settings=settings)

            assert client.settings == settings
            mock_cache_class.assert_called_once_with("/custom/cache", lock_timeout=5.5)


def test_client_cache_lock_timeout_and_cached_dates(tmp_path):
    """ShortsClient propagates cache_lock_timeout and exposes cached_dates()."""
    from asxshorts.errors import CacheError

    client = ShortsClient(cache_dir=str(tmp_path), cache_lock_timeout=0.05)
    assert client.cache.lock_timeout == 0.05

    d1 = date(2024, 1, 15)
    d2 = date(2024, 1, 16)
    client.cache.write_cached(d2, b"b")
    client.cache.write_cached(d1, b"a")
    assert client.cached_dates() == [d1, d2]

    lock_path = client.cache._get_lock_path(d1)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text("99999")
    with pytest.raises(CacheError, match="Failed to acquire lock"):
        client.cache.write_cached(d1, b"updated")
    lock_path.unlink(missing_ok=True)


def test_client_init_with_kwargs():
    """Test client initialization with kwargs."""
    with patch("asxshorts.client.CacheManager") as mock_cache_class:
        with patch("asxshorts.client.DefaultResolver") as mock_resolver_class:
            client = ShortsClient(cache_dir="/custom/cache", timeout=30.0)

            assert client.settings.cache_dir == "/custom/cache"
            assert client.settings.timeout == 30.0


def test_client_init_with_custom_session_and_resolver(mock_session, mock_resolver):
    """Test client initialization with custom session and resolver."""
    with patch("asxshorts.client.CacheManager"):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        assert client.session == mock_session
        assert client.resolver == mock_resolver


def test_configure_logging():
    """Library should not configure global logging."""
    with patch("logging.basicConfig") as mock_config:
        with patch("asxshorts.client.CacheManager"):
            with patch("asxshorts.client.DefaultResolver"):
                settings = ClientSettings(log_level="DEBUG", log_format="%(message)s")
                _ = ShortsClient(settings=settings)

                mock_config.assert_not_called()


def test_create_session():
    """Test session creation with retry configuration."""
    with patch("asxshorts.client.CacheManager"):
        with patch("asxshorts.client.DefaultResolver"):
            settings = ClientSettings(retries=5, backoff=1.0, user_agent="test-agent")
            client = ShortsClient(settings=settings)

            session = client.session
            assert "User-Agent" in session.headers
            assert session.headers["User-Agent"] == "test-agent"
            assert "Accept" in session.headers


def test_fetch_with_retry_rate_limit_error(mock_session, mock_resolver):
    """Test fetch with retry encountering rate limit error."""
    mock_response = Mock()
    mock_response.status_code = 429
    mock_response.headers = {"Retry-After": "30"}
    mock_session.get.return_value = mock_response

    with patch("asxshorts.client.CacheManager"):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        with pytest.raises(RateLimitError, match="Rate limited, retry after 30s"):
            client._fetch_with_retry("https://example.com/test.csv")


def test_fetch_with_retry_rate_limit_no_header(mock_session, mock_resolver):
    """Test fetch with retry encountering rate limit without Retry-After header."""
    mock_response = Mock()
    mock_response.status_code = 429
    mock_response.headers = {}
    mock_session.get.return_value = mock_response

    with patch("asxshorts.client.CacheManager"):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        with pytest.raises(RateLimitError, match="Rate limited, retry after 60s"):
            client._fetch_with_retry("https://example.com/test.csv")


def test_fetch_with_retry_rate_limit_non_numeric_header(mock_session, mock_resolver):
    """Test fetch with retry encountering rate limit with past HTTP-date Retry-After header."""
    mock_response = Mock()
    mock_response.status_code = 429
    mock_response.headers = {"Retry-After": "Wed, 21 Oct 2025 07:28:00 GMT"}
    mock_session.get.return_value = mock_response

    with patch("asxshorts.client.CacheManager"):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        with pytest.raises(
            RateLimitError, match="Rate limited, retry after 0s"
        ) as exc_info:
            client._fetch_with_retry("https://example.com/test.csv")
        assert exc_info.value.retry_after == 0
        assert exc_info.value.url == "https://example.com/test.csv"


def test_fetch_with_retry_rate_limit_future_http_date(mock_session, mock_resolver):
    """Future HTTP-date Retry-After parses delta seconds via parsedate_to_datetime."""
    future_dt = datetime.now(UTC) + timedelta(seconds=45)
    mock_response = Mock()
    mock_response.status_code = 429
    mock_response.headers = {"Retry-After": format_datetime(future_dt, usegmt=True)}
    mock_session.get.return_value = mock_response

    with patch("asxshorts.client.CacheManager"):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        with pytest.raises(RateLimitError) as exc_info:
            client._fetch_with_retry("https://example.com/test.csv")
        assert 44 <= (exc_info.value.retry_after or 0) <= 46
        assert exc_info.value.url == "https://example.com/test.csv"


@pytest.mark.parametrize("header_value,expected", [("-10", 0), ("not-a-date", 60)])
def test_fetch_with_retry_rate_limit_edge_headers(
    mock_session, mock_resolver, header_value, expected
):
    """Negative integers clamp to 0 and invalid Retry-After values default to 60."""
    mock_response = Mock()
    mock_response.status_code = 429
    mock_response.headers = {"Retry-After": header_value}
    mock_session.get.return_value = mock_response

    with patch("asxshorts.client.CacheManager"):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        with pytest.raises(RateLimitError) as exc_info:
            client._fetch_with_retry("https://example.com/test.csv")
        assert exc_info.value.retry_after == expected


def test_fetch_with_retry_request_exception(mock_session, mock_resolver):
    """Test fetch with retry encountering request exceptions."""
    mock_session.get.side_effect = [
        requests.exceptions.ConnectionError("Connection failed"),
        requests.exceptions.Timeout("Request timeout"),
        requests.exceptions.HTTPError("HTTP error"),
    ]

    with patch("asxshorts.client.CacheManager"):
        with patch("time.sleep"):  # Speed up test
            settings = ClientSettings(retries=2, backoff=0.1)
            client = ShortsClient(
                settings=settings, session=mock_session, resolver=mock_resolver
            )

            with pytest.raises(FetchError, match="Failed to fetch .* after 3 attempts"):
                client._fetch_with_retry("https://example.com/test.csv")


def test_fetch_with_retry_success_after_failure(mock_session, mock_resolver):
    """Test fetch with retry succeeding after initial failures."""
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.content = b"test,data\n1,2"
    mock_response.raise_for_status.return_value = None

    mock_session.get.side_effect = [
        requests.exceptions.ConnectionError("Connection failed"),
        mock_response,
    ]

    with patch("asxshorts.client.CacheManager"):
        with patch("time.sleep"):  # Speed up test
            settings = ClientSettings(retries=2, backoff=0.1)
            client = ShortsClient(
                settings=settings, session=mock_session, resolver=mock_resolver
            )

            result = client._fetch_with_retry("https://example.com/test.csv")
            assert result == b"test,data\n1,2"


def test_fetch_day_resolver_not_found_error(mock_session, mock_resolver):
    """Test fetch_day when resolver raises NotFoundError."""
    mock_resolver.url_for.side_effect = NotFoundError(date(2024, 1, 15))

    mock_cache = Mock()
    mock_cache.read_cached.return_value = None

    with patch("asxshorts.client.CacheManager", return_value=mock_cache):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        with pytest.raises(NotFoundError):
            client.fetch_day(date(2024, 1, 15))


def test_fetch_day_cache_write_failure(mock_session, mock_resolver):
    """Test fetch_day with cache write failure."""
    # Mock successful fetch
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.content = b"ASX Code,Company Name,Short Sold,Issued Shares,% Short\nCBA,Commonwealth Bank,1000,10000,10.0"
    mock_response.raise_for_status.return_value = None
    mock_session.get.return_value = mock_response

    # Mock cache that fails to write
    mock_cache = Mock()
    mock_cache.read_cached.return_value = None
    mock_cache.write_cached.side_effect = Exception("Cache write failed")

    with patch("asxshorts.client.CacheManager", return_value=mock_cache):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        # Should still succeed despite cache write failure
        result = client.fetch_day(date(2024, 1, 15))
        assert result.record_count == 1
        assert result.from_cache is False


def test_fetch_day_with_cached_data(mock_session, mock_resolver):
    """Test fetch_day using cached data."""
    cached_content = b"ASX Code,Company Name,Short Sold,Issued Shares,% Short\nCBA,Commonwealth Bank,1000,10000,10.0"

    mock_cache = Mock()
    mock_cache.read_cached.return_value = cached_content

    with patch("asxshorts.client.CacheManager", return_value=mock_cache):
        with patch("asxshorts.client.parse_csv_content") as mock_parse:
            with patch("asxshorts.client.validate_records") as mock_validate:
                mock_parse.return_value = [{"asx_code": "CBA"}]
                mock_validate.return_value = [
                    {
                        "report_date": date(2024, 1, 15),
                        "asx_code": "CBA",
                        "company_name": "Commonwealth Bank",
                        "short_sold": 1000,
                        "issued_shares": 10000,
                        "percent_short": 10.0,
                        "raw": {},
                    }
                ]

                client = ShortsClient(session=mock_session, resolver=mock_resolver)
                result = client.fetch_day(date(2024, 1, 15))

                assert result.from_cache is True
                assert result.record_count == 1
                # Should not call session.get when using cache
                mock_session.get.assert_not_called()


def test_fetch_range_start_after_end(mock_session, mock_resolver):
    """Test fetch_range with start_date > end_date."""
    with patch("asxshorts.client.CacheManager"):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        with pytest.raises(ValueError, match="start_date must be <= end_date"):
            client.fetch_range(date(2024, 1, 15), date(2024, 1, 10))


def test_fetch_range_with_failures(mock_session, mock_resolver):
    """Test fetch_range with some dates failing."""

    def mock_fetch_day(d, force=False):
        if d == date(2024, 1, 11):
            raise NotFoundError(date(2024, 1, 11))
        elif d == date(2024, 1, 12):
            raise Exception("Unexpected error")
        else:
            return FetchResult(
                fetch_date=d,
                record_count=1,
                from_cache=False,
                fetch_time_ms=0.0,
                url="https://example.com/test.csv",
                records=[
                    ShortRecord(
                        report_date=d,
                        asx_code="CBA",
                        company_name="Test Company",
                        short_sold=1000,
                        issued_shares=10000,
                        percent_short=10.0,
                        raw={},
                    )
                ],
            )

    with patch("asxshorts.client.CacheManager"):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        with patch.object(client, "fetch_day", side_effect=mock_fetch_day):
            result = client.fetch_range(date(2024, 1, 10), date(2024, 1, 12))

            assert len(result.successful_dates) == 1
            assert len(result.failed_dates) == 2
            assert result.total_records == 1
            assert date(2024, 1, 11) in result.failed_dates
            assert date(2024, 1, 12) in result.failed_dates


def test_cleanup_cache_with_old_files(mock_session, mock_resolver):
    """Test cleanup_cache removing old files."""
    # Create mock cache directory with files
    mock_cache_dir = Mock()
    mock_old_file = Mock()
    mock_old_file.stat.return_value.st_mtime = time.time() - (
        40 * 24 * 3600
    )  # 40 days old
    mock_old_file.stat.return_value.st_size = 512
    mock_old_file.stat.return_value.st_mode = 0o100644
    mock_new_file = Mock()
    mock_new_file.stat.return_value.st_mtime = time.time() - (
        10 * 24 * 3600
    )  # 10 days old
    mock_new_file.stat.return_value.st_size = 256
    mock_new_file.stat.return_value.st_mode = 0o100644

    mock_cache_dir.glob.return_value = [mock_old_file, mock_new_file]

    mock_cache = Mock()
    mock_cache.cache_dir = mock_cache_dir
    mock_cache.cleanup_stale_locks.return_value = 0

    with patch("asxshorts.client.CacheManager", return_value=mock_cache):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)
        result = client.cleanup_cache(max_age_days=30)

        # Should remove old file but not new file
        mock_old_file.unlink.assert_called_once()
        mock_new_file.unlink.assert_not_called()
        mock_cache.cleanup_stale_locks.assert_called_once_with(dry_run=False)
        assert result.matched_files == 1
        assert result.removed_files == 1
        assert result.bytes_freed == 512


def test_cleanup_cache_unlink_error(mock_session, mock_resolver):
    """Test cleanup_cache handling unlink errors."""
    # Create mock cache directory with file that fails to unlink
    mock_cache_dir = Mock()
    mock_old_file = Mock()
    mock_old_file.stat.return_value.st_mtime = time.time() - (
        40 * 24 * 3600
    )  # 40 days old
    mock_old_file.stat.return_value.st_size = 128
    mock_old_file.stat.return_value.st_mode = 0o100644
    mock_old_file.unlink.side_effect = OSError("Permission denied")

    mock_cache_dir.glob.return_value = [mock_old_file]

    mock_cache = Mock()
    mock_cache.cache_dir = mock_cache_dir
    mock_cache.cleanup_stale_locks.return_value = 0

    with patch("asxshorts.client.CacheManager", return_value=mock_cache):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        # Should not raise exception despite unlink error
        result = client.cleanup_cache(max_age_days=30)
        mock_old_file.unlink.assert_called_once()
        assert result.matched_files == 1
        assert result.removed_files == 0
        assert result.bytes_matched == 128
        assert result.bytes_freed == 0


def test_context_manager(mock_session, mock_resolver):
    """Test client as context manager."""
    with patch("asxshorts.client.CacheManager"):
        with ShortsClient(session=mock_session, resolver=mock_resolver) as client:
            assert client is not None

        # Should close session on exit
        mock_session.close.assert_called_once()


def test_context_manager_session_without_close(mock_resolver):
    """Test context manager with session that doesn't have close method."""
    mock_session = Mock()
    del mock_session.close  # Remove close method

    with patch("asxshorts.client.CacheManager"):
        with ShortsClient(session=mock_session, resolver=mock_resolver) as client:
            assert client is not None
        # Should not raise error even if session doesn't have close


def test_cache_stats(mock_session, mock_resolver):
    """Test cache_stats method."""
    mock_cache = Mock()
    mock_cache.cache_stats.return_value = {
        "count": 5,
        "size_bytes": 1024,
        "path": "/test/cache",
    }

    with patch("asxshorts.client.CacheManager", return_value=mock_cache):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)
        stats = client.cache_stats()

        assert stats.count == 5
        assert stats.size_bytes == 1024
        assert stats.path == "/test/cache"


def test_clear_cache(mock_session, mock_resolver):
    """Test clear_cache method."""
    mock_cache = Mock()

    with patch("asxshorts.client.CacheManager", return_value=mock_cache):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)
        client.clear_cache()

        mock_cache.clear_cache.assert_called_once()


def test_session_retry_configuration():
    """Test that session is configured with Retry strategy when http_adapter_retries=True."""
    with patch("asxshorts.client.CacheManager"):
        with patch("asxshorts.client.DefaultResolver"):
            settings = ClientSettings(retries=3, backoff=0.5, http_adapter_retries=True)

            with patch("requests.Session") as mock_session_class:
                with patch("asxshorts.client.HTTPAdapter") as mock_adapter_class:
                    with patch("asxshorts.client.Retry") as mock_retry_class:
                        mock_session = Mock()
                        mock_session_class.return_value = mock_session

                        client = ShortsClient(settings=settings)

                        # Verify retry strategy was created with correct parameters
                        mock_retry_class.assert_called_once_with(
                            total=3,
                            status_forcelist=[429, 500, 502, 503, 504],
                            backoff_factor=0.5,
                            allowed_methods=["HEAD", "GET", "OPTIONS"],
                        )

                        # Verify adapter was created and mounted
                        mock_adapter_class.assert_called_once()
                        assert mock_session.mount.call_count == 2


def test_session_default_disables_http_adapter_retries():
    """Default ClientSettings disables urllib3 HTTPAdapter retries to prevent double retry."""
    with patch("asxshorts.client.CacheManager"):
        with patch("asxshorts.client.DefaultResolver"):
            with patch("requests.Session") as mock_session_class:
                with patch("asxshorts.client.HTTPAdapter") as mock_adapter_class:
                    with patch("asxshorts.client.Retry") as mock_retry_class:
                        mock_session = Mock()
                        mock_session_class.return_value = mock_session

                        client = ShortsClient(retries=3, backoff=0.5)

                        assert client.settings.http_adapter_retries is False
                        mock_retry_class.assert_not_called()
                        assert (
                            mock_adapter_class.call_args.kwargs.get("max_retries") == 0
                        )


def test_no_double_retry_amplification():
    """Persistent failure with ShortsClient(retries=3) makes at most 4 HTTP attempts."""
    with patch("asxshorts.client.CacheManager"):
        with patch("time.sleep"):
            client = ShortsClient(retries=3, backoff=0.01)

            fail_response = requests.Response()
            fail_response.status_code = 500
            fail_response._content = b"server error"
            fail_response.url = "https://example.com/test.csv"

            with patch(
                "urllib3.connectionpool.HTTPConnectionPool.urlopen",
                side_effect=requests.exceptions.ConnectionError("boom"),
            ) as mock_urlopen:
                with pytest.raises(FetchError) as exc_info:
                    client._fetch_with_retry("https://example.com/test.csv")

                assert mock_urlopen.call_count == 4
                assert exc_info.value.url == "https://example.com/test.csv"


def test_create_session_without_http_adapter_retry():
    """Session can disable adapter-level retries via settings."""
    with patch("asxshorts.client.CacheManager"):
        with patch("asxshorts.client.DefaultResolver"):
            settings = ClientSettings(
                retries=3, backoff=0.5, http_adapter_retries=False
            )

            with patch("requests.Session") as mock_session_class:
                with patch("asxshorts.client.HTTPAdapter") as mock_adapter_class:
                    with patch("asxshorts.client.Retry") as mock_retry_class:
                        mock_session = Mock()
                        mock_session_class.return_value = mock_session

                        _ = ShortsClient(settings=settings)

                        # Retry() should not be constructed when disabled
                        mock_retry_class.assert_not_called()
                        # HTTPAdapter should be created with max_retries=0
                        assert mock_adapter_class.call_count == 1
                        kwargs = mock_adapter_class.call_args.kwargs
                        assert kwargs.get("max_retries") == 0
                        assert mock_session.mount.call_count == 2


def test_fetch_with_retry_http_error_response(mock_session, mock_resolver):
    """Test fetch with retry when response raises retryable 5xx HTTP error."""
    mock_response = Mock()
    mock_response.status_code = 500
    mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError(
        "500 Server Error"
    )
    mock_session.get.return_value = mock_response

    with patch("asxshorts.client.CacheManager"):
        with patch("time.sleep"):  # Speed up test
            settings = ClientSettings(retries=1, backoff=0.1)
            client = ShortsClient(
                settings=settings, session=mock_session, resolver=mock_resolver
            )

            with pytest.raises(
                FetchError, match="Failed to fetch .* after 2 attempts"
            ) as exc_info:
                client._fetch_with_retry("https://example.com/test.csv")
            assert exc_info.value.url == "https://example.com/test.csv"


@pytest.mark.parametrize("status_code", [400, 401, 403, 404])
def test_fetch_with_retry_permanent_4xx_fails_immediately(
    mock_session, mock_resolver, status_code
):
    """Non-retryable 4xx responses fail on the first attempt without sleeping."""
    mock_response = Mock()
    mock_response.status_code = status_code
    mock_session.get.return_value = mock_response

    with patch("asxshorts.client.CacheManager"):
        with patch("time.sleep") as mock_sleep:
            settings = ClientSettings(retries=3, backoff=0.5)
            client = ShortsClient(
                settings=settings, session=mock_session, resolver=mock_resolver
            )

            expected_exc = NotFoundError if status_code == 404 else FetchError
            with pytest.raises(expected_exc) as exc_info:
                client._fetch_with_retry("https://example.com/test.csv")

            mock_session.get.assert_called_once()
            mock_sleep.assert_not_called()
            assert exc_info.value.url == "https://example.com/test.csv"


def test_fetch_day_populates_error_context_on_404_429_and_500(
    mock_session, mock_resolver
):
    """fetch_day populates date_requested and url on NotFoundError, RateLimitError, and FetchError."""
    target_date = date(2024, 1, 15)
    target_url = "https://example.com/test.csv"
    mock_resolver.url_for.return_value = target_url

    mock_cache = Mock()
    mock_cache.read_cached.return_value = None

    with patch("asxshorts.client.CacheManager", return_value=mock_cache):
        with patch("time.sleep"):
            client = ShortsClient(
                settings=ClientSettings(retries=1, backoff=0.01),
                session=mock_session,
                resolver=mock_resolver,
            )

            # 404 -> NotFoundError with date_requested & url
            mock_session.get.return_value = Mock(status_code=404)
            with pytest.raises(NotFoundError) as not_found_exc:
                client.fetch_day(target_date)
            assert not_found_exc.value.date_requested == target_date
            assert not_found_exc.value.url == target_url

            # 429 -> RateLimitError with date_requested & url
            mock_session.get.return_value = Mock(
                status_code=429, headers={"Retry-After": "15"}
            )
            with pytest.raises(RateLimitError) as rate_exc:
                client.fetch_day(target_date)
            assert rate_exc.value.date_requested == target_date
            assert rate_exc.value.url == target_url
            assert rate_exc.value.retry_after == 15

            # 500 -> FetchError with date_requested & url
            resp_500 = Mock(status_code=500)
            resp_500.raise_for_status.side_effect = requests.exceptions.HTTPError("500")
            mock_session.get.return_value = resp_500
            with pytest.raises(FetchError) as fetch_exc:
                client.fetch_day(target_date)
            assert fetch_exc.value.date_requested == target_date
            assert fetch_exc.value.url == target_url


def test_fetch_day_force_bypass_cache(mock_session, mock_resolver):
    """Test fetch_day with force=True bypasses cache."""
    # Mock successful fetch
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.content = b"ASX Code,Company Name,Short Sold,Issued Shares,% Short\nCBA,Commonwealth Bank,1000,10000,10.0"
    mock_response.raise_for_status.return_value = None
    mock_session.get.return_value = mock_response

    # Mock cache with data
    mock_cache = Mock()
    mock_cache.read_cached.return_value = b"cached data"

    with patch("asxshorts.client.CacheManager", return_value=mock_cache):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)

        result = client.fetch_day(date(2024, 1, 15), force=True)

        # Should not read from cache when force=True
        mock_cache.read_cached.assert_not_called()
        # Should fetch from network
        mock_session.get.assert_called_once()
        assert result.from_cache is False


@pytest.mark.parametrize(
    "payload",
    [
        b"<!DOCTYPE html><html>Service unavailable</html>",
        b"Name,Amount\nExample,12",
        b"ASX Code,Company Name\nTOO-LONG-CODE,Example",
    ],
)
def test_rejected_report_is_not_cached(
    mock_session, mock_resolver, mock_cache, payload
):
    """HTTP success does not make an invalid report safe to cache."""
    mock_session.get.return_value = Mock(status_code=200, content=payload)
    mock_cache.read_cached.return_value = None
    with patch("asxshorts.client.CacheManager", return_value=mock_cache):
        client = ShortsClient(session=mock_session, resolver=mock_resolver)
        with pytest.raises(ParseError):
            client.fetch_day(date(2024, 1, 15))
    mock_cache.write_cached.assert_not_called()
