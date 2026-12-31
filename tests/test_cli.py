"""Tests for command-line interface functionality."""

import json
import logging
import tempfile
from datetime import date, timedelta
from unittest.mock import MagicMock, Mock, patch

from typer.testing import CliRunner

from asxshorts.cli import app, asx_today, setup_logging
from asxshorts.errors import CacheError, FetchError, NotFoundError
from asxshorts.models import (
    CacheStats,
    CleanupResult,
    FetchResult,
    RangeResult,
    ShortRecord,
)


class TestSetupLogging:
    """Test cases for setup_logging function."""

    @patch("asxshorts.cli.logging.basicConfig")
    def test_setup_logging_default(self, mock_basic_config):
        """Test setup_logging with default (non-verbose) settings."""
        setup_logging()
        mock_basic_config.assert_called_once()
        call_args = mock_basic_config.call_args
        assert call_args[1]["level"] == logging.WARNING
        assert "%(asctime)s" in call_args[1]["format"]
        assert "%(name)s" in call_args[1]["format"]
        assert "%(levelname)s" in call_args[1]["format"]
        assert "%(message)s" in call_args[1]["format"]

    @patch("asxshorts.cli.logging.basicConfig")
    def test_setup_logging_verbose(self, mock_basic_config):
        """Test setup_logging with verbose settings."""
        setup_logging(verbose=True)

        mock_basic_config.assert_called_once()
        call_args = mock_basic_config.call_args
        assert call_args[1]["level"] == logging.DEBUG

    @patch("asxshorts.cli.logging.basicConfig")
    def test_setup_logging_quiet(self, mock_basic_config):
        """Test setup_logging with quiet settings."""
        setup_logging(quiet=True)

        mock_basic_config.assert_called_once()
        assert mock_basic_config.call_args[1]["level"] == logging.ERROR

        mock_basic_config.reset_mock()
        setup_logging(verbose=True, quiet=True)
        assert mock_basic_config.call_args[1]["level"] == logging.ERROR


def _make_mock_client() -> MagicMock:
    """Create a MagicMock client that returns itself from __enter__."""
    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.__exit__.return_value = None
    return mock_client


