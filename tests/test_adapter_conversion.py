"""Exercise conversion contracts with real optional DataFrame libraries."""

from copy import deepcopy
from datetime import date
from unittest.mock import Mock

import pytest

from asxshorts.adapters import (
    CANONICAL_COLUMNS,
    PandasAdapter,
    PolarsAdapter,
    to_pandas,
    to_polars,
)
from asxshorts.models import FetchResult, RangeResult, ShortRecord


@pytest.mark.parametrize("library", ["pandas", "polars"])
def test_conversion_preserves_values_and_input(library):
    module = pytest.importorskip(library)
    convert = to_pandas if library == "pandas" else to_polars
    records = [
        {
            "report_date": "2024-01-15",
            "asx_code": "ABC",
            "short_sold": "12",
            "issued_shares": "100",
            "percent_short": "12.0",
        },
        {
            "report_date": "2024-01-16",
            "asx_code": "DEF",
            "short_sold": "-",
            "issued_shares": "",
            "percent_short": None,
        },
    ]
    original = deepcopy(records)

    frame = convert(records)

    assert records == original
    assert list(frame["asx_code"]) == ["ABC", "DEF"]
    for column, expected in (
        ("short_sold", 12),
        ("issued_shares", 100),
        ("percent_short", 12.0),
    ):
        assert frame[column][0] == expected
        if library == "pandas":
            assert module.isna(frame[column][1])
        else:
            assert frame[column][1] is None
    actual_date = frame["report_date"][0]
    assert (actual_date.date() if library == "pandas" else actual_date) == date(
        2024, 1, 15
    )


@pytest.mark.parametrize("library", ["pandas", "polars"])
def test_fetch_adapter_matches_model_conversion(library):
    pytest.importorskip(library)
    record = ShortRecord(
        report_date=date(2024, 1, 15),
        asx_code="ABC",
        short_sold=12,
        issued_shares=100,
        percent_short=12.0,
    )
    client = Mock()
    client.fetch_day.return_value = FetchResult(
        fetch_date=record.report_date,
        record_count=1,
        from_cache=True,
        fetch_time_ms=0,
        records=[record],
    )
    adapter = PandasAdapter(client) if library == "pandas" else PolarsAdapter(client)
    convert = to_pandas if library == "pandas" else to_polars

    actual = adapter.fetch_day_df(record.report_date, force=True)

    assert actual.equals(convert([record]))
    client.fetch_day.assert_called_once_with(record.report_date, force=True)


@pytest.mark.parametrize("library", ["pandas", "polars"])
def test_empty_frame_matches_canonical_schema_and_non_empty_dtypes(library):
    module = pytest.importorskip(library)
    convert = to_pandas if library == "pandas" else to_polars
    record = ShortRecord(
        report_date=date(2024, 1, 15),
        asx_code="ABC",
        company_name=None,
        short_sold=12,
        issued_shares=100,
        percent_short=12.0,
        raw={"PRODUCT": "ABC"},
    )

    empty_df = convert([])
    non_empty_df = convert([record])

    assert list(empty_df.columns) == list(CANONICAL_COLUMNS)
    assert list(non_empty_df.columns) == list(CANONICAL_COLUMNS)
    assert len(empty_df) == 0

    if library == "pandas":
        assert empty_df.dtypes.equals(non_empty_df.dtypes)
        assert module.api.types.is_datetime64_any_dtype(empty_df["report_date"])
        assert module.api.types.is_string_dtype(empty_df["asx_code"])
        assert module.api.types.is_string_dtype(empty_df["company_name"])
        assert module.api.types.is_integer_dtype(empty_df["short_sold"])
        assert module.api.types.is_integer_dtype(empty_df["issued_shares"])
        assert module.api.types.is_float_dtype(empty_df["percent_short"])
    else:
        assert empty_df.schema == non_empty_df.schema
        assert empty_df.schema == {
            "report_date": module.Date,
            "asx_code": module.Utf8,
            "company_name": module.Utf8,
            "short_sold": module.Int64,
            "issued_shares": module.Int64,
            "percent_short": module.Float64,
        }


@pytest.mark.parametrize("library", ["pandas", "polars"])
def test_empty_range_adapter_returns_canonical_empty_frame(library):
    pytest.importorskip(library)
    client = Mock()
    client.fetch_range.return_value = RangeResult(
        start_date=date(2024, 1, 15),
        end_date=date(2024, 1, 16),
        total_records=0,
        successful_dates=[],
        failed_dates=[],
        total_fetch_time_ms=0.0,
        results={},
    )
    adapter = PandasAdapter(client) if library == "pandas" else PolarsAdapter(client)
    convert = to_pandas if library == "pandas" else to_polars

    frame = adapter.fetch_range_df(date(2024, 1, 15), date(2024, 1, 16))

    assert list(frame.columns) == list(CANONICAL_COLUMNS)
    assert len(frame) == 0
    assert frame.equals(convert([]))


@pytest.mark.parametrize("library", ["pandas", "polars"])
def test_mixed_numeric_and_sentinel_values_convert_to_nulls(library):
    module = pytest.importorskip(library)
    convert = to_pandas if library == "pandas" else to_polars

    # Exceed Polars' default infer_schema_length (100) before encountering sentinels
    records: list[ShortRecord | dict] = [
        ShortRecord(
            report_date=date(2024, 1, 15),
            asx_code=f"T{i:03d}",
            company_name=f"Company {i}",
            short_sold=100 + i,
            issued_shares=1000 + i,
            percent_short=10.0,
        )
        for i in range(105)
    ]
    records.extend(
        [
            ShortRecord(
                report_date=date(2024, 1, 15),
                asx_code="NA01",
                company_name="NA One",
                short_sold="N/A",
                issued_shares="NA",
                percent_short="N/A",
            ),
            ShortRecord(
                report_date=date(2024, 1, 15),
                asx_code="NA02",
                company_name="NA Two",
                short_sold="-",
                issued_shares="",
                percent_short="NA",
            ),
        ]
    )

    frame = convert(records)

    assert len(frame) == 107
    assert list(frame.columns) == list(CANONICAL_COLUMNS)
    if library == "pandas":
        assert module.api.types.is_integer_dtype(frame["short_sold"])
        assert module.api.types.is_integer_dtype(frame["issued_shares"])
        assert module.api.types.is_float_dtype(frame["percent_short"])
        for col in ("short_sold", "issued_shares", "percent_short"):
            assert module.isna(frame[col].iloc[105])
            assert module.isna(frame[col].iloc[106])
    else:
        assert frame.schema["short_sold"] == module.Int64
        assert frame.schema["issued_shares"] == module.Int64
        assert frame.schema["percent_short"] == module.Float64
        for col in ("short_sold", "issued_shares", "percent_short"):
            assert frame[col][105] is None
            assert frame[col][106] is None


@pytest.mark.parametrize("library", ["pandas", "polars"])
def test_include_raw_option(library):
    pytest.importorskip(library)
    convert = to_pandas if library == "pandas" else to_polars
    record = ShortRecord(
        report_date=date(2024, 1, 15),
        asx_code="ABC",
        short_sold=12,
        issued_shares=100,
        percent_short=12.0,
        raw={"PRODUCT": "ABC"},
    )

    assert "raw" not in convert([record]).columns
    assert "raw" in convert([record], include_raw=True).columns
    assert "raw" in convert([], include_raw=True).columns
