"""Tests for CLI edge cases and error handling."""

import json
from datetime import UTC, date, datetime, timedelta
from unittest.mock import MagicMock, Mock, patch

import pytest
from typer.testing import CliRunner

from asxshorts.cli import _within_publish_lag, app
from asxshorts.errors import FetchError, NotFoundError
from asxshorts.models import (
    CleanupResult,
    FetchResult,
    MissingDateInfo,
    MissingDateReason,
    RangeResult,
)


def _make_mock_client() -> MagicMock:
    """Create a MagicMock client that supports context manager usage."""
    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.__exit__.return_value = None
    return mock_client


@pytest.fixture
def runner():
    """Create a CLI test runner."""
    return CliRunner()


@pytest.fixture
def sample_fetch_result():
    """Create a sample FetchResult for testing."""
    return FetchResult(
        fetch_date=date(2024, 1, 15),
        record_count=2,
        from_cache=False,
        fetch_time_ms=100.0,
        url="https://example.com",
        records=[],
    )


@pytest.fixture
def sample_range_result():
    """Create a sample RangeResult for testing."""
    return RangeResult(
        start_date=date(2024, 1, 10),
        end_date=date(2024, 1, 12),
        total_records=2,
        total_fetch_time_ms=200.0,
        results={
            date(2024, 1, 10): FetchResult(
                fetch_date=date(2024, 1, 10),
                record_count=1,
                from_cache=False,
                fetch_time_ms=100.0,
                url="https://example.com",
                records=[],
            ),
            date(2024, 1, 12): FetchResult(
                fetch_date=date(2024, 1, 12),
                record_count=1,
                from_cache=False,
                fetch_time_ms=100.0,
                url="https://example.com",
                records=[],
            ),
        },
    )


def test_fetch_not_found_error(runner, sample_fetch_result):
    """Test fetch command with NotFoundError."""
    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.fetch_day.side_effect = NotFoundError(date(2024, 1, 15))

        result = runner.invoke(app, ["fetch", "2024-01-15"])

        assert result.exit_code == 1
        assert "No data found for 2024-01-15" in result.stderr
        mock_client.__exit__.assert_called_once()


def test_fetch_general_error(runner):
    """Test fetch command with general FetchError."""
    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.fetch_day.side_effect = FetchError("Network error")

        result = runner.invoke(app, ["fetch", "2024-01-15"])

        assert result.exit_code == 1
        assert "Fetch failed: Network error" in result.stderr
        mock_client.__exit__.assert_called_once()


def test_fetch_unexpected_error(runner):
    """Test fetch command with unexpected error."""
    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.fetch_day.side_effect = RuntimeError("Unexpected error")

        result = runner.invoke(app, ["fetch", "2024-01-15"])

        assert result.exit_code == 1
        assert "Unexpected error: Unexpected error" in result.stderr
        mock_client.__exit__.assert_called_once()


def test_fetch_range_invalid_date_order(runner):
    """Test fetch_range with invalid date order."""
    result = runner.invoke(app, ["fetch-range", "2024-01-15", "2024-01-10"])

    assert result.exit_code == 1
    assert "Start date must be <= end date" in result.stderr


def test_fetch_range_with_failed_dates(runner, sample_range_result):
    """Test fetch_range with some failed dates keeps stdout JSON valid."""
    # Modify the sample result to include a failed date (2024-01-11)
    sample_range_result.successful_dates = [date(2024, 1, 10), date(2024, 1, 12)]
    sample_range_result.failed_dates = [date(2024, 1, 11)]
    sample_range_result.results = {
        date(2024, 1, 10): sample_range_result.results[date(2024, 1, 10)],
        date(2024, 1, 12): sample_range_result.results[date(2024, 1, 12)],
    }

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client.settings.publish_lag_days = 7
        mock_client_class.return_value = mock_client
        mock_client.fetch_range.return_value = sample_range_result

        result = runner.invoke(app, ["fetch-range", "2024-01-10", "2024-01-12"])

        assert result.exit_code == 0
        assert "Found 2 total records" in result.stderr
        assert "Missing data for 1 date(s)" in result.stderr
        payload = json.loads(result.stdout)
        assert payload["total_records"] == 2
        assert payload["failed_dates"] == ["2024-01-11"]

        quiet_result = runner.invoke(
            app, ["fetch-range", "2024-01-10", "2024-01-12", "--quiet"]
        )
        assert quiet_result.exit_code == 0
        assert quiet_result.stderr == ""
        assert json.loads(quiet_result.stdout)["failed_dates"] == ["2024-01-11"]


