# Changelog

## [Unreleased]

- Fix `percent_short` percentage-point units, Polars 1.x float filtering, weekday selection, pandas `groupby(..., observed=False)`, and `ShortsClient` context-manager cleanup across `examples/`, and include `examples/` in Ruff lint checks.

- Add structured `MissingDateReason` and `MissingDateInfo` entries to `RangeResult.missing_dates`, add `RangeResult.transient_failed_dates`, distinguish transient ASIC index errors (`FetchError`/`RateLimitError`) from absent dates (`NotFoundError`) in `AsicResolver`, and print per-date missing reasons, JSON `missing_dates`, and copy-paste retry commands in CLI `fetch-range`/`range`.
- Route CLI status output and diagnostics to `stderr` (with `--quiet`/`-q` suppression and `WARNING`/`ERROR` default logging levels), close `ShortsClient` sessions via `with` context managers across CLI commands, add `--timeout` and `--retries` options to `fetch`/`fetch-range`/`range`, and support `today`/`yesterday` relative dates in `fetch-range` and `range`.
- Add `available_dates()` and `latest_date()` to `AsicResolver` and `CompositeResolver`, `ShortsClient.latest_available_date()` and `ShortsClient.fetch_latest()`, and `asxshorts fetch latest` to discover and fetch the newest published ASIC report.
- Export `ShortRecord`, `ClientSettings`, `FetchResult`, `RangeResult`, and `CacheStats` from top-level `asxshorts` and tighten `[tool.mypy]` checks (`disallow_untyped_defs`, `check_untyped_defs`, `no_implicit_optional`, `warn_redundant_casts`, `warn_unused_ignores`).

- Add `CleanupResult` model, `dry_run` preview mode, and `ClientSettings.max_cache_age_days` fallback to `ShortsClient.cleanup_cache`, and expose `--dry-run` and exact count/byte summaries in `cleanup-cache` and `cache cleanup`.
- Forward `ClientSettings.cache_lock_timeout` to `CacheManager`, automatically recover stale lock files in `_acquire_lock`, harden `has_cached` and `cache_stats` against non-regular files and concurrent deletion races, display `size_human`/`oldest_file`/`newest_file` in `asxshorts cache stats`, and add `ShortsClient.cached_dates()` and `asxshorts cache list` (`--json`).
- Align empty `to_pandas([])` and `to_polars([])` DataFrame schemas with canonical `ShortRecord` columns and dtypes, clean mixed numeric sentinel values (`"-"`, `""`, `"N/A"`, `"NA"`) to nulls before DataFrame conversion, and add `include_raw: bool = False` (excluding `raw` by default).

- Index ASIC JSON feed entries by normalized date once in `AsicResolver` for O(1) lookup, rank multiple revisions by descending report version, and propagate `ClientSettings.timeout` across all URL resolvers.
- Guard CSV numeric coercion, `ShortRecord.percent_short`, and record validation against non-finite floats (`NaN`/`Inf`) and skip malformed or footer rows with invalid `asx_code` values with a warning.
- Use Sydney's calendar date for `fetch today`, `fetch yesterday`, and ASIC publish-lag notes on all hosts.
- Skip redundant probes when the ASIC index confirms a report is absent or provides one clear match. Keep fallback lookups for unusable indexes and failed verification.
- Fix double-retry amplification by defaulting `ClientSettings.http_adapter_retries` to `False`, fail immediately on permanent 4xx responses (`400`, `401`, `403`, `404`), parse RFC 9110 HTTP-date `Retry-After` headers, and populate `url` and `date_requested` on `FetchError` and `RateLimitError`.
- Reject invalid reports before caching them, decode UTF-16 and Windows-1252 CSVs, and handle Australian dollar prefixes.

- Fix ASIC `Product` and `Product Code` header mapping, strip UTF-8 BOM during CSV decoding, and populate `ShortRecord.raw` with original row values.

## [0.1.3] - 2026-12-09

- Handle non-numeric HTTP retry hints and use cross-platform atomic cache writes.
- Improve CLI help and fix Polars examples for current versions.
- Add typing, security, and package metadata checks to CI.
- Clarify the quick start, upstream report provenance, and release process.
- Update the development dependency lock to use a patched `filelock` and remove the unused Safety scanner.

## [0.1.2] - 2026-09-05

- Consolidate DataFrame conversion, record parsing, resolver HTML parsing, and CLI JSON output.
- Remove temporary files after failed cache writes while preserving cached data and releasing locks.
- Fix the successful-date count in CLI range output.
- Add regression coverage for cache write failures and real pandas/Polars conversions.
- Fix date-range iteration in examples and refresh development dependencies and CI tooling.

## [0.1.1] - 2025-10-23

- Add `http_adapter_retries` configuration flag to control urllib3 HTTPAdapter retry strategy
- Refactor data cleaning logic in adapters module
- Update retry settings default (retries now defaults to 0)
- Improve test coverage for retry settings and adapters
- Enhanced test cases for client edge cases

## [0.1.0] - 2025-10-22

- Initial release of asxshorts, a lightweight Python client for downloading official ASX short position data with local caching capabilities
- Download daily ASX short position CSV files
- Intelligent caching to minimize API calls
- Command-line interface with rich formatting
- Type-safe data models with Pydantic
- Optional pandas/polars integration
- Comprehensive error handling and logging