class TestFetchCommand:
    """Test cases for fetch command."""

    def setup_method(self):
        """Set up test fixtures."""
        self.runner = CliRunner()
        self.test_date = date(2023, 12, 15)

        # Sample test data
        self.sample_record = ShortRecord(
            report_date=self.test_date,
            asx_code="CBA",
            company_name="COMMONWEALTH BANK OF AUSTRALIA",
            short_sold=1000000,
            issued_shares=100000000,
            percent_short=1.0,
            raw={"PRODUCT": "CBA", "SHORT QTY": "1000000"},
        )

        self.sample_fetch_result = FetchResult(
            fetch_date=self.test_date,
            record_count=1,
            from_cache=False,
            fetch_time_ms=100,
            url="https://example.com",
            records=[self.sample_record],
        )

    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_success_with_date(self, mock_client_class):
        """Test successful fetch with specific date."""
        mock_client = _make_mock_client()
        mock_client.fetch_day.return_value = self.sample_fetch_result
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["fetch", "2023-12-15"])

        assert result.exit_code == 0
        assert "Fetching data for 2023-12-15" in result.stderr
        assert "Found 1 records" in result.stderr
        payload = json.loads(result.stdout)
        assert payload["date"] == "2023-12-15"
        assert payload["record_count"] == 1
        mock_client.fetch_day.assert_called_once_with(self.test_date, force=False)
        mock_client.__enter__.assert_called_once()
        mock_client.__exit__.assert_called_once()

    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_today_default(self, mock_client_class):
        """Test fetch with 'today' keyword."""
        mock_client = _make_mock_client()
        mock_client.fetch_day.return_value = self.sample_fetch_result
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["fetch", "today"])

        assert result.exit_code == 0
        assert "Fetching data for" in result.stderr
        payload = json.loads(result.stdout)
        assert payload["record_count"] == 1
        mock_client.fetch_day.assert_called_once()

    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_not_found_error(self, mock_client_class):
        """Test fetch with NotFoundError."""
        mock_client = _make_mock_client()
        mock_client.fetch_day.side_effect = NotFoundError(date(2023, 12, 15))
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["fetch", "2023-12-15"])

        assert result.exit_code == 1
        assert "No data found for 2023-12-15" in result.stderr
        assert result.stdout == ""
        mock_client.__exit__.assert_called_once()

    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_with_output_file(self, mock_client_class):
        """Test fetch with output file."""
        mock_client = _make_mock_client()
        mock_client.fetch_day.return_value = self.sample_fetch_result
        mock_client_class.return_value = mock_client

        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".json") as f:
            output_path = f.name

        result = self.runner.invoke(
            app, ["fetch", "2023-12-15", "--output", output_path]
        )

        assert result.exit_code == 0
        assert f"Saved to {output_path}" in result.stderr
        assert result.stdout == ""

        # Verify file contents
        with open(output_path) as f:
            data = json.load(f)
            assert data["date"] == "2023-12-15"
            assert data["record_count"] == 1

    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_with_force_refresh(self, mock_client_class):
        """Test fetch with force refresh option."""
        mock_client = _make_mock_client()
        mock_client.fetch_day.return_value = self.sample_fetch_result
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["fetch", "2023-12-15", "--force"])

        assert result.exit_code == 0
        mock_client.fetch_day.assert_called_once_with(self.test_date, force=True)

    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_quiet_suppresses_status_and_preserves_json(self, mock_client_class):
        """Test fetch --quiet suppresses status lines on stderr while stdout is JSON."""
        mock_client = _make_mock_client()
        mock_client.fetch_day.return_value = self.sample_fetch_result
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["fetch", "2023-12-15", "--quiet"])

        assert result.exit_code == 0
        assert result.stderr == ""
        payload = json.loads(result.stdout)
        assert payload["date"] == "2023-12-15"
        assert payload["record_count"] == 1

    @patch("asxshorts.cli.ClientSettings")
    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_forwards_timeout_and_retries(
        self, mock_client_class, mock_settings_class
    ):
        """Test fetch forwards --timeout and --retries to ClientSettings."""
        mock_client = _make_mock_client()
        mock_client.fetch_day.return_value = self.sample_fetch_result
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(
            app, ["fetch", "2023-12-15", "--timeout", "12.5", "--retries", "3"]
        )

        assert result.exit_code == 0
        mock_settings_class.assert_called_once_with(timeout=12.5, retries=3)

    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_latest_success(self, mock_client_class):
        """Test fetch with 'latest' keyword resolves date and reports it on stderr."""
        mock_client = _make_mock_client()
        mock_client.fetch_latest.return_value = self.sample_fetch_result
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["fetch", "latest"])

        assert result.exit_code == 0
        mock_client.fetch_latest.assert_called_once_with(force=False)
        assert "2023-12-15" in result.stderr
        assert "Found 1 records for 2023-12-15" in result.stderr
        assert '"date": "2023-12-15"' in result.stdout

    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_latest_with_force_and_output(self, mock_client_class):
        """Test fetch latest supports --force and --output."""
        mock_client = _make_mock_client()
        mock_client.fetch_latest.return_value = self.sample_fetch_result
        mock_client_class.return_value = mock_client

        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".json") as f:
            output_path = f.name

        result = self.runner.invoke(
            app, ["fetch", "latest", "--force", "--output", output_path]
        )

        assert result.exit_code == 0
        mock_client.fetch_latest.assert_called_once_with(force=True)
        assert "2023-12-15" in result.stderr
        with open(output_path) as f:
            data = json.load(f)
            assert data["date"] == "2023-12-15"
            assert data["record_count"] == 1

    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_latest_errors(self, mock_client_class):
        """Test fetch latest surfaces NotFoundError and FetchError cleanly on stderr."""
        mock_client = _make_mock_client()
        mock_client.fetch_latest.side_effect = NotFoundError()
        mock_client_class.return_value = mock_client

        not_found = self.runner.invoke(app, ["fetch", "latest"])
        assert not_found.exit_code == 1
        assert "No published reports found" in not_found.stderr

        mock_client.fetch_latest.side_effect = FetchError(
            "Active resolver DefaultResolver does not support date discovery"
        )
        unsupported = self.runner.invoke(app, ["fetch", "latest"])
        assert unsupported.exit_code == 1
        assert "does not support date discovery" in unsupported.stderr