def test_cache_info_command(runner):
    """Test cache_info command."""
    mock_stats = Mock()
    mock_stats.path = "/tmp/cache"
    mock_stats.count = 5
    mock_stats.size_bytes = 1024
    mock_stats.size_human = "1.0 KB"
    mock_stats.oldest_file = date(2024, 1, 10)
    mock_stats.newest_file = date(2024, 1, 15)

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.cache_stats.return_value = mock_stats

        result = runner.invoke(app, ["cache-info"])

        assert result.exit_code == 0
        assert "Cache Statistics:" in result.stdout
        assert "/tmp/cache" in result.stdout
        assert "5" in result.stdout
        assert "1.0 KB" in result.stdout
        assert "2024-01-10" in result.stdout
        assert "2024-01-15" in result.stdout
        mock_client.__exit__.assert_called_once()


def test_clear_cache_with_confirmation(runner):
    """Test clear_cache with user confirmation."""
    mock_stats = Mock()
    mock_stats.count = 5
    mock_stats.size_bytes = 1024

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.cache_stats.return_value = mock_stats

        # Test with confirmation (yes)
        result = runner.invoke(app, ["clear-cache"], input="y\n")

        assert result.exit_code == 0
        assert "Cache cleared" in result.stdout
        mock_client.__exit__.assert_called_once()


def test_clear_cache_without_confirmation(runner):
    """Test clear_cache without user confirmation."""
    mock_stats = Mock()
    mock_stats.count = 5
    mock_stats.size_bytes = 1024

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.cache_stats.return_value = mock_stats

        # Test without confirmation (no)
        result = runner.invoke(app, ["clear-cache"], input="n\n")

        assert result.exit_code == 0
        assert "Cancelled" in result.stdout
        mock_client.__exit__.assert_called_once()


def test_clear_cache_force(runner):
    """Test clear_cache with force flag."""
    mock_stats = Mock()
    mock_stats.count = 5
    mock_stats.size_bytes = 1024

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.cache_stats.return_value = mock_stats

        result = runner.invoke(app, ["clear-cache", "--yes"])

        assert result.exit_code == 0
        assert "Cache cleared" in result.stdout
        mock_client.__exit__.assert_called_once()


def test_clear_cache_empty(runner):
    """Test clear_cache when cache is already empty."""
    mock_stats = Mock()
    mock_stats.count = 0
    mock_stats.size_bytes = 0

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.cache_stats.return_value = mock_stats

        result = runner.invoke(app, ["clear-cache"])

        assert result.exit_code == 0
        assert "Cache is already empty" in result.stdout
        mock_client.__exit__.assert_called_once()


def test_cleanup_cache_command(runner):
    """Test cleanup_cache command."""
    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client.cleanup_cache.return_value = CleanupResult(
            max_age_days=60,
            dry_run=False,
            matched_files=2,
            removed_files=2,
            bytes_matched=1536,
            bytes_freed=1536,
            stale_locks_removed=0,
        )
        mock_client_class.return_value = mock_client

        result = runner.invoke(app, ["cleanup-cache", "--max-age", "60"])

        assert result.exit_code == 0
        assert "Removed 2 cache files (1.5 KB) older than 60 days" in result.stdout
        mock_client.cleanup_cache.assert_called_once_with(60, dry_run=False)
        mock_client.__exit__.assert_called_once()


def test_version_command(runner):
    """Test version command."""
    with patch("asxshorts.cli.get_version", return_value="1.0.0"):
        result = runner.invoke(app, ["version"])

        assert result.exit_code == 0
        assert "asxshorts 1.0.0" in result.stdout


def test_version_command_unknown(runner):
    """Test version command when version is unknown."""
    with patch("asxshorts.cli.get_version", side_effect=Exception("Not found")):
        result = runner.invoke(app, ["version"])

        assert result.exit_code == 0
        assert "asxshorts unknown" in result.stdout


def test_custom_cache_dir_option(runner, sample_fetch_result):
    """Test custom cache directory option."""
    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        with patch("asxshorts.cli.ClientSettings") as mock_settings_class:
            mock_client = _make_mock_client()
            mock_client_class.return_value = mock_client
            mock_client.fetch_day.return_value = sample_fetch_result

            result = runner.invoke(
                app, ["fetch", "2024-01-15", "--cache-dir", "/custom/cache"]
            )

            assert result.exit_code == 0
            mock_settings_class.assert_called_once_with(cache_dir="/custom/cache")


