# ASX Shorts

[![CI](https://github.com/ay-mich/asxshorts/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ay-mich/asxshorts/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/asxshorts.svg)](https://pypi.org/project/asxshorts/)
[![Python versions](https://img.shields.io/pypi/pyversions/asxshorts.svg)](https://pypi.org/project/asxshorts/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/ay-mich/asxshorts/blob/main/LICENSE)

Turn ASIC’s daily short position reports into data you can query. ASX Shorts is a Python library and CLI for building short-interest datasets for ASX-listed securities.

- **Pull a day or a date range.** Download one daily report or collect a history in one call. Range results identify dates with and without data.
- **Start analysing immediately.** Work with typed Python records, optional pandas or Polars DataFrames, or JSON for a downstream job.
- **Reuse downloaded reports.** A local CSV cache saves repeat downloads when you rerun a notebook or extend a dataset.

![ASX Shorts fetches 659 records from ASIC and prints a typed record as JSON](https://raw.githubusercontent.com/ay-mich/asxshorts/v0.1.3/docs/demo/daily-report.png)

[API reference](https://ay-mich.github.io/asxshorts/asxshorts.html) · [Examples](https://github.com/ay-mich/asxshorts/tree/v0.1.3/examples/) · [Changelog](https://github.com/ay-mich/asxshorts/blob/v0.1.3/CHANGELOG.md)

**CLI walkthrough**

![Fetch a daily report; Inspect a security; Export a trading week; Check the local cache](https://raw.githubusercontent.com/ay-mich/asxshorts/v0.1.3/docs/demo/terminal-demo.gif)

## Install

Requires Python 3.11 or newer.

```bash
python -m pip install asxshorts
```

## Quick start

### Python

```python
from datetime import date

from asxshorts import ShortsClient

client = ShortsClient()
day = client.fetch_day(date(2024, 1, 15))
print(f"{day.record_count} records (from_cache={day.from_cache})")

for record in day.records[:3]:
    print(record.asx_code, record.percent_short)

latest = client.fetch_latest()
print(f"Latest published report: {latest.fetch_date} ({latest.record_count} records)")

period = client.fetch_range(date(2024, 1, 15), date(2024, 1, 19))
print(f"{period.total_records} records across {len(period.successful_dates)} dates")
print("Dates without results:", period.failed_dates)
for missing in period.missing_dates:
    print(missing.date, missing.reason, missing.retryable)
if period.transient_failed_dates:
    print("Retryable dates:", period.transient_failed_dates)
```

Each `ShortRecord` contains the report date and ASX code, along with fields such as shares sold short, issued shares, and percentage short when the source provides them. Use `record.model_dump(mode="json")` for a JSON-compatible dictionary. `ShortRecord`, `ClientSettings`, `FetchResult`, `RangeResult`, `MissingDateInfo`, `MissingDateReason`, and `CacheStats` are also exported directly from `asxshorts`.

An unavailable single-day report raises `NotFoundError`. A range returns successful dates alongside `failed_dates` and a structured `missing_dates` breakdown. Each `MissingDateInfo` entry records `reason` (`weekend`, `pending_publication`, `rate_limited`, `request_error`, `parse_error`, or `unknown`) and whether the date is `retryable`, while `RangeResult.transient_failed_dates` lists only retryable dates. The examples use published historical dates to account for ASIC's reporting lag.

### Command line

```bash
asxshorts fetch 2024-01-15
asxshorts fetch latest
asxshorts range 2024-01-15 2024-01-19 --output data.json
asxshorts cache stats
asxshorts cache cleanup --max-age 30
```

![ASX Shorts exports 3,251 records across five dates to JSON](https://raw.githubusercontent.com/ay-mich/asxshorts/v0.1.3/docs/demo/range-export.png)

`asxshorts fetch today`, `asxshorts fetch yesterday`, and publication lag notes use the calendar date in Sydney (`Australia/Sydney`). When a range has missing dates, `asxshorts range` / `asxshorts fetch-range` prints a per-date reason breakdown, includes `missing_dates` in JSON output, and prints a ready-to-run retry command if any dates failed transiently. Use `asxshorts fetch latest` (or `client.fetch_latest()` / `client.latest_available_date()` in Python) to discover and fetch the newest report published by ASIC.

Run `asxshorts --help` for more commands and options.

### DataFrames

Install the adapter you want.

```bash
python -m pip install "asxshorts[pandas]"
python -m pip install "asxshorts[polars]"
```

The pandas and Polars adapters share the same interface.

```python
from datetime import date

from asxshorts.adapters import create_pandas_adapter

adapter = create_pandas_adapter()
frame = adapter.fetch_range_df(date(2024, 1, 15), date(2024, 1, 19))
print(frame.head())
```

Use `create_polars_adapter()` for a Polars DataFrame. Use `to_pandas(records)` or `to_polars(records)` to convert records you already fetched.

## Configuration and caching

Configure a client in Python with `ShortsClient` or `ClientSettings`, or set environment variables such as `ASXSHORTS_CACHE_DIR`, `ASXSHORTS_BASE_URL`, and `ASXSHORTS_USER_AGENT`.

```python
from asxshorts import ClientSettings, ShortsClient

settings = ClientSettings(cache_dir="./cache", timeout=30.0, retries=3)
client = ShortsClient(settings=settings)
```

The default cache location is platform-specific.

| Platform | Default location |
| --- | --- |
| macOS | `~/Library/Caches/asxshorts/` |
| Linux | `$XDG_CACHE_HOME/asxshorts/`, falling back to `~/.cache/asxshorts/` |
| Windows | `%LOCALAPPDATA%\asxshorts\` or `%APPDATA%\asxshorts\`, with a home-directory fallback |

The cache stores one CSV per report date and uses file locks and atomic writes. Pass `force=True` in Python or `--force` in the CLI to refresh a cached report.

## Data source and license

ASIC publishes the aggregate short positions this package downloads. See the source reports and ASIC's notes on the data. [ASIC short position reports](https://www.asic.gov.au/regulatory-resources/markets/short-selling/short-position-reports-table)

The library and CLI are available under the MIT License. Refer to ASIC's notices for the downloaded reports. [Software license](https://github.com/ay-mich/asxshorts/blob/main/LICENSE)

## Contribute

See the [contribution guide](https://github.com/ay-mich/asxshorts/blob/main/CONTRIBUTING.md) for setup and checks, and the [security policy](https://github.com/ay-mich/asxshorts/security/policy) for private reporting.
