"""Optional adapters for pandas and polars integration.

This module provides lightweight helpers to convert records returned by
``ShortsClient`` into pandas or polars DataFrames without imposing hard
dependencies. Use the convenience functions ``to_pandas`` and ``to_polars``
if you already have your data, or the adapter classes to fetch and convert
in one step.

Design Principles:
- Maintain data purity: source data is preserved as-is
- Consistent behavior: both adapters handle data the same way
- Type safety: proper type conversion with error handling
- Performance: efficient conversion for each library's strengths
"""

import math
from datetime import date
from typing import Any

from .client import ShortsClient
from .parse import clean_numeric_value

# Optional dependencies are required only when their adapters are used.
try:
    import pandas as pd  # type: ignore
except Exception:  # pragma: no cover - environment without pandas
    pd = None  # type: ignore[assignment]

try:
    import polars as pl  # type: ignore
except Exception:  # pragma: no cover - environment without polars
    pl = None  # type: ignore[assignment]


CANONICAL_COLUMNS = (
    "report_date",
    "asx_code",
    "company_name",
    "short_sold",
    "issued_shares",
    "percent_short",
)
DATE_COLUMNS = ("date", "report_date")
STRING_COLUMNS = ("product", "asx_code", "company_name")
INTEGER_COLUMNS = ("short_qty", "total_qty", "short_sold", "issued_shares")
FLOAT_COLUMNS = ("short_pct", "percent_short")
NUMERIC_COLUMNS = (*INTEGER_COLUMNS, *FLOAT_COLUMNS)

_NULL_NUMERIC_TOKENS = frozenset(
    {
        "",
        "-",
        "--",
        "—",
        "n/a",
        "na",
        "n.a.",
        "null",
        "none",
        "nil",
        "nan",
        "inf",
        "+inf",
        "-inf",
        "infinity",
        "+infinity",
        "-infinity",
    }
)