def test_fetch_with_output_file(runner, sample_fetch_result, tmp_path):
    """Test fetch command with output file."""
    output_file = tmp_path / "output.json"

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.fetch_day.return_value = sample_fetch_result

        result = runner.invoke(
            app, ["fetch", "2024-01-15", "--output", str(output_file)]
        )

        assert result.exit_code == 0
        assert f"Saved to {output_file}" in result.stderr
        assert result.stdout == ""
        assert output_file.exists()

        # Verify JSON content
        with output_file.open() as f:
            data = json.load(f)
        assert data["date"] == "2024-01-15"
        assert data["record_count"] == 2


def test_fetch_range_with_output_file(runner, sample_range_result, tmp_path):
    """Test fetch_range command with output file."""
    output_file = tmp_path / "range_output.json"

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.fetch_range.return_value = sample_range_result

        result = runner.invoke(
            app,
            ["fetch-range", "2024-01-10", "2024-01-12", "--output", str(output_file)],
        )

        assert result.exit_code == 0
        assert f"Saved to {output_file}" in result.stderr
        assert result.stdout == ""
        assert output_file.exists()

        # Verify JSON content
        with output_file.open() as f:
            data = json.load(f)
        assert data["start_date"] == "2024-01-10"
        assert data["end_date"] == "2024-01-12"


def test_fetch_with_force_option(runner, sample_fetch_result):
    """Test fetch command with force option."""
    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.fetch_day.return_value = sample_fetch_result

        result = runner.invoke(app, ["fetch", "2024-01-15", "--force"])

        assert result.exit_code == 0
        mock_client.fetch_day.assert_called_once_with(date(2024, 1, 15), force=True)


def test_setup_logging_verbose(runner, sample_fetch_result):
    """Test verbose logging setup."""
    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        with patch("asxshorts.cli.setup_logging") as mock_setup_logging:
            mock_client = _make_mock_client()
            mock_client_class.return_value = mock_client
            mock_client.fetch_day.return_value = sample_fetch_result

            result = runner.invoke(app, ["fetch", "2024-01-15", "--verbose"])

            assert result.exit_code == 0
            mock_setup_logging.assert_called_with(verbose=True, quiet=False)


def test_setup_logging_default(runner, sample_fetch_result):
    """Test default logging setup."""
    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        with patch("asxshorts.cli.setup_logging") as mock_setup_logging:
            mock_client = _make_mock_client()
            mock_client_class.return_value = mock_client
            mock_client.fetch_day.return_value = sample_fetch_result

            result = runner.invoke(app, ["fetch", "2024-01-15"])

            assert result.exit_code == 0
            mock_setup_logging.assert_called_with(verbose=False, quiet=False)


def test_setup_logging_quiet(runner, sample_fetch_result):
    """Test quiet logging setup."""
    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        with patch("asxshorts.cli.setup_logging") as mock_setup_logging:
            mock_client = _make_mock_client()
            mock_client_class.return_value = mock_client
            mock_client.fetch_day.return_value = sample_fetch_result

            result = runner.invoke(app, ["fetch", "2024-01-15", "--quiet"])

            assert result.exit_code == 0
            mock_setup_logging.assert_called_with(verbose=False, quiet=True)


def test_invalid_timeout_option(runner):
    """Test non-positive or excessive --timeout fails cleanly."""
    result = runner.invoke(app, ["fetch", "2024-01-15", "--timeout", "0"])
    assert result.exit_code == 1
    assert "--timeout must be > 0 and <= 300" in result.stderr

    over_result = runner.invoke(app, ["fetch", "2024-01-15", "--timeout", "301"])
    assert over_result.exit_code == 1
    assert "--timeout must be > 0 and <= 300" in over_result.stderr


def test_session_closed_on_cli_exit(runner, tmp_path, sample_fetch_result):
    """Verify real ShortsClient HTTP sessions are closed when CLI commands finish."""
    with (
        patch("requests.Session.close") as mock_session_close,
        patch(
            "asxshorts.client.ShortsClient.fetch_day",
            return_value=sample_fetch_result,
        ),
    ):
        result = runner.invoke(
            app,
            ["fetch", "2024-01-15", "--cache-dir", str(tmp_path), "--quiet"],
        )

    assert result.exit_code == 0
    assert json.loads(result.stdout)["date"] == "2024-01-15"
    mock_session_close.assert_called_once()


