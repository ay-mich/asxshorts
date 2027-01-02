"""Regression tests for the shipped example scripts in examples/."""

from __future__ import annotations

import runpy
import time
import warnings
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from asxshorts.client import ShortsClient
from asxshorts.errors import NotFoundError
from asxshorts.models import FetchResult, RangeResult, ShortRecord

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def _sample_records(report_date: date) -> list[ShortRecord]:
    """Build deterministic sample records with percentage-point short values."""
    rows: list[tuple[str, str, float | str]] = [
        ("AAA", "Alpha Resources Ltd", 22.5),
        ("BBB", "Beta Mining Ltd", 12.5),
        ("CCC", "Cobalt Energy Ltd", 7.5),
        ("EEE", "Epsilon Holdings Ltd", "-"),
        ("F01", "First Co", 1.5),
        ("F02", "Second Co", 1.5),
        ("F03", "Third Co", 1.5),
        ("F04", "Fourth Co", 1.5),
        ("F05", "Fifth Co", 1.5),
        ("F06", "Sixth Co", 1.5),
        ("F07", "Seventh Co", 1.5),
        ("F08", "Eighth Co", 1.5),
    ]
    issued = 10_000_000
    records: list[ShortRecord] = []
    for code, name, pct in rows:
        short_sold = int(pct * 100_000) if isinstance(pct, float) else 0
        records.append(
            ShortRecord(
                report_date=report_date,
                asx_code=code,
                company_name=name,
                short_sold=short_sold,
                issued_shares=issued,
                percent_short=pct,
                raw={"PRODUCT": name, "PRODUCT CODE": code},
            )
        )
    return records


def _patch_example_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> dict[str, Any]:
    """Mock network-facing ShortsClient methods, plotting, sleep, and cwd."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ASXSHORTS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("MPLBACKEND", "Agg")
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)

    try:
        import matplotlib.pyplot as plt

        monkeypatch.setattr(plt, "show", lambda *_args, **_kwargs: None)
    except ImportError:
        pass

    lifecycle: dict[str, Any] = {
        "inits": 0,
        "exits": 0,
        "fetch_day_dates": [],
        "fetch_range_calls": [],
    }

    orig_init = ShortsClient.__init__
    orig_exit = ShortsClient.__exit__

    def tracked_init(self: ShortsClient, *args: Any, **kwargs: Any) -> None:
        lifecycle["inits"] += 1
        orig_init(self, *args, **kwargs)

    def tracked_exit(
        self: ShortsClient, exc_type: Any, exc_val: Any, exc_tb: Any
    ) -> None:
        lifecycle["exits"] += 1
        orig_exit(self, exc_type, exc_val, exc_tb)

    def fake_fetch_day(
        self: ShortsClient, d: date, *, force: bool = False
    ) -> FetchResult:
        lifecycle["fetch_day_dates"].append(d)
        if d.weekday() >= 5 or d < date(2022, 1, 1):
            raise NotFoundError(date_requested=d)
        records = _sample_records(d)
        return FetchResult(
            fetch_date=d,
            record_count=len(records),
            from_cache=False,
            fetch_time_ms=1.0,
            url=None,
            records=records,
        )

    def fake_fetch_range(
        self: ShortsClient, start_date: date, end_date: date, *, force: bool = False
    ) -> RangeResult:
        lifecycle["fetch_range_calls"].append((start_date, end_date))
        results: dict[date, FetchResult] = {}
        failed_dates: list[date] = []
        current = start_date
        while current <= end_date:
            if current.weekday() < 5:
                records = _sample_records(current)
                results[current] = FetchResult(
                    fetch_date=current,
                    record_count=len(records),
                    from_cache=False,
                    fetch_time_ms=1.0,
                    url=None,
                    records=records,
                )
            else:
                failed_dates.append(current)
            current += timedelta(days=1)
        return RangeResult(
            start_date=start_date,
            end_date=end_date,
            total_records=sum(r.record_count for r in results.values()),
            successful_dates=list(results.keys()),
            failed_dates=failed_dates,
            missing_dates=[],
            total_fetch_time_ms=1.0,
            results=results,
        )

    monkeypatch.setattr(ShortsClient, "__init__", tracked_init)
    monkeypatch.setattr(ShortsClient, "__exit__", tracked_exit)
    monkeypatch.setattr(ShortsClient, "fetch_day", fake_fetch_day)
    monkeypatch.setattr(ShortsClient, "fetch_range", fake_fetch_range)
    return lifecycle


@pytest.mark.parametrize(
    "script_name",
    [
        "01_basic_usage.py",
        "02_data_analysis.py",
        "03_pandas_integration.py",
        "04_polars_integration.py",
        "05_advanced_features.py",
    ],
)
def test_recent_weekday_never_returns_weekend(script_name: str) -> None:
    """Every example's recent_weekday helper always lands on a Monday-Friday."""
    script_path = EXAMPLES_DIR / script_name
    source = script_path.read_text(encoding="utf-8")
    namespace: dict[str, Any] = {}
    # Extract and compile only up to recent_weekday definition by executing AST node
    import ast

    tree = ast.parse(source, filename=str(script_path))
    fn_node = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "recent_weekday"
    )
    module = ast.Module(body=[fn_node], type_ignores=[])
    exec(
        compile(module, str(script_path), "exec"),
        {"date": date, "timedelta": timedelta},
        namespace,
    )
    recent_weekday = namespace["recent_weekday"]

    monday = date(2026, 12, 28)
    for offset in range(7):
        day = monday + timedelta(days=offset)
        picked = recent_weekday(days_ago=20, today=day)
        assert picked.weekday() < 5
        assert picked <= day - timedelta(days=20)