class TestFetchRangeCommand:
    """Test cases for fetch-range command."""

    def setup_method(self):
        """Set up test fixtures."""
        self.runner = CliRunner()
        self.start_date = date(2023, 12, 1)
        self.end_date = date(2023, 12, 15)

        # Sample range result with correct field names
        self.sample_range_result = RangeResult(
            start_date=self.start_date,  # Correct field name
            end_date=self.end_date,  # Correct field name
            total_records=10,
            successful_dates=[self.start_date, self.end_date],
            failed_dates=[],
            total_fetch_time_ms=500,
            results={
                self.start_date: FetchResult(
                    fetch_date=self.start_date,
                    record_count=5,
                    from_cache=False,
                    fetch_time_ms=250,
                    url="https://example.com",
                    records=[],
                )
            },
        )

    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_range_success(self, mock_client_class):
        """Test successful fetch range."""
        mock_client = _make_mock_client()
        mock_client.fetch_range.return_value = self.sample_range_result
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["fetch-range", "2023-12-01", "2023-12-15"])

        assert result.exit_code == 0
        assert "Fetching data from 2023-12-01 to 2023-12-15" in result.stderr
        payload = json.loads(result.stdout)
        assert payload["start_date"] == "2023-12-01"
        assert payload["end_date"] == "2023-12-15"
        assert payload["total_records"] == 10
        mock_client.__enter__.assert_called_once()
        mock_client.__exit__.assert_called_once()

    @patch("asxshorts.cli.ShortsClient")
    def test_fetch_range_relative_dates(self, mock_client_class):
        """Test fetch-range and range support 'yesterday' and 'today'."""
        mock_client = _make_mock_client()
        mock_client.fetch_range.return_value = self.sample_range_result
        mock_client_class.return_value = mock_client

        expected_today = asx_today()
        expected_yesterday = expected_today - timedelta(days=1)

        for cmd in ("fetch-range", "range"):
            mock_client.fetch_range.reset_mock()
            result = self.runner.invoke(app, [cmd, "yesterday", "today", "-q"])
            assert result.exit_code == 0
            assert result.stderr == ""
            json.loads(result.stdout)
            mock_client.fetch_range.assert_called_once_with(
                expected_yesterday, expected_today, force=False
            )

    @patch("asxshorts.cli.ClientSettings")
    @patch("asxshorts.cli.ShortsClient")
    def test_range_forwards_timeout_and_retries(
        self, mock_client_class, mock_settings_class
    ):
        """Test fetch-range and range forward --timeout and --retries."""
        mock_client = _make_mock_client()
        mock_client.fetch_range.return_value = self.sample_range_result
        mock_client_class.return_value = mock_client

        for cmd in ("fetch-range", "range"):
            mock_settings_class.reset_mock()
            result = self.runner.invoke(
                app,
                [
                    cmd,
                    "2023-12-01",
                    "2023-12-15",
                    "--timeout",
                    "15",
                    "--retries",
                    "2",
                ],
            )
            assert result.exit_code == 0
            mock_settings_class.assert_called_once_with(timeout=15.0, retries=2)

    def test_fetch_range_invalid_dates(self):
        """Test fetch range with invalid date order."""
        result = self.runner.invoke(app, ["fetch-range", "2023-12-15", "2023-12-01"])

        # Should handle invalid date range gracefully
        assert result.exit_code == 1
        assert (
            "Start date must be <= end date" in result.stderr
            or "Start date must be <= end date" in result.stdout
        )