def test_parse_date_invalid_format(runner):
    """Test fetch with invalid date format."""
    result = runner.invoke(app, ["fetch", "invalid-date"])

    assert result.exit_code == 1
    assert "Invalid date format" in result.stderr


@pytest.fixture(
    params=[
        # Sydney midnight is 13:00 UTC in January and 14:00 UTC in July.
        (datetime(2026, 1, 15, 12, 59, 59, tzinfo=UTC), date(2026, 1, 15)),
        (datetime(2026, 1, 15, 13, tzinfo=UTC), date(2026, 1, 16)),
        (datetime(2026, 7, 15, 13, 59, 59, tzinfo=UTC), date(2026, 7, 15)),
        (datetime(2026, 7, 15, 14, tzinfo=UTC), date(2026, 7, 16)),
    ],
    ids=["before-aedt", "midnight-aedt", "before-aest", "midnight-aest"],
)
def sydney_today(request):
    """Freeze a UTC host clock on either side of midnight in Sydney."""
    instant, market_date = request.param
    with (
        patch("asxshorts.cli.date", wraps=date) as host_date,
        patch("asxshorts.cli.datetime", create=True) as clock,
    ):
        host_date.today.return_value = instant.date()
        clock.now.side_effect = instant.astimezone
        yield market_date


@pytest.mark.parametrize("keyword,days_ago", [("today", 0), ("yesterday", 1)])
def test_fetch_relative_date(
    runner, sample_fetch_result, sydney_today, keyword, days_ago
):
    """Resolve relative dates on the Sydney calendar."""
    with patch("asxshorts.cli.ShortsClient") as client:
        mock_client = client.return_value.__enter__.return_value
        mock_client.fetch_day.return_value = sample_fetch_result

        result = runner.invoke(app, ["fetch", keyword])

        assert result.exit_code == 0
        mock_client.fetch_day.assert_called_once_with(
            sydney_today - timedelta(days=days_ago), force=False
        )


def test_range_relative_dates_use_sydney_calendar(
    runner, sample_range_result, sydney_today
):
    """Resolve 'yesterday' and 'today' in range/fetch-range on the Sydney calendar."""
    with patch("asxshorts.cli.ShortsClient") as client:
        mock_client = client.return_value.__enter__.return_value
        mock_client.fetch_range.return_value = sample_range_result

        result = runner.invoke(app, ["range", "yesterday", "today"])

        assert result.exit_code == 0
        mock_client.fetch_range.assert_called_once_with(
            sydney_today - timedelta(days=1), sydney_today, force=False
        )


def test_publish_lag_uses_sydney_date(sydney_today):
    """Include both ends of the lag window and exclude the adjacent days."""
    assert _within_publish_lag(sydney_today, 7)
    assert _within_publish_lag(sydney_today - timedelta(days=7), 7)
    assert not _within_publish_lag(sydney_today - timedelta(days=8), 7)
    assert not _within_publish_lag(sydney_today + timedelta(days=1), 7)


def test_main_function():
    """Test main function entry point."""
    with patch("asxshorts.cli.app") as mock_app:
        from asxshorts.cli import main

        main()
        mock_app.assert_called_once()


def test_range_alias_command(runner, sample_range_result):
    """Test 'range' alias delegates to fetch-range."""
    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.fetch_range.return_value = sample_range_result

        result = runner.invoke(app, ["range", "2024-01-10", "2024-01-12"])

        assert result.exit_code == 0
        assert "Found 2 total records" in result.stderr
        payload = json.loads(result.stdout)
        assert payload["total_records"] == 2
        mock_client.fetch_range.assert_called_once_with(
            date(2024, 1, 10), date(2024, 1, 12), force=False
        )
        mock_client.__exit__.assert_called_once()


