"""Tests for ShortsClient."""

import os
import tempfile
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import pytest
import requests

from asxshorts.client import ShortsClient
from asxshorts.errors import FetchError, NotFoundError, ParseError, RateLimitError
from asxshorts.models import (
    CacheStats,
    CleanupResult,
    ClientSettings,
    FetchResult,
    MissingDateReason,
    RangeResult,
)
from asxshorts.resolve import ConfigurableResolver, DefaultResolver


class TestShortsClient:
    """Test cases for ShortsClient."""

    def test_init_default(self):
        """Test client initialization with defaults."""
        client = ShortsClient()
        assert client.settings.base_url == "https://download.asic.gov.au"
        assert client.settings.timeout == 20.0
        assert client.settings.retries == 0
        assert client.cache is not None
        assert client.session is not None
        assert client.resolver is not None

    def test_init_custom_params(self):
        """Test client initialization with custom parameters."""
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = ClientSettings(
                cache_dir=tmpdir,
                base_url="https://example.com",
                timeout=10.0,
                retries=5,
            )
            client = ShortsClient(settings=settings)
            assert str(client.settings.cache_dir) == str(Path(tmpdir).resolve())
            assert client.settings.base_url == "https://example.com"
            assert client.settings.timeout == 10.0
            assert client.settings.retries == 5

    @patch("asxshorts.client.requests.Session")
    def test_create_session(self, mock_session_class):
        """Test session creation with retry configuration."""
        mock_session = Mock()
        mock_session_class.return_value = mock_session

        client = ShortsClient()

        # Verify session was configured
        mock_session.headers.update.assert_called_once()
        mock_session.mount.assert_called()

    def test_context_manager(self):
        """Test client as context manager."""
        with ShortsClient() as client:
            assert client is not None
            assert hasattr(client.session, "close")

    @patch("asxshorts.client.ShortsClient._fetch_with_retry")
    @patch("asxshorts.client.validate_records")
    @patch("asxshorts.client.parse_csv_content")
    @patch("asxshorts.cache.CacheManager.read_cached")
    def test_fetch_day_success(
        self, mock_cache_read, mock_parse, mock_validate, mock_fetch
    ):
        """Test successful fetch_day operation."""
        # Setup mocks
        test_date = date(2024, 1, 15)
        mock_content = b"test,csv,content"
        mock_records = [
            {
                "report_date": test_date,
                "asx_code": "TEST",
                "short_sold": 100,
                "issued_shares": 1000,
                "percent_short": 10.0,
                "raw": {"date": "2024-01-15", "product": "TEST", "short_qty": 100},
            }
        ]

        mock_cache_read.return_value = None  # Force fresh fetch
        mock_fetch.return_value = mock_content
        mock_parse.return_value = mock_records
        mock_validate.return_value = mock_records

        with tempfile.TemporaryDirectory() as tmpdir:
            settings = ClientSettings(cache_dir=tmpdir)
            client = ShortsClient(settings=settings)

            # Mock resolver
            client.resolver = Mock()
            client.resolver.url_for.return_value = "https://example.com/test.csv"

            result = client.fetch_day(test_date)

            assert isinstance(result, FetchResult)
            assert result.fetch_date == test_date
            assert result.record_count == 1
            assert isinstance(result.fetch_time_ms, float)
            assert result.from_cache == False
            mock_fetch.assert_called_once_with("https://example.com/test.csv")
            mock_parse.assert_called_once_with(mock_content, test_date)

    def test_fetch_day_not_found(self):
        """Test fetch_day when URL not found."""
        test_date = date(2024, 1, 15)

        with tempfile.TemporaryDirectory() as tmpdir:
            settings = ClientSettings(cache_dir=tmpdir)
            client = ShortsClient(settings=settings)

            # Mock resolver to raise NotFoundError
            client.resolver = Mock()
            client.resolver.url_for.side_effect = NotFoundError(test_date)

            with pytest.raises(NotFoundError):
                client.fetch_day(test_date)

    @patch("asxshorts.client.ShortsClient.fetch_day")
    def test_fetch_range_success(self, mock_fetch_day):
        """Test successful fetch_range operation."""
        start_date = date(2024, 1, 15)
        end_date = date(2024, 1, 17)

        # Mock fetch_day to return FetchResult objects
        mock_fetch_day.side_effect = [
            FetchResult(
                fetch_date=date(2024, 1, 15),
                record_count=1,
                from_cache=False,
                fetch_time_ms=100.0,
            ),
            FetchResult(
                fetch_date=date(2024, 1, 16),
                record_count=2,
                from_cache=False,
                fetch_time_ms=150.0,
            ),
            FetchResult(
                fetch_date=date(2024, 1, 17),
                record_count=1,
                from_cache=False,
                fetch_time_ms=120.0,
            ),
        ]

        client = ShortsClient()
        result = client.fetch_range(start_date, end_date)

        assert isinstance(result, RangeResult)
        assert result.start_date == start_date
        assert result.end_date == end_date
        assert result.total_records == 4  # 1 + 2 + 1
        assert len(result.successful_dates) == 3
        assert len(result.failed_dates) == 0
        assert mock_fetch_day.call_count == 3

    def test_fetch_range_invalid_dates(self):
        """Test fetch_range with invalid date range."""
        start_date = date(2024, 1, 17)
        end_date = date(2024, 1, 15)

        client = ShortsClient()

        with pytest.raises(ValueError, match="start_date must be <= end_date"):
            client.fetch_range(start_date, end_date)

    @patch("asxshorts.client.ShortsClient.fetch_day")
    def test_fetch_range_with_failures(self, mock_fetch_day):
        """Test fetch_range handling partial failures."""
        start_date = date(2024, 1, 15)
        end_date = date(2024, 1, 17)

        # Mock fetch_day with some failures
        mock_fetch_day.side_effect = [
            FetchResult(
                fetch_date=date(2024, 1, 15),
                record_count=1,
                from_cache=False,
                fetch_time_ms=100.0,
            ),
            NotFoundError(date(2024, 1, 16)),
            FetchResult(
                fetch_date=date(2024, 1, 17),
                record_count=1,
                from_cache=False,
                fetch_time_ms=120.0,
            ),
        ]

        client = ShortsClient()
        result = client.fetch_range(start_date, end_date)

        # Should return RangeResult with successful and failed dates
        assert isinstance(result, RangeResult)
        assert result.total_records == 2  # 1 + 1
        assert len(result.successful_dates) == 2
        assert len(result.failed_dates) == 1
        assert date(2024, 1, 15) in result.successful_dates
        assert date(2024, 1, 17) in result.successful_dates
        assert date(2024, 1, 16) in result.failed_dates

    def test_fetch_range_missing_date_reasons(self):
        """fetch_range records evidence-backed MissingDateInfo reasons and transient dates."""
        # Fixed Sydney date: Wednesday 2024-01-24
        fixed_now = datetime(2024, 1, 24, 12, 0, tzinfo=ZoneInfo("Australia/Sydney"))

        # Range covers:
        # 2024-01-12 (Fri, > 7d lag) -> NotFoundError -> unknown
        # 2024-01-13 (Sat) -> NotFoundError -> weekend
        # 2024-01-14 (Sun) -> NotFoundError -> weekend
        # 2024-01-15 (Mon) -> success
        # 2024-01-16 (Tue) -> RateLimitError -> rate_limited (retryable)
        # 2024-01-17 (Wed) -> FetchError -> request_error (retryable)
        # 2024-01-18 (Thu) -> ParseError -> parse_error
        # 2024-01-19 (Fri) -> requests.Timeout -> request_error (retryable)
        # 2024-01-22 (Mon, within 7d lag) -> NotFoundError -> pending_publication
        start_date = date(2024, 1, 12)
        end_date = date(2024, 1, 22)

        def fake_fetch_day(d: date, *, force: bool = False) -> FetchResult:
            if d == date(2024, 1, 15):
                return FetchResult(
                    fetch_date=d,
                    record_count=3,
                    from_cache=False,
                    fetch_time_ms=10.0,
                )
            if d == date(2024, 1, 16):
                raise RateLimitError("Rate limited, retry after 30s", retry_after=30)
            if d == date(2024, 1, 17):
                raise FetchError("HTTP 503 Service Unavailable")
            if d == date(2024, 1, 18):
                raise ParseError("Malformed CSV", d)
            if d == date(2024, 1, 19):
                raise requests.Timeout("Timed out")
            raise NotFoundError(d)

        with tempfile.TemporaryDirectory() as tmpdir:
            client = ShortsClient(cache_dir=tmpdir, publish_lag_days=7)
            with (
                patch.object(client, "fetch_day", side_effect=fake_fetch_day),
                patch("asxshorts.client.datetime") as mock_dt,
            ):
                mock_dt.now.return_value = fixed_now
                result = client.fetch_range(start_date, end_date)

        assert result.successful_dates == [date(2024, 1, 15)]
        assert result.failed_dates == [
            date(2024, 1, 12),
            date(2024, 1, 13),
            date(2024, 1, 14),
            date(2024, 1, 16),
            date(2024, 1, 17),
            date(2024, 1, 18),
            date(2024, 1, 19),
            date(2024, 1, 20),
            date(2024, 1, 21),
            date(2024, 1, 22),
        ]

        reasons_by_date = {item.date: item.reason for item in result.missing_dates}
        assert reasons_by_date == {
            date(2024, 1, 12): MissingDateReason.UNKNOWN,
            date(2024, 1, 13): MissingDateReason.WEEKEND,
            date(2024, 1, 14): MissingDateReason.WEEKEND,
            date(2024, 1, 16): MissingDateReason.RATE_LIMITED,
            date(2024, 1, 17): MissingDateReason.REQUEST_ERROR,
            date(2024, 1, 18): MissingDateReason.PARSE_ERROR,
            date(2024, 1, 19): MissingDateReason.REQUEST_ERROR,
            date(2024, 1, 20): MissingDateReason.WEEKEND,
            date(2024, 1, 21): MissingDateReason.WEEKEND,
            date(2024, 1, 22): MissingDateReason.PENDING_PUBLICATION,
        }
        assert result.transient_failed_dates == [
            date(2024, 1, 16),
            date(2024, 1, 17),
            date(2024, 1, 19),
        ]

    def test_fetch_range_propagates_asic_index_transient_failures(self):
        """Transient ASIC index failures surface as rate_limited/request_error."""
        mock_session = Mock()
        mock_session.get.side_effect = [
            Mock(status_code=429, headers={"Retry-After": "10"}),
            requests.ConnectionError("index unreachable"),
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            client = ShortsClient(cache_dir=tmpdir, session=mock_session)
            result = client.fetch_range(date(2024, 1, 15), date(2024, 1, 16))

        assert result.failed_dates == [date(2024, 1, 15), date(2024, 1, 16)]
        assert [(m.date, m.reason) for m in result.missing_dates] == [
            (date(2024, 1, 15), MissingDateReason.RATE_LIMITED),
            (date(2024, 1, 16), MissingDateReason.REQUEST_ERROR),
        ]
        assert result.transient_failed_dates == [date(2024, 1, 15), date(2024, 1, 16)]
        mock_session.head.assert_not_called()

    def test_cache_stats(self):
        """Test cache_stats method."""
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = ClientSettings(cache_dir=tmpdir)
            client = ShortsClient(settings=settings)
            stats = client.cache_stats()

            assert isinstance(stats, CacheStats)
            assert stats.count == 0  # Empty cache
            assert stats.size_bytes == 0
            assert str(stats.path) == str(Path(tmpdir).resolve())

    def test_clear_cache(self):
        """Test clear_cache method."""
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = ClientSettings(cache_dir=tmpdir)
            client = ShortsClient(settings=settings)

            # Create a dummy cache file
            cache_file = os.path.join(tmpdir, "2024-01-15.csv")
            with open(cache_file, "w") as f:
                f.write("test,data")

            # Verify file exists
            assert os.path.exists(cache_file)

            # Clear cache
            client.clear_cache()

            # Verify file is removed
            assert not os.path.exists(cache_file)

    @patch("time.time")
    def test_cleanup_cache(self, mock_time):
        """Test cleanup_cache method."""
        # Mock current time
        current_time = 1000000000  # Some timestamp
        mock_time.return_value = current_time

        with tempfile.TemporaryDirectory() as tmpdir:
            settings = ClientSettings(cache_dir=tmpdir)
            client = ShortsClient(settings=settings)

            # Create old and new cache files
            old_file = os.path.join(tmpdir, "old.csv")
            new_file = os.path.join(tmpdir, "new.csv")

            with open(old_file, "w") as f:
                f.write("old")
            with open(new_file, "w") as f:
                f.write("new")

            # Set file modification times
            old_time = current_time - (31 * 24 * 3600)  # 31 days ago
            new_time = current_time - (1 * 24 * 3600)  # 1 day ago

            os.utime(old_file, (old_time, old_time))
            os.utime(new_file, (new_time, new_time))

            # Cleanup files older than 30 days
            result = client.cleanup_cache(max_age_days=30)

            # Old file should be removed, new file should remain
            assert not os.path.exists(old_file)
            assert os.path.exists(new_file)
            assert isinstance(result, CleanupResult)
            assert result.max_age_days == 30
            assert result.dry_run is False
            assert result.matched_files == 1
            assert result.removed_files == 1
            assert result.bytes_matched == 3
            assert result.bytes_freed == 3
            assert result.stale_locks_removed == 0

    @patch("time.time")
    def test_cleanup_cache_uses_settings_default(self, mock_time):
        """Test cleanup_cache defaults to ClientSettings.max_cache_age_days."""
        current_time = 1000000000
        mock_time.return_value = current_time

        with tempfile.TemporaryDirectory() as tmpdir:
            settings = ClientSettings(cache_dir=tmpdir, max_cache_age_days=7)
            client = ShortsClient(settings=settings)

            old_file = Path(tmpdir) / "2024-01-01.csv"
            recent_file = Path(tmpdir) / "2024-01-10.csv"
            old_file.write_bytes(b"1234567890")
            recent_file.write_bytes(b"abc")

            old_time = current_time - (10 * 24 * 3600)
            recent_time = current_time - (3 * 24 * 3600)
            os.utime(old_file, (old_time, old_time))
            os.utime(recent_file, (recent_time, recent_time))

            result = client.cleanup_cache()

            assert result.max_age_days == 7
            assert result.matched_files == 1
            assert result.removed_files == 1
            assert result.bytes_freed == 10
            assert not old_file.exists()
            assert recent_file.exists()

    @patch("time.time")
    def test_cleanup_cache_dry_run(self, mock_time):
        """Test cleanup_cache dry_run reports candidates without deleting."""
        current_time = 1000000000
        mock_time.return_value = current_time

        with tempfile.TemporaryDirectory() as tmpdir:
            settings = ClientSettings(cache_dir=tmpdir, max_cache_age_days=14)
            client = ShortsClient(settings=settings)

            old_file = Path(tmpdir) / "2024-01-01.csv"
            old_file.write_bytes(b"x" * 2048)
            old_time = current_time - (20 * 24 * 3600)
            os.utime(old_file, (old_time, old_time))

            locks_dir = Path(tmpdir) / ".locks"
            locks_dir.mkdir(exist_ok=True)
            stale_lock = locks_dir / "2024-01-01.lock"
            stale_lock.write_text("lock")
            os.utime(stale_lock, (current_time - 7200, current_time - 7200))

            preview = client.cleanup_cache(dry_run=True)

            assert preview.dry_run is True
            assert preview.max_age_days == 14
            assert preview.matched_files == 1
            assert preview.removed_files == 0
            assert preview.bytes_matched == 2048
            assert preview.bytes_freed == 0
            assert preview.bytes_matched_human == "2.0 KB"
            assert preview.stale_locks_matched == 1
            assert preview.stale_locks_removed == 0
            assert old_file.exists()
            assert stale_lock.exists()

            actual = client.cleanup_cache(dry_run=False)
            assert actual.dry_run is False
            assert actual.removed_files == 1
            assert actual.bytes_freed == 2048
            assert actual.stale_locks_removed == 1
            assert not old_file.exists()
            assert not stale_lock.exists()

    def test_cleanup_cache_empty(self):
        """Test cleanup_cache on an empty cache directory."""
        with tempfile.TemporaryDirectory() as tmpdir:
            client = ShortsClient(settings=ClientSettings(cache_dir=tmpdir))
            result = client.cleanup_cache()

            assert result.matched_files == 0
            assert result.removed_files == 0
            assert result.bytes_matched == 0
            assert result.bytes_freed == 0
            assert result.stale_locks_matched == 0
            assert result.stale_locks_removed == 0

    def test_cleanup_cache_negative_max_age(self):
        """Test cleanup_cache rejects negative max_age_days."""
        with tempfile.TemporaryDirectory() as tmpdir:
            client = ShortsClient(settings=ClientSettings(cache_dir=tmpdir))
            with pytest.raises(ValueError, match="non-negative"):
                client.cleanup_cache(max_age_days=-1)

    def test_parse_records_asic_bom_round_trip(self):
        """Test _parse_records populates ShortRecord.raw and company_name from BOM CSV."""
        content = (
            b"\xef\xbb\xbfProduct,Product Code,Reported Short Positions,"
            b"Total Product in Issue,"
            b"% of Total Product in Issue Reported as Short Positions\n"
            b'COMMONWEALTH BANK.,CBA,"1,000","1,000,000",0.10\n'
        )
        test_date = date(2024, 1, 15)

        records = ShortsClient._parse_records(content, test_date)

        assert len(records) == 1
        rec = records[0]
        assert rec.report_date == test_date
        assert rec.asx_code == "CBA"
        assert rec.company_name == "COMMONWEALTH BANK."
        assert rec.short_sold == 1000
        assert rec.issued_shares == 1000000
        assert rec.percent_short == 0.10
        assert rec.raw == {
            "Product": "COMMONWEALTH BANK.",
            "Product Code": "CBA",
            "Reported Short Positions": "1,000",
            "Total Product in Issue": "1,000,000",
            "% of Total Product in Issue Reported as Short Positions": "0.10",
        }

    def test_parse_records_legacy_product_only_round_trip(self):
        """Test _parse_records handles legacy Product-only CSVs with raw populated."""
        content = b"Product,Short Qty,Issued Qty\nANZ,2000,200000\n"
        test_date = date(2024, 1, 15)

        records = ShortsClient._parse_records(content, test_date)

        assert len(records) == 1
        rec = records[0]
        assert rec.asx_code == "ANZ"
        assert rec.company_name is None
        assert rec.short_sold == 2000
        assert rec.issued_shares == 200000
        assert rec.raw == {
            "Product": "ANZ",
            "Short Qty": "2000",
            "Issued Qty": "200000",
        }

    def test_fetch_day_absent_in_asic_index_skips_default_probes(self):
        """Absent date in non-empty ASIC index avoids DefaultResolver HTTP probes."""
        mock_session = Mock()
        index_resp = Mock()
        index_resp.raise_for_status.return_value = None
        index_resp.json.return_value = [{"date": "20240112", "version": "01"}]
        mock_session.get.return_value = index_resp

        with tempfile.TemporaryDirectory() as tmpdir:
            settings = ClientSettings(cache_dir=tmpdir)
            client = ShortsClient(settings=settings, session=mock_session)

            with pytest.raises(NotFoundError):
                client.fetch_day(date(2024, 1, 13))

        mock_session.get.assert_called_once_with(
            "https://download.asic.gov.au/short-selling/short-selling-data.json",
            timeout=20,
        )
        mock_session.head.assert_not_called()

    def test_fetch_day_asic_index_hit_avoids_head_round_trip(self):
        """Unambiguous ASIC index hit fetches CSV without issuing a HEAD request."""
        mock_session = Mock()
        index_resp = Mock()
        index_resp.raise_for_status.return_value = None
        index_resp.json.return_value = [{"date": "20240115", "version": "01"}]

        csv_resp = Mock()
        csv_resp.status_code = 200
        csv_resp.raise_for_status.return_value = None
        csv_resp.content = b"Product,Short Qty,Issued Qty\nBHP,100,1000\n"

        mock_session.get.side_effect = [index_resp, csv_resp]

        with tempfile.TemporaryDirectory() as tmpdir:
            settings = ClientSettings(cache_dir=tmpdir)
            client = ShortsClient(settings=settings, session=mock_session)
            result = client.fetch_day(date(2024, 1, 15))

        assert result.record_count == 1
        assert mock_session.get.call_count == 2
        mock_session.head.assert_not_called()

    def test_client_propagates_timeout_to_resolver(self):
        """ShortsClient wires settings.timeout into CompositeResolver."""
        mock_session = Mock()
        index_resp = Mock()
        index_resp.raise_for_status.return_value = None
        index_resp.json.return_value = [{"date": "20240115", "version": "01"}]

        csv_resp = Mock()
        csv_resp.status_code = 200
        csv_resp.raise_for_status.return_value = None
        csv_resp.content = b"Product,Short Qty,Issued Qty\nBHP,100,1000\n"
        mock_session.get.side_effect = [index_resp, csv_resp]

        with tempfile.TemporaryDirectory() as tmpdir:
            client = ShortsClient(cache_dir=tmpdir, session=mock_session, timeout=12.5)
            assert client.resolver.timeout == 12.5  # type: ignore[attr-defined]
            assert client.resolver.asic.timeout == 12.5  # type: ignore[attr-defined]
            assert client.resolver.default.timeout == 12.5  # type: ignore[attr-defined]
            client.fetch_day(date(2024, 1, 15))

        assert [c.kwargs["timeout"] for c in mock_session.get.call_args_list] == [
            12.5,
            12.5,
        ]

    def test_latest_available_date_from_asic_index(self):
        """latest_available_date returns the newest date from the ASIC index."""
        mock_session = Mock()
        index_resp = Mock()
        index_resp.raise_for_status.return_value = None
        index_resp.json.return_value = [
            {"date": "20240110", "version": "01"},
            {"date": "20240115", "version": "01"},
            {"date": "20240112", "version": "02"},
        ]
        mock_session.get.return_value = index_resp

        with tempfile.TemporaryDirectory() as tmpdir:
            client = ShortsClient(cache_dir=tmpdir, session=mock_session)
            assert client.latest_available_date() == date(2024, 1, 15)

    def test_latest_available_date_with_available_dates_fallback(self):
        """latest_available_date falls back to available_dates() when latest_date is absent."""

        class AvailableOnlyResolver:
            def url_for(self, d: date) -> str:
                return f"https://example.com/{d.isoformat()}.csv"

            def available_dates(self) -> list[date]:
                return [date(2024, 1, 10), date(2024, 1, 12)]

        with tempfile.TemporaryDirectory() as tmpdir:
            client = ShortsClient(cache_dir=tmpdir, resolver=AvailableOnlyResolver())
            assert client.latest_available_date() == date(2024, 1, 12)

    @pytest.mark.parametrize("resolver_cls", [DefaultResolver, ConfigurableResolver])
    def test_fetch_latest_unsupported_resolver_raises(self, resolver_cls):
        """latest_available_date and fetch_latest fail clearly when discovery is unsupported."""
        mock_session = Mock()
        with tempfile.TemporaryDirectory() as tmpdir:
            resolver = resolver_cls("https://example.com", mock_session)
            client = ShortsClient(cache_dir=tmpdir, resolver=resolver)

            with pytest.raises(FetchError, match="does not support date discovery"):
                client.latest_available_date()
            with pytest.raises(FetchError, match="does not support date discovery"):
                client.fetch_latest()

    def test_fetch_latest_respects_cache_and_force(self):
        """fetch_latest uses local cache by default and refreshes when force=True."""
        mock_session = Mock()
        index_resp = Mock()
        index_resp.raise_for_status.return_value = None
        index_resp.json.return_value = [
            {"date": "20240112", "version": "01"},
            {"date": "20240115", "version": "01"},
        ]

        csv_resp_first = Mock()
        csv_resp_first.status_code = 200
        csv_resp_first.raise_for_status.return_value = None
        csv_resp_first.content = b"Product,Short Qty,Issued Qty\nBHP,100,1000\n"

        csv_resp_forced = Mock()
        csv_resp_forced.status_code = 200
        csv_resp_forced.raise_for_status.return_value = None
        csv_resp_forced.content = b"Product,Short Qty,Issued Qty\nBHP,200,1000\n"

        mock_session.get.side_effect = [index_resp, csv_resp_first, csv_resp_forced]

        with tempfile.TemporaryDirectory() as tmpdir:
            client = ShortsClient(cache_dir=tmpdir, session=mock_session)

            first = client.fetch_latest()
            assert first.fetch_date == date(2024, 1, 15)
            assert first.from_cache is False
            assert first.records[0].short_sold == 100

            cached = client.fetch_latest()
            assert cached.fetch_date == date(2024, 1, 15)
            assert cached.from_cache is True
            assert cached.records[0].short_sold == 100
            # No extra GET requests when served from cache
            assert mock_session.get.call_count == 2

            forced = client.fetch_latest(force=True)
            assert forced.fetch_date == date(2024, 1, 15)
            assert forced.from_cache is False
            assert forced.records[0].short_sold == 200
            assert mock_session.get.call_count == 3

    def test_fetch_latest_empty_index_raises_not_found(self):
        """fetch_latest raises NotFoundError when ASIC index has no reports."""
        mock_session = Mock()
        index_resp = Mock()
        index_resp.raise_for_status.return_value = None
        index_resp.json.return_value = []
        mock_session.get.return_value = index_resp

        with tempfile.TemporaryDirectory() as tmpdir:
            client = ShortsClient(cache_dir=tmpdir, session=mock_session)
            with pytest.raises(NotFoundError):
                client.fetch_latest()