def test_01_basic_usage_runs_and_closes_clients(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """01_basic_usage uses weekdays, closes clients, and prints percentage points."""
    lifecycle = _patch_example_environment(monkeypatch, tmp_path)
    runpy.run_path(str(EXAMPLES_DIR / "01_basic_usage.py"), run_name="__main__")
    out = capsys.readouterr().out

    assert lifecycle["inits"] > 0
    assert lifecycle["exits"] == lifecycle["inits"]
    assert "22.50%" in out
    assert "2250.00%" not in out
    non_demo_dates = [d for d in lifecycle["fetch_day_dates"] if d != date(2024, 1, 6)]
    assert non_demo_dates
    assert all(d.weekday() < 5 for d in non_demo_dates)


def test_02_data_analysis_uses_percentage_points_and_closes_clients(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """02_data_analysis filters >10% accurately, uses weekdays, and closes clients."""
    lifecycle = _patch_example_environment(monkeypatch, tmp_path)
    runpy.run_path(str(EXAMPLES_DIR / "02_data_analysis.py"), run_name="__main__")
    out = capsys.readouterr().out

    assert lifecycle["inits"] > 0
    assert lifecycle["exits"] == lifecycle["inits"]
    assert all(d.weekday() < 5 for d in lifecycle["fetch_day_dates"])
    assert "Highly shorted (>10%): 2 stocks" in out
    assert "AAA: 22.50%" in out
    assert "2250.00%" not in out


def test_03_pandas_integration_units_observed_and_lifecycle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """03_pandas_integration uses percentage-point thresholds and groupby observed=."""
    pytest.importorskip("pandas")
    lifecycle = _patch_example_environment(monkeypatch, tmp_path)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", FutureWarning)
        runpy.run_path(
            str(EXAMPLES_DIR / "03_pandas_integration.py"), run_name="__main__"
        )

    out = capsys.readouterr().out
    observed_warnings = [
        w
        for w in caught
        if issubclass(w.category, FutureWarning) and "observed=" in str(w.message)
    ]
    assert not observed_warnings
    assert lifecycle["inits"] > 0
    assert lifecycle["exits"] == lifecycle["inits"]
    assert all(d.weekday() < 5 for d in lifecycle["fetch_day_dates"])
    assert "Stocks with >10% short interest: 2" in out
    assert "High-volume stocks with >20% short: 1" in out
    assert "AAA: 22.50%" in out
    assert "2250.00%" not in out


def test_04_polars_integration_units_and_lifecycle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """04_polars_integration runs cleanly on Polars 1.x and closes clients."""
    pytest.importorskip("polars")
    pytest.importorskip("pandas")
    lifecycle = _patch_example_environment(monkeypatch, tmp_path)
    runpy.run_path(str(EXAMPLES_DIR / "04_polars_integration.py"), run_name="__main__")
    out = capsys.readouterr().out

    assert lifecycle["inits"] > 0
    assert lifecycle["exits"] == lifecycle["inits"]
    assert all(d.weekday() < 5 for d in lifecycle["fetch_day_dates"])
    assert "Stocks with >10% short interest: 2" in out
    assert "High-volume stocks with >20% short: 1" in out
    assert "AAA: 22.50%" in out
    assert "2250.00%" not in out


def test_05_advanced_features_polars_float_filter_and_units(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """05_advanced_features filters Float64 without '-' comparison and uses >5.0."""
    pytest.importorskip("polars")
    pytest.importorskip("pandas")
    lifecycle = _patch_example_environment(monkeypatch, tmp_path)
    runpy.run_path(str(EXAMPLES_DIR / "05_advanced_features.py"), run_name="__main__")
    out = capsys.readouterr().out

    assert lifecycle["inits"] > 0
    assert lifecycle["exits"] == lifecycle["inits"]
    assert "Cache warming failed" not in out
    assert "DataFrame comparison failed" not in out
    assert "Pandas result: 3 processed records" in out
    assert "Polars result: 3 processed records" in out
    assert "2250.00%" not in out