def test_cache_subcommands(runner):
    """Test 'cache stats', 'cache clear', and 'cache cleanup' aliases."""
    mock_stats = Mock()
    mock_stats.path = "/tmp/cache"
    mock_stats.count = 3
    mock_stats.size_bytes = 2048
    mock_stats.size_human = "2.0 KB"
    mock_stats.oldest_file = date(2024, 1, 1)
    mock_stats.newest_file = date(2024, 1, 3)

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client_class.return_value = mock_client
        mock_client.cache_stats.return_value = mock_stats

        stats_result = runner.invoke(app, ["cache", "stats"])
        assert stats_result.exit_code == 0
        assert "Files: 3" in stats_result.stdout
        assert "2.0 KB" in stats_result.stdout
        assert "Oldest: 2024-01-01" in stats_result.stdout
        assert "Newest: 2024-01-03" in stats_result.stdout

        clear_result = runner.invoke(app, ["cache", "clear", "--yes"])
        assert clear_result.exit_code == 0
        assert "Cache cleared" in clear_result.stdout
        mock_client.clear_cache.assert_called_once()

        mock_client.cleanup_cache.return_value = CleanupResult(
            max_age_days=14,
            dry_run=False,
            matched_files=1,
            removed_files=1,
            bytes_matched=512,
            bytes_freed=512,
            stale_locks_removed=0,
        )
        cleanup_result = runner.invoke(app, ["cache", "cleanup", "--max-age", "14"])
        assert cleanup_result.exit_code == 0
        assert "1 cache file (512 B) older than 14 days" in cleanup_result.stdout
        mock_client.cleanup_cache.assert_called_once_with(14, dry_run=False)


def test_cleanup_cache_env_default_and_dry_run(runner, tmp_path, monkeypatch):
    """Test CLI cleanup honors ASXSHORTS_MAX_CACHE_AGE_DAYS and --dry-run."""
    import os
    import time

    monkeypatch.setenv("ASXSHORTS_MAX_CACHE_AGE_DAYS", "7")

    old_file = tmp_path / "2024-01-01.csv"
    old_file.write_bytes(b"a" * 2048)
    old_time = time.time() - (10 * 24 * 3600)
    os.utime(old_file, (old_time, old_time))

    dry_result = runner.invoke(
        app, ["cleanup-cache", "--cache-dir", str(tmp_path), "--dry-run"]
    )
    assert dry_result.exit_code == 0
    assert "Dry run: would remove 1 cache file (2.0 KB) older than 7 days" in (
        dry_result.stdout
    )
    assert old_file.exists()

    alias_dry_result = runner.invoke(
        app, ["cache", "cleanup", "--cache-dir", str(tmp_path), "--dry-run"]
    )
    assert alias_dry_result.exit_code == 0
    assert "Dry run: would remove 1 cache file (2.0 KB) older than 7 days" in (
        alias_dry_result.stdout
    )
    assert old_file.exists()

    live_result = runner.invoke(app, ["cache", "cleanup", "--cache-dir", str(tmp_path)])
    assert live_result.exit_code == 0
    assert "Removed 1 cache file (2.0 KB) older than 7 days" in live_result.stdout
    assert not old_file.exists()

    empty_result = runner.invoke(app, ["cleanup-cache", "--cache-dir", str(tmp_path)])
    assert empty_result.exit_code == 0
    assert "No cache files older than 7 days removed (0 files, 0 B)" in (
        empty_result.stdout
    )


def test_fetch_not_found_weekend_and_publish_lag_notes(runner):
    """Test helpful notes for weekend dates and recent dates within publish lag."""
    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client.settings.publish_lag_days = 7
        mock_client_class.return_value = mock_client

        # Historical Saturday -> weekend note
        weekend_date = date(2024, 1, 6)
        mock_client.fetch_day.side_effect = NotFoundError(weekend_date)
        weekend_result = runner.invoke(app, ["fetch", "2024-01-06"])
        assert weekend_result.exit_code == 1
        assert "not published on weekends" in weekend_result.stderr

        # Today's date -> publish lag note
        today = date.today()
        mock_client.fetch_day.side_effect = NotFoundError(today)
        recent_result = runner.invoke(app, ["fetch", "today"])
        assert recent_result.exit_code == 1
        assert "5 - 7 day lag" in recent_result.stderr