def _clean_numeric_value(value: Any, *, integer: bool = False) -> int | float | None:
    """Clean numeric values consistently across adapters.

    Converts sentinel strings (such as "-", "", "N/A", "NA") and non-finite
    floats to ``None`` and normalizes formatted numbers so DataFrame schema
    inference stays uniform across rows.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if integer else float(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return int(value) if integer else value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.lower() in _NULL_NUMERIC_TOKENS:
            return None
        cleaned = clean_numeric_value(stripped)
        if not cleaned or cleaned.lower() in _NULL_NUMERIC_TOKENS:
            return None
        if integer:
            try:
                return int(cleaned)
            except ValueError:
                pass
        try:
            parsed = float(cleaned)
        except (ValueError, TypeError, OverflowError):
            return None
        if not math.isfinite(parsed):
            return None
        return int(parsed) if integer else parsed
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(parsed):
        return None
    return int(parsed) if integer else parsed


def _prepare_records_for_conversion(
    records: list[dict[str, Any]],
    *,
    include_raw: bool = False,
) -> list[dict[str, Any]]:
    """Prepare records for DataFrame conversion with consistent cleaning.

    This function applies the same data cleaning logic for both pandas and polars,
    ensuring consistent behavior while maintaining the principle of data purity
    by only cleaning at the conversion boundary.
    """
    cleaned_records = []

    for record in records:
        cleaned_record = {}
        for key, value in record.items():
            if not include_raw and key == "raw":
                continue
            if key in INTEGER_COLUMNS:
                cleaned_record[key] = _clean_numeric_value(value, integer=True)
            elif key in FLOAT_COLUMNS:
                cleaned_record[key] = _clean_numeric_value(value, integer=False)
            else:
                cleaned_record[key] = value
        cleaned_records.append(cleaned_record)

    return cleaned_records


def _apply_pandas_dtypes(df: "pd.DataFrame") -> "pd.DataFrame":
    """Apply consistent pandas column dtypes for empty and non-empty frames."""
    for col in DATE_COLUMNS:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce")
    for col in STRING_COLUMNS:
        if col in df.columns:
            df[col] = df[col].astype("string")
    for col in INTEGER_COLUMNS:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")
    for col in FLOAT_COLUMNS:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
    return df


class PandasAdapter:
    """Adapter for pandas DataFrame integration."""

    def __init__(self, client: ShortsClient):
        """Initialize with a ShortsClient instance."""
        self.client = client
        if pd is None:
            raise ImportError(
                "pandas is required for PandasAdapter. "
                "Install with: pip install 'asxshorts[pandas]'"
            )
        self.pd = pd  # type: ignore[assignment]

    def fetch_day_df(
        self, d: date, *, force: bool = False, include_raw: bool = False
    ) -> "pd.DataFrame":
        """Fetch data for a single date as pandas DataFrame.

        Args:
            d: Target date
            force: Bypass cache if True
            include_raw: Include the raw CSV row dictionary column if True

        Returns:
            pandas DataFrame with short selling data
        """
        result = self.client.fetch_day(d, force=force)
        records_dict = [record.model_dump() for record in result.records]
        return self._records_to_dataframe(records_dict, include_raw=include_raw)

    def fetch_range_df(
        self,
        start: date,
        end: date,
        *,
        force: bool = False,
        include_raw: bool = False,
    ) -> "pd.DataFrame":
        """Fetch data for a date range as pandas DataFrame.

        Args:
            start: Start date (inclusive)
            end: End date (inclusive)
            force: Bypass cache if True
            include_raw: Include the raw CSV row dictionary column if True

        Returns:
            pandas DataFrame with short selling data
        """
        result = self.client.fetch_range(start, end, force=force)
        all_records = []
        for fetch_result in result.results.values():
            all_records.extend([record.model_dump() for record in fetch_result.records])
        return self._records_to_dataframe(all_records, include_raw=include_raw)

    def _records_to_dataframe(
        self, records: list[dict[str, Any]], include_raw: bool = False
    ) -> "pd.DataFrame":
        """Convert records using the shared conversion helper."""
        return to_pandas(records, include_raw=include_raw)


class PolarsAdapter:
    """Adapter for polars DataFrame integration."""

    def __init__(self, client: ShortsClient):
        """Initialize with a ShortsClient instance."""
        self.client = client
        if pl is None:
            raise ImportError(
                "polars is required for PolarsAdapter. "
                "Install with: pip install 'asxshorts[polars]'"
            )
        self.pl = pl  # type: ignore[assignment]

    def fetch_day_df(
        self, d: date, *, force: bool = False, include_raw: bool = False
    ) -> "pl.DataFrame":
        """Fetch data for a single date as polars DataFrame.

        Args:
            d: Target date
            force: Bypass cache if True
            include_raw: Include the raw CSV row dictionary column if True

        Returns:
            polars DataFrame with short selling data
        """
        result = self.client.fetch_day(d, force=force)
        records_dict = [record.model_dump() for record in result.records]
        return self._records_to_dataframe(records_dict, include_raw=include_raw)

    def fetch_range_df(
        self,
        start: date,
        end: date,
        *,
        force: bool = False,
        include_raw: bool = False,
    ) -> "pl.DataFrame":
        """Fetch data for a date range as polars DataFrame.

        Args:
            start: Start date (inclusive)
            end: End date (inclusive)
            force: Bypass cache if True
            include_raw: Include the raw CSV row dictionary column if True

        Returns:
            polars DataFrame with short selling data
        """
        result = self.client.fetch_range(start, end, force=force)
        all_records = []
        for fetch_result in result.results.values():
            all_records.extend([record.model_dump() for record in fetch_result.records])
        return self._records_to_dataframe(all_records, include_raw=include_raw)

    def _records_to_dataframe(
        self, records: list[dict[str, Any]], include_raw: bool = False
    ) -> "pl.DataFrame":
        """Convert records using the shared conversion helper."""
        return to_polars(records, include_raw=include_raw)


def _normalize_records(data: list[Any]) -> list[dict[str, Any]]:
    """Accept model instances and dictionaries without modifying either."""
    return [item.model_dump() if hasattr(item, "model_dump") else item for item in data]


def to_pandas(
    data: list[dict[str, Any]] | list[Any],
    include_raw: bool = False,
) -> "pd.DataFrame":
    """Convert a list of records to a pandas DataFrame.

    Accepts a list of ShortRecord models or dicts (e.g., via model_dump()).
    Requires pandas to be installed. This helper has no network or client side-effects.

    Args:
        data: List of ShortRecord models or record dictionaries.
        include_raw: Include the ``raw`` column when True (excluded by default).

    Returns:
        pandas DataFrame with canonical ShortRecord columns and dtypes.
    """
    if pd is None:
        raise ImportError(
            "pandas is required for to_pandas. Install with: pip install 'asxshorts[pandas]'"
        )

    normalized = _normalize_records(data)

    if not normalized:
        columns = (
            [*CANONICAL_COLUMNS, "raw"] if include_raw else list(CANONICAL_COLUMNS)
        )
        df = pd.DataFrame(columns=columns)
        return _apply_pandas_dtypes(df)

    cleaned_records = _prepare_records_for_conversion(
        normalized, include_raw=include_raw
    )
    df = pd.DataFrame(cleaned_records)
    return _apply_pandas_dtypes(df)


def to_polars(
    data: list[dict[str, Any]] | list[Any],
    include_raw: bool = False,
) -> "pl.DataFrame":
    """Convert a list of records to a polars DataFrame.

    Accepts a list of ShortRecord models or dicts (e.g., via model_dump()).
    Requires polars to be installed. This helper has no network or client side-effects.

    Args:
        data: List of ShortRecord models or record dictionaries.
        include_raw: Include the ``raw`` column when True (excluded by default).

    Returns:
        polars DataFrame with canonical ShortRecord columns and dtypes.
    """
    if pl is None:
        raise ImportError(
            "polars is required for to_polars. Install with: pip install 'asxshorts[polars]'"
        )

    normalized = _normalize_records(data)

    if not normalized:
        schema: dict[str, Any] = {
            "report_date": pl.Date,
            "asx_code": pl.Utf8,
            "company_name": pl.Utf8,
            "short_sold": pl.Int64,
            "issued_shares": pl.Int64,
            "percent_short": pl.Float64,
        }
        if include_raw:
            schema["raw"] = pl.Object
        return pl.DataFrame(schema=schema)

    cleaned_records = _prepare_records_for_conversion(
        normalized, include_raw=include_raw
    )
    df = pl.DataFrame(cleaned_records)

    exprs: list[pl.Expr] = []
    for col in DATE_COLUMNS:
        if col in df.columns and df.schema[col] != pl.Date:
            if df.schema[col] == pl.Null:
                exprs.append(pl.col(col).cast(pl.Date, strict=False))
            else:
                exprs.append(pl.col(col).str.to_date(strict=False))
    for columns, dtype in (
        (STRING_COLUMNS, pl.Utf8),
        (INTEGER_COLUMNS, pl.Int64),
        (FLOAT_COLUMNS, pl.Float64),
    ):
        for col in columns:
            if col in df.columns:
                exprs.append(pl.col(col).cast(dtype, strict=False))

    if exprs:
        df = df.with_columns(exprs)
    return df


def create_pandas_adapter(client: ShortsClient | None = None) -> PandasAdapter:
    """Create a PandasAdapter with optional client.

    Args:
        client: ShortsClient instance, creates default if None

    Returns:
        PandasAdapter instance
    """
    if client is None:
        client = ShortsClient()
    return PandasAdapter(client)


def create_polars_adapter(client: ShortsClient | None = None) -> PolarsAdapter:
    """Create a PolarsAdapter with optional client.

    Args:
        client: ShortsClient instance, creates default if None

    Returns:
        PolarsAdapter instance
    """
    if client is None:
        client = ShortsClient()
    return PolarsAdapter(client)
