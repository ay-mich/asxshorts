"""Command-line interface for asxshorts."""

import json
import logging
import shlex
import traceback
from datetime import date, datetime, timedelta
from importlib.metadata import version as get_version
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import typer
from dateutil.parser import parse as parse_date

from .client import ShortsClient
from .errors import CacheError, FetchError, NotFoundError
from .models import (
    ClientSettings,
    MissingDateInfo,
    MissingDateReason,
    RangeResult,
)

if TYPE_CHECKING:
    from .models import CleanupResult


def asx_today() -> date:
    """Return the current calendar date in Sydney, including daylight saving."""
    return datetime.now(ZoneInfo("Australia/Sydney")).date()


def _within_publish_lag(d: date, lag_days: int) -> bool:
    today = asx_today()
    return d >= (today - timedelta(days=lag_days)) and d <= today


def _is_weekend(d: date) -> bool:
    return d.weekday() >= 5


def _resolve_missing_dates(
    result: RangeResult, publish_lag_days: int
) -> list[MissingDateInfo]:
    """Return structured missing-date entries, falling back for legacy RangeResult."""
    if result.missing_dates:
        return list(result.missing_dates)
    items: list[MissingDateInfo] = []
    for missing_date in result.failed_dates:
        if _is_weekend(missing_date):
            reason = MissingDateReason.WEEKEND
            detail: str | None = (
                "Weekend; ASIC does not publish short-selling reports on weekends"
            )
        elif _within_publish_lag(missing_date, publish_lag_days):
            reason = MissingDateReason.PENDING_PUBLICATION
            detail = (
                f"Within ASIC's {publish_lag_days}-day publication lag window "
                "(not yet published)"
            )
        else:
            reason = MissingDateReason.UNKNOWN
            detail = None
        items.append(MissingDateInfo(date=missing_date, reason=reason, detail=detail))
    return items


def _format_retry_command(
    dates: list[date],
    *,
    cache_dir: str | None = None,
    force: bool = False,
) -> str | None:
    """Build a copy-pasteable CLI command to retry transient failed dates."""
    if not dates:
        return None

    unique_sorted = sorted(set(dates))
    runs: list[tuple[date, date]] = []
    run_start = unique_sorted[0]
    run_end = unique_sorted[0]
    for current in unique_sorted[1:]:
        if current == run_end + timedelta(days=1):
            run_end = current
        else:
            runs.append((run_start, run_end))
            run_start = current
            run_end = current
    runs.append((run_start, run_end))

    extra_flags: list[str] = []
    if cache_dir:
        extra_flags.extend(["--cache-dir", shlex.quote(cache_dir)])
    if force:
        extra_flags.append("--force")
    suffix = f" {' '.join(extra_flags)}" if extra_flags else ""

    commands: list[str] = []
    for start, end in runs:
        if start == end:
            commands.append(f"asxshorts fetch {start.isoformat()}{suffix}")
        else:
            commands.append(
                f"asxshorts fetch-range {start.isoformat()} {end.isoformat()}{suffix}"
            )
    return " && ".join(commands)


app = typer.Typer(
    name="asxshorts",
    help="Fetch ASX short selling data with local caching",
    no_args_is_help=True,
)

# Sub-app for cache commands (kept in addition to standalone commands)
cache_app = typer.Typer(name="cache", help="Cache management commands")
app.add_typer(cache_app, name="cache")