class TestCacheCommands:
    """Test cases for cache management commands."""

    def setup_method(self):
        """Set up test fixtures."""
        self.runner = CliRunner()

    @patch("asxshorts.cli.ShortsClient")
    def test_cache_info(self, mock_client_class):
        """Test cache info command."""
        mock_client = _make_mock_client()
        mock_client.cache_stats.return_value = CacheStats(
            count=5,
            size_bytes=1024,
            path="/test/cache",
            oldest_file=date(2024, 1, 10),
            newest_file=date(2024, 1, 15),
        )
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["cache-info"])

        assert result.exit_code == 0
        assert "5" in result.stdout
        assert "1,024" in result.stdout  # Note the comma formatting
        assert "1.0 KB" in result.stdout
        assert "Oldest: 2024-01-10" in result.stdout
        assert "Newest: 2024-01-15" in result.stdout
        mock_client.__exit__.assert_called_once()

    @patch("asxshorts.cli.ShortsClient")
    def test_cache_stats_empty(self, mock_client_class):
        """Test cache stats omits oldest/newest when cache is empty."""
        mock_client = _make_mock_client()
        mock_client.cache_stats.return_value = CacheStats(
            count=0,
            size_bytes=0,
            path="/test/cache",
            oldest_file=None,
            newest_file=None,
        )
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["cache", "stats"])

        assert result.exit_code == 0
        assert "0 B" in result.stdout
        assert "Oldest:" not in result.stdout
        assert "Newest:" not in result.stdout

    @patch("asxshorts.cli.ShortsClient")
    def test_cache_list_plain_and_json(self, mock_client_class):
        """Test cache list command in plain text and JSON modes."""
        mock_client = _make_mock_client()
        mock_client.cache.cache_dir = "/test/cache"
        mock_client.cached_dates.return_value = [
            date(2024, 1, 10),
            date(2024, 1, 15),
        ]
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["cache", "list"])
        assert result.exit_code == 0
        assert result.stdout.strip().splitlines() == ["2024-01-10", "2024-01-15"]

        json_result = self.runner.invoke(app, ["cache", "list", "--json"])
        assert json_result.exit_code == 0
        payload = json.loads(json_result.stdout)
        assert payload == {
            "path": "/test/cache",
            "count": 2,
            "dates": ["2024-01-10", "2024-01-15"],
        }

    @patch("asxshorts.cli.ShortsClient")
    def test_cache_list_empty_and_error(self, mock_client_class):
        """Test cache list command when empty or on CacheError."""
        mock_client = _make_mock_client()
        mock_client.cached_dates.return_value = []
        mock_client_class.return_value = mock_client

        empty_result = self.runner.invoke(app, ["cache", "list"])
        assert empty_result.exit_code == 0
        assert "No cached files found" in empty_result.stdout

        mock_client.cached_dates.side_effect = CacheError("disk error")
        err_result = self.runner.invoke(app, ["cache", "list"])
        assert err_result.exit_code == 1
        assert mock_client.__exit__.call_count == 2

    @patch("asxshorts.cli.ShortsClient")
    def test_clear_cache(self, mock_client_class):
        """Test clear cache command."""
        mock_client = _make_mock_client()
        mock_stats = Mock()
        mock_stats.count = 5
        mock_stats.size_bytes = 1024
        mock_client.cache_stats.return_value = mock_stats
        mock_client.clear_cache.return_value = None
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["clear-cache", "--yes"])

        assert result.exit_code == 0
        mock_client.clear_cache.assert_called_once()
        mock_client.__exit__.assert_called_once()

    @patch("asxshorts.cli.ShortsClient")
    def test_cleanup_cache(self, mock_client_class):
        """Test cleanup cache command."""
        mock_client = _make_mock_client()
        mock_client.cleanup_cache.return_value = CleanupResult(
            max_age_days=30,
            dry_run=False,
            matched_files=2,
            removed_files=2,
            bytes_matched=2048,
            bytes_freed=2048,
            stale_locks_removed=0,
        )
        mock_client_class.return_value = mock_client

        result = self.runner.invoke(app, ["cleanup-cache", "--max-age", "30"])

        assert result.exit_code == 0
        mock_client.cleanup_cache.assert_called_once_with(30, dry_run=False)
        assert "2 cache files (2.0 KB)" in result.stdout
        mock_client.__exit__.assert_called_once()


class TestVersionCommand:
    """Test cases for version command."""

    def setup_method(self):
        """Set up test fixtures."""
        self.runner = CliRunner()

    @patch("asxshorts.cli.get_version")
    def test_version_command(self, mock_get_version):
        """Test version command success."""
        mock_get_version.return_value = "1.0.0"

        result = self.runner.invoke(app, ["version"])

        assert result.exit_code == 0
        assert "1.0.0" in result.stdout

    @patch("asxshorts.cli.get_version")
    def test_version_command_package_not_found(self, mock_get_version):
        """Test version command when package not found."""
        from importlib.metadata import PackageNotFoundError

        mock_get_version.side_effect = PackageNotFoundError("asxshorts")

        result = self.runner.invoke(app, ["version"])

        assert result.exit_code == 0
        assert "unknown" in result.stdout


class TestMainFunction:
    """Test cases for main function."""

    @patch("asxshorts.cli.app")
    def test_main_function(self, mock_app):
        """Test main function calls typer app."""
        from asxshorts.cli import main

        main()

        mock_app.assert_called_once()


class TestDateParsing:
    """Test cases for date parsing functionality."""

    def setup_method(self):
        """Set up test fixtures."""
        self.runner = CliRunner()

    def test_invalid_date_format(self):
        """Test invalid date format handling."""
        result = self.runner.invoke(app, ["fetch", "invalid-date"])

        assert result.exit_code == 1
        assert (
            "Invalid date format 'invalid-date'" in result.stderr
            or "Invalid date format 'invalid-date'" in result.stdout
        )

    @patch("asxshorts.cli.ShortsClient")
    def test_valid_date_formats(self, mock_client_class):
        """Test various valid date formats."""
        mock_client = _make_mock_client()
        mock_client.fetch_day.return_value = FetchResult(
            fetch_date=date.today(),
            record_count=0,
            from_cache=False,
            fetch_time_ms=100,
            url="https://example.com",
            records=[],
        )
        mock_client_class.return_value = mock_client

        # Test yesterday
        result = self.runner.invoke(app, ["fetch", "yesterday"])
        assert result.exit_code == 0