def test_fetch_range_prints_missing_reasons_json_and_retry_command(runner, tmp_path):
    """fetch-range/range prints per-date reasons, includes missing_dates in JSON, and prints retry command."""
    output_file = tmp_path / "range.json"
    range_result = RangeResult(
        start_date=date(2024, 1, 13),
        end_date=date(2024, 1, 19),
        total_records=1,
        successful_dates=[date(2024, 1, 15)],
        failed_dates=[
            date(2024, 1, 13),
            date(2024, 1, 14),
            date(2024, 1, 16),
            date(2024, 1, 17),
            date(2024, 1, 19),
        ],
        missing_dates=[
            MissingDateInfo(date=date(2024, 1, 13), reason=MissingDateReason.WEEKEND),
            MissingDateInfo(date=date(2024, 1, 14), reason=MissingDateReason.WEEKEND),
            MissingDateInfo(
                date=date(2024, 1, 16),
                reason=MissingDateReason.RATE_LIMITED,
                detail="Rate limited, retry after 30s",
            ),
            MissingDateInfo(
                date=date(2024, 1, 17),
                reason=MissingDateReason.REQUEST_ERROR,
                detail="Timeout",
            ),
            MissingDateInfo(
                date=date(2024, 1, 19),
                reason=MissingDateReason.REQUEST_ERROR,
                detail="503",
            ),
        ],
        total_fetch_time_ms=120.0,
        results={},
    )

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client.settings.publish_lag_days = 7
        mock_client.fetch_range.return_value = range_result
        mock_client_class.return_value = mock_client

        result = runner.invoke(
            app,
            [
                "range",
                "2024-01-13",
                "2024-01-19",
                "--cache-dir",
                "/tmp/my cache",
                "--force",
                "--output",
                str(output_file),
            ],
        )

    assert result.exit_code == 0
    assert "Missing data for 5 date(s):" in result.stderr
    assert "2024-01-13: weekend" in result.stderr
    assert "2024-01-16: rate_limited (Rate limited, retry after 30s)" in result.stderr
    assert "2024-01-17: request_error (Timeout)" in result.stderr
    assert (
        "Retry transient failures: "
        "asxshorts fetch-range 2024-01-16 2024-01-17 --cache-dir '/tmp/my cache' --force "
        "&& asxshorts fetch 2024-01-19 --cache-dir '/tmp/my cache' --force"
    ) in result.stderr

    payload = json.loads(output_file.read_text(encoding="utf-8"))
    assert payload["failed_dates"] == [
        "2024-01-13",
        "2024-01-14",
        "2024-01-16",
        "2024-01-17",
        "2024-01-19",
    ]
    assert [item["reason"] for item in payload["missing_dates"]] == [
        "weekend",
        "weekend",
        "rate_limited",
        "request_error",
        "request_error",
    ]
    assert [item["retryable"] for item in payload["missing_dates"]] == [
        False,
        False,
        True,
        True,
        True,
    ]


def test_fetch_range_omits_retry_command_when_no_transient_failures(runner):
    """Non-transient missing dates do not emit a retry command."""
    range_result = RangeResult(
        start_date=date(2024, 1, 13),
        end_date=date(2024, 1, 14),
        total_records=0,
        successful_dates=[],
        failed_dates=[date(2024, 1, 13), date(2024, 1, 14)],
        missing_dates=[
            MissingDateInfo(date=date(2024, 1, 13), reason=MissingDateReason.WEEKEND),
            MissingDateInfo(date=date(2024, 1, 14), reason=MissingDateReason.UNKNOWN),
        ],
        total_fetch_time_ms=10.0,
        results={},
    )

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client.settings.publish_lag_days = 7
        mock_client.fetch_range.return_value = range_result
        mock_client_class.return_value = mock_client

        result = runner.invoke(app, ["fetch-range", "2024-01-13", "2024-01-14"])

    assert result.exit_code == 0
    assert "2024-01-13: weekend" in result.stderr
    assert "2024-01-14: unknown" in result.stderr
    assert "Retry transient failures:" not in result.stderr


def test_fetch_range_legacy_failed_dates_fallback(runner, sydney_today):
    """RangeResult with only failed_dates still prints structured reasons."""
    weekend = date(2024, 1, 6)
    historical = date(2024, 1, 1)
    recent = sydney_today
    range_result = RangeResult(
        start_date=historical,
        end_date=recent,
        total_records=0,
        successful_dates=[],
        failed_dates=[historical, weekend, recent],
        total_fetch_time_ms=10.0,
        results={},
    )

    with patch("asxshorts.cli.ShortsClient") as mock_client_class:
        mock_client = _make_mock_client()
        mock_client.settings.publish_lag_days = 7
        mock_client.fetch_range.return_value = range_result
        mock_client_class.return_value = mock_client

        result = runner.invoke(
            app, ["fetch-range", historical.isoformat(), recent.isoformat()]
        )

    assert result.exit_code == 0
    assert f"{historical.isoformat()}: unknown" in result.stderr
    assert f"{weekend.isoformat()}: weekend" in result.stderr
    assert f"{recent.isoformat()}: pending_publication" in result.stderr
    assert "Retry transient failures:" not in result.stderr