# Global options
def setup_logging(verbose: bool = False) -> None:
    """Setup logging configuration."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _write_json(data: dict[str, Any], output: Path | None) -> None:
    """Serialize command results consistently to a file or stdout."""
    if output is None:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, default=str)
    typer.echo(f"✓ Saved to {output}")


@app.command()
def fetch(
    date_str: str = typer.Argument(
        ..., help="Date to fetch (YYYY-MM-DD, 'today' or 'yesterday' in Sydney)"
    ),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Output file path (JSON format)"
    ),
    force: bool = typer.Option(
        False, "--force", "-f", help="Force refresh, bypass cache"
    ),
    cache_dir: str | None = typer.Option(
        None, "--cache-dir", help="Custom cache directory"
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Enable verbose logging"
    ),
) -> None:
    """Fetch short selling data for a specific date."""
    setup_logging(verbose)

    # Parse date
    try:
        if date_str.lower() == "today":
            target_date = asx_today()
        elif date_str.lower() == "yesterday":
            target_date = asx_today() - timedelta(days=1)
        else:
            target_date = parse_date(date_str).date()
    except ValueError as e:
        typer.echo(f"Error: Invalid date format '{date_str}': {e}", err=True)
        raise typer.Exit(1) from e

    # Create client
    settings = ClientSettings(cache_dir=cache_dir) if cache_dir else ClientSettings()
    client = ShortsClient(settings=settings)

    try:
        # Fetch data
        typer.echo(f"Fetching data for {target_date}...")
        result = client.fetch_day(target_date, force=force)

        cache_status = " (cached)" if result.from_cache else ""
        typer.echo(
            f"✓ Found {result.record_count} records for {target_date}{cache_status}"
        )

        # Convert to JSON-serializable format
        output_data = {
            "date": target_date.isoformat(),
            "record_count": result.record_count,
            "from_cache": result.from_cache,
            "records": [record.model_dump() for record in result.records],
        }

        _write_json(output_data, output)

    except NotFoundError as e:
        typer.echo(f"✗ No data found for {target_date}", err=True)
        # Provide helpful context for recent dates or weekends
        if _within_publish_lag(target_date, client.settings.publish_lag_days):
            typer.echo(
                "Note: ASIC typically publishes short-selling data with a 5 - 7 day lag.",
                err=True,
            )
        elif _is_weekend(target_date):
            typer.echo("Note: Data is generally not published on weekends.", err=True)
        raise typer.Exit(1) from e
    except FetchError as e:
        typer.echo(f"✗ Fetch failed: {e}", err=True)
        raise typer.Exit(1) from e
    except Exception as e:
        typer.echo(f"✗ Unexpected error: {e}", err=True)
        if verbose:
            traceback.print_exc()
        raise typer.Exit(1) from e


@app.command()
def fetch_range(
    start_date: str = typer.Argument(..., help="Start date (YYYY-MM-DD format)"),
    end_date: str = typer.Argument(..., help="End date (YYYY-MM-DD format)"),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Output file path (JSON format)"
    ),
    force: bool = typer.Option(
        False, "--force", "-f", help="Force refresh, bypass cache"
    ),
    cache_dir: str | None = typer.Option(
        None, "--cache-dir", help="Custom cache directory"
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Enable verbose logging"
    ),
) -> None:
    """Fetch short selling data for a date range."""
    setup_logging(verbose)

    # Parse dates
    try:
        start = parse_date(start_date).date()
        end = parse_date(end_date).date()
    except ValueError as e:
        typer.echo(f"Error: Invalid date format: {e}", err=True)
        raise typer.Exit(1) from e

    if start > end:
        typer.echo("Error: Start date must be <= end date", err=True)
        raise typer.Exit(1)

    # Create client
    settings = ClientSettings(cache_dir=cache_dir) if cache_dir else ClientSettings()
    client = ShortsClient(settings=settings)

    try:
        # Fetch data
        typer.echo(f"Fetching data from {start} to {end}...")
        result = client.fetch_range(start, end, force=force)

        typer.echo(
            f"✓ Found {result.total_records} total records across {len(result.successful_dates)} dates"
        )
        missing_items = _resolve_missing_dates(result, client.settings.publish_lag_days)
        if missing_items:
            typer.echo(f"⚠ Missing data for {len(missing_items)} date(s):")
            for item in missing_items:
                detail_suffix = f" ({item.detail})" if item.detail else ""
                typer.echo(f"  - {item.date.isoformat()}: {item.reason}{detail_suffix}")

            transient_dates = [item.date for item in missing_items if item.retryable]
            retry_cmd = _format_retry_command(
                transient_dates, cache_dir=cache_dir, force=force
            )
            if retry_cmd:
                typer.echo(f"Retry transient failures: {retry_cmd}")

        # Convert to JSON-serializable format
        all_records = []
        for report_date, fetch_result in result.results.items():
            for record in fetch_result.records:
                record_dict = record.model_dump()
                record_dict["date"] = report_date.isoformat()
                all_records.append(record_dict)

        output_data = {
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "total_records": result.total_records,
            "successful_dates": [d.isoformat() for d in result.successful_dates],
            "failed_dates": [d.isoformat() for d in result.failed_dates],
            "missing_dates": [item.model_dump(mode="json") for item in missing_items],
            "records": all_records,
        }

        _write_json(output_data, output)

    except FetchError as e:
        typer.echo(f"✗ Fetch failed: {e}", err=True)
        raise typer.Exit(1) from e
    except Exception as e:
        typer.echo(f"✗ Unexpected error: {e}", err=True)
        if verbose:
            traceback.print_exc()
        raise typer.Exit(1) from e


# Provide alias 'range' to match README examples
@app.command(name="range")
def range_alias(
    start_date: str = typer.Argument(..., help="Start date (YYYY-MM-DD format)"),
    end_date: str = typer.Argument(..., help="End date (YYYY-MM-DD format)"),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Output file path (JSON format)"
    ),
    force: bool = typer.Option(
        False, "--force", "-f", help="Force refresh, bypass cache"
    ),
    cache_dir: str | None = typer.Option(
        None, "--cache-dir", help="Custom cache directory"
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Enable verbose logging"
    ),
) -> None:
    """Fetch short selling data for a date range (alias for fetch-range)."""
    fetch_range(
        start_date=start_date,
        end_date=end_date,
        output=output,
        force=force,
        cache_dir=cache_dir,
        verbose=verbose,
    )


@app.command()
def cache_info(
    cache_dir: str | None = typer.Option(
        None, "--cache-dir", help="Custom cache directory"
    ),
) -> None:
    """Show cache statistics."""
    settings = ClientSettings(cache_dir=cache_dir) if cache_dir else ClientSettings()
    client = ShortsClient(settings=settings)
    stats = client.cache_stats()

    typer.echo("Cache Statistics:")
    typer.echo(f"  Path: {stats.path}")
    typer.echo(f"  Files: {stats.count}")
    typer.echo(f"  Size: {stats.size_bytes:,} bytes ({stats.size_human})")
    if stats.oldest_file is not None:
        typer.echo(f"  Oldest: {stats.oldest_file}")
    if stats.newest_file is not None:
        typer.echo(f"  Newest: {stats.newest_file}")


# Add as subcommand: cache stats
@cache_app.command(name="stats")
def cache_stats_cmd(
    cache_dir: str | None = typer.Option(
        None, "--cache-dir", help="Custom cache directory"
    ),
) -> None:
    """Show cache statistics (alias)."""
    cache_info(cache_dir=cache_dir)


@cache_app.command(name="list")
def cache_list_cmd(
    cache_dir: str | None = typer.Option(
        None, "--cache-dir", help="Custom cache directory"
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Output cached dates as JSON"
    ),
) -> None:
    """List cached report dates."""
    settings = ClientSettings(cache_dir=cache_dir) if cache_dir else ClientSettings()
    client = ShortsClient(settings=settings)
    try:
        dates = client.cached_dates()
    except CacheError as e:
        typer.echo(f"✗ Failed to list cache: {e}", err=True)
        raise typer.Exit(1) from e

    if json_output:
        payload = {
            "path": str(client.cache.cache_dir),
            "count": len(dates),
            "dates": [d.isoformat() for d in dates],
        }
        typer.echo(json.dumps(payload, indent=2))
        return

    if not dates:
        typer.echo("No cached files found")
        return

    for cached_date in dates:
        typer.echo(cached_date.isoformat())


@app.command()
def clear_cache(
    cache_dir: str | None = typer.Option(
        None, "--cache-dir", help="Custom cache directory"
    ),
    confirm: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt"),
) -> None:
    """Clear all cached files."""
    settings = ClientSettings(cache_dir=cache_dir) if cache_dir else ClientSettings()
    client = ShortsClient(settings=settings)
    stats = client.cache_stats()

    if stats.count == 0:
        typer.echo("Cache is already empty")
        return

    if not confirm:
        proceed = typer.confirm(
            f"Clear {stats.count} cached files ({stats.size_bytes / 1024 / 1024:.1f} MB)?"
        )
        if not proceed:
            typer.echo("Cancelled")
            return

    client.clear_cache()
    typer.echo("✓ Cache cleared")


# Add as subcommand: cache clear
@cache_app.command(name="clear")
def cache_clear_cmd(
    cache_dir: str | None = typer.Option(
        None, "--cache-dir", help="Custom cache directory"
    ),
    confirm: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt"),
) -> None:
    """Clear all cached files (alias)."""
    clear_cache(cache_dir=cache_dir, confirm=confirm)


def _format_cleanup_summary(result: "CleanupResult") -> str:
    """Format a human-readable summary line for cache cleanup results."""
    if result.dry_run:
        if result.matched_files == 0 and result.stale_locks_matched == 0:
            return (
                f"Dry run: no cache files older than {result.max_age_days} "
                "days found (0 B)"
            )
        file_word = "file" if result.matched_files == 1 else "files"
        msg = (
            f"Dry run: would remove {result.matched_files} cache {file_word} "
            f"({result.bytes_matched_human}) older than {result.max_age_days} days"
        )
        if result.stale_locks_matched > 0:
            lock_word = "lock" if result.stale_locks_matched == 1 else "locks"
            msg += f" and {result.stale_locks_matched} stale {lock_word}"
        return msg

    if result.removed_files == 0 and result.stale_locks_removed == 0:
        return (
            f"No cache files older than {result.max_age_days} days removed "
            "(0 files, 0 B)"
        )
    file_word = "file" if result.removed_files == 1 else "files"
    msg = (
        f"✓ Removed {result.removed_files} cache {file_word} "
        f"({result.bytes_freed_human}) older than {result.max_age_days} days"
    )
    if result.stale_locks_removed > 0:
        lock_word = "lock" if result.stale_locks_removed == 1 else "locks"
        msg += f" and {result.stale_locks_removed} stale {lock_word}"
    return msg


@app.command()
def cleanup_cache(
    max_age_days: int | None = typer.Option(
        None,
        "--max-age",
        min=0,
        help="Remove files older than this many days (defaults to setting)",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Preview files that would be removed without deleting them",
    ),
    cache_dir: str | None = typer.Option(
        None, "--cache-dir", help="Custom cache directory"
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Enable verbose logging"
    ),
) -> None:
    """Remove old cached files."""
    setup_logging(verbose)

    settings = ClientSettings(cache_dir=cache_dir) if cache_dir else ClientSettings()
    client = ShortsClient(settings=settings)
    result = client.cleanup_cache(max_age_days, dry_run=dry_run)
    typer.echo(_format_cleanup_summary(result))


# Add as subcommand: cache cleanup
@cache_app.command(name="cleanup")
def cache_cleanup_cmd(
    max_age_days: int | None = typer.Option(
        None,
        "--max-age",
        min=0,
        help="Remove files older than this many days (defaults to setting)",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Preview files that would be removed without deleting them",
    ),
    cache_dir: str | None = typer.Option(
        None, "--cache-dir", help="Custom cache directory"
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Enable verbose logging"
    ),
) -> None:
    """Remove old cached files (alias)."""
    cleanup_cache(
        max_age_days=max_age_days,
        dry_run=dry_run,
        cache_dir=cache_dir,
        verbose=verbose,
    )


@app.command()
def version() -> None:
    """Show version information."""
    try:
        pkg_version = get_version("asxshorts")
    except Exception:
        pkg_version = "unknown"

    typer.echo(f"asxshorts {pkg_version}")


def main() -> None:
    """Main CLI entry point."""
    app()


if __name__ == "__main__":
    main()
