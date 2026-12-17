"""Tests for asxshorts.parse module."""

import json
import logging
from datetime import date

import pytest

from asxshorts.client import ShortsClient
from asxshorts.parse import (
    clean_numeric_value,
    coerce_to_float,
    coerce_to_int,
    detect_delimiter,
    parse_csv_content,
    validate_records,
)


class TestDetectDelimiter:
    """Test delimiter detection functionality."""

    def test_comma_delimiter(self):
        """Test detection of comma delimiter."""
        content = "col1,col2,col3\nvalue1,value2,value3"
        delimiter = detect_delimiter(content)
        assert delimiter == ","

    def test_pipe_delimiter(self):
        """Test detection of pipe delimiter."""
        content = "col1|col2|col3\nvalue1|value2|value3"
        delimiter = detect_delimiter(content)
        assert delimiter == "|"

    def test_tab_delimiter(self):
        """Test detection of tab delimiter."""
        content = "col1\tcol2\tcol3\nvalue1\tvalue2\tvalue3"
        delimiter = detect_delimiter(content)
        assert delimiter == "\t"

    def test_semicolon_delimiter(self):
        """Test detection of semicolon delimiter."""
        content = "col1;col2;col3\nvalue1;value2;value3"
        delimiter = detect_delimiter(content)
        assert delimiter == ";"

    def test_default_delimiter(self):
        """Test default delimiter when none detected."""
        content = "col1 col2 col3\nvalue1 value2 value3"
        delimiter = detect_delimiter(content)
        assert delimiter == ","  # Should default to comma

    def test_empty_content(self):
        """Test delimiter detection with empty content."""
        delimiter = detect_delimiter("")
        assert delimiter == ","

    def test_single_line_content(self):
        """Test delimiter detection with single line."""
        content = "col1,col2,col3"
        delimiter = detect_delimiter(content)
        assert delimiter == ","


class TestCleanNumericValue:
    """Test numeric value cleaning functionality."""

    def test_clean_comma_separated(self):
        """Test cleaning comma-separated numbers."""
        assert clean_numeric_value("1,000,000") == "1000000"
        assert clean_numeric_value("1,234.56") == "1234.56"

    def test_clean_space_separated(self):
        """Test cleaning space-separated numbers."""
        assert clean_numeric_value("1 000 000") == "1000000"
        assert clean_numeric_value("1 234.56") == "1234.56"

    def test_clean_percentage(self):
        """Test cleaning percentage values."""
        assert clean_numeric_value("50%") == "50"
        assert clean_numeric_value("12.5%") == "12.5"

    def test_clean_whitespace(self):
        """Test cleaning whitespace."""
        assert clean_numeric_value("  123.45  ") == "123.45"
        assert clean_numeric_value("\t456\n") == "456"

    def test_clean_combined(self):
        """Test cleaning combined formatting."""
        assert clean_numeric_value("  1,234.56%  ") == "1234.56"
        assert clean_numeric_value("\t1 000 000%\n") == "1000000"

    def test_clean_already_clean(self):
        """Test cleaning already clean values."""
        assert clean_numeric_value("123") == "123"
        assert clean_numeric_value("123.45") == "123.45"

    def test_clean_empty_string(self):
        """Test cleaning empty string."""
        assert clean_numeric_value("") == ""
        assert clean_numeric_value("   ") == ""

    def test_clean_non_numeric(self):
        """Test cleaning non-numeric values."""
        assert clean_numeric_value("abc") == "abc"
        assert clean_numeric_value("N/A") == "N/A"


class TestCoerceToInt:
    """Test integer coercion functionality."""

    def test_coerce_valid_int(self):
        """Test coercing valid integers."""
        assert coerce_to_int("123") == 123
        assert coerce_to_int("0") == 0
        assert coerce_to_int("-456") == -456

    def test_coerce_float_to_int(self):
        """Test coercing float strings to int."""
        assert coerce_to_int("123.0") == 123
        assert coerce_to_int("456.00") == 456

    def test_coerce_formatted_numbers(self):
        """Test coercing formatted numbers."""
        assert coerce_to_int("1,000") == 1000
        assert coerce_to_int("1 000 000") == 1000000

    def test_coerce_invalid_values(self):
        """Test coercing invalid values returns original."""
        assert coerce_to_int("abc") == "abc"
        assert coerce_to_int("123.45") == 123  # Float gets converted to int
        assert coerce_to_int("") is None
        assert coerce_to_int("N/A") == "N/A"

    def test_coerce_none(self):
        """Test coercing None returns None."""
        assert coerce_to_int(None) is None

    @pytest.mark.parametrize(
        "value", ["NaN", "nan", "inf", "-inf", "Infinity", "-Infinity", "1e500"]
    )
    def test_coerce_non_finite_strings(self, value):
        """Test non-finite strings do not raise OverflowError and preserve string."""
        result = coerce_to_int(value)
        assert result == value
        assert isinstance(result, str)

    @pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
    def test_coerce_non_finite_floats(self, value):
        """Test non-finite float inputs return None safely."""
        assert coerce_to_int(value) is None


class TestCoerceToFloat:
    """Test float coercion functionality."""

    def test_coerce_valid_float(self):
        """Test coercing valid floats."""
        assert coerce_to_float("123.45") == 123.45
        assert coerce_to_float("0.0") == 0.0
        assert coerce_to_float("-456.78") == -456.78

    def test_coerce_int_to_float(self):
        """Test coercing integer strings to float."""
        assert coerce_to_float("123") == 123.0
        assert coerce_to_float("0") == 0.0

    def test_coerce_formatted_numbers(self):
        """Test coercing formatted numbers."""
        assert coerce_to_float("1,234.56") == 1234.56
        assert coerce_to_float("1 000.5") == 1000.5

    def test_coerce_percentage(self):
        """Test coercing percentage values."""
        assert coerce_to_float("50%") == 50.0
        assert coerce_to_float("12.5%") == 12.5

    def test_coerce_invalid_values(self):
        """Test coercing invalid values returns original."""
        assert coerce_to_float("abc") == "abc"
        assert coerce_to_float("") is None
        assert coerce_to_float("N/A") == "N/A"

    def test_coerce_none(self):
        """Test coercing None returns None."""
        assert coerce_to_float(None) is None

    @pytest.mark.parametrize(
        "value",
        ["NaN", "nan", "NaN%", "inf", "-inf", "Infinity", "-Infinity", "1e500"],
    )
    def test_coerce_non_finite_strings(self, value):
        """Test non-finite strings are not coerced to non-finite floats."""
        result = coerce_to_float(value)
        assert result == value
        assert isinstance(result, str)

    @pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
    def test_coerce_non_finite_floats(self, value):
        """Test non-finite float inputs return None."""
        assert coerce_to_float(value) is None


class TestParseCsvContent:
    """Test CSV content parsing functionality."""

    def test_parse_basic_csv(self):
        """Test parsing basic CSV content."""
        content = b"Product,Short Qty,Issued Qty\nCBA,1000,100000\nANZ,2000,200000"
        test_date = date(2024, 1, 15)

        records = parse_csv_content(content, test_date)

        assert len(records) == 2
        assert records[0]["asx_code"] == "CBA"  # Product maps to asx_code
        assert (
            records[0]["short_sold"] == 1000
        )  # Short Qty maps to short_sold and gets coerced to int
        assert records[1]["asx_code"] == "ANZ"

    def test_parse_with_different_delimiter(self):
        """Test parsing CSV with different delimiter."""
        content = b"Product|Short Qty|Issued Qty\nCBA|1000|100000"
        test_date = date(2024, 1, 15)

        records = parse_csv_content(content, test_date)

        assert len(records) == 1
        assert records[0]["asx_code"] == "CBA"

    def test_parse_empty_content(self):
        """Test parsing empty content."""
        content = b""
        test_date = date(2024, 1, 15)

        records = parse_csv_content(content, test_date)
        assert records == []

    def test_parse_header_only(self):
        """Test parsing content with header only."""
        content = b"Product,Short Qty,Issued Qty"
        test_date = date(2024, 1, 15)

        records = parse_csv_content(content, test_date)
        assert records == []

    def test_parse_with_quotes(self):
        """Test parsing CSV with quoted values."""
        content = b'Product,Company Name,Short Qty\nCBA,"Commonwealth Bank",1000'
        test_date = date(2024, 1, 15)

        records = parse_csv_content(content, test_date)

        assert len(records) == 1
        assert records[0]["company_name"] == "Commonwealth Bank"

    def test_parse_with_empty_fields(self):
        """Test parsing CSV with empty fields."""
        content = b"Product,Short Qty,Issued Qty\nCBA,,100000\nANZ,2000,"
        test_date = date(2024, 1, 15)

        records = parse_csv_content(content, test_date)

        assert len(records) == 2
        assert records[0]["short_sold"] is None  # Empty short qty becomes None
        assert records[1]["asx_code"] == "ANZ"

    def test_parse_malformed_csv(self):
        """Test parsing malformed CSV content."""
        content = (
            b"Product,Short Qty\nCBA,1000,extra_field\nANZ"  # Inconsistent columns
        )
        test_date = date(2024, 1, 15)

        # Should handle gracefully and parse what it can
        records = parse_csv_content(content, test_date)
        assert len(records) >= 0  # Should not crash

    def test_parse_unicode_content(self):
        """Test parsing CSV with unicode content."""
        content = "Product,Company Name\nCBA,Commonwealth Bank™".encode()
        test_date = date(2024, 1, 15)

        records = parse_csv_content(content, test_date)

        assert len(records) == 1
        assert "™" in records[0]["company_name"]

    def test_parse_large_csv(self):
        """Test parsing large CSV content."""
        # Create a large CSV with many rows
        header = "Product,Short Qty,Issued Qty\n"
        rows = "\n".join([f"STOCK{i},{i * 1000},{i * 100000}" for i in range(1000)])
        content = (header + rows).encode("utf-8")
        test_date = date(2024, 1, 15)

        records = parse_csv_content(content, test_date)

        assert len(records) == 1000
        assert records[0]["asx_code"] == "STOCK0"
        assert records[999]["asx_code"] == "STOCK999"

    def test_parse_asic_product_and_product_code_headers(self):
        """Test ASIC CSVs with both Product and Product Code columns."""
        content = (
            b"Product,Product Code,Reported Short Positions,"
            b"Total Product in Issue,"
            b"% of Total Product in Issue Reported as Short Positions\n"
            b'COMMONWEALTH BANK.,CBA,"1,250","1,670,000,000",0.07\n'
            b"BHP GROUP LIMITED,BHP,500000,5000000000,0.01\n"
        )
        test_date = date(2024, 1, 15)

        records = parse_csv_content(content, test_date)

        assert len(records) == 2
        assert records[0]["asx_code"] == "CBA"
        assert records[0]["company_name"] == "COMMONWEALTH BANK."
        assert records[0]["short_sold"] == 1250
        assert records[0]["issued_shares"] == 1670000000
        assert records[0]["percent_short"] == 0.07
        assert records[0]["raw"] == {
            "Product": "COMMONWEALTH BANK.",
            "Product Code": "CBA",
            "Reported Short Positions": "1,250",
            "Total Product in Issue": "1,670,000,000",
            "% of Total Product in Issue Reported as Short Positions": "0.07",
        }
        assert records[1]["asx_code"] == "BHP"
        assert records[1]["company_name"] == "BHP GROUP LIMITED"

    def test_parse_reversed_product_code_and_product_headers(self):
        """Test Product Code before Product still maps both fields cleanly."""
        content = (
            b"Product Code,Product,Reported Short Positions\n"
            b"cba,COMMONWEALTH BANK.,1250\n"
        )
        test_date = date(2024, 1, 15)

        records = parse_csv_content(content, test_date)

        assert len(records) == 1
        assert records[0]["asx_code"] == "CBA"
        assert records[0]["company_name"] == "COMMONWEALTH BANK."
        assert records[0]["raw"] == {
            "Product Code": "cba",
            "Product": "COMMONWEALTH BANK.",
            "Reported Short Positions": "1250",
        }

    def test_parse_legacy_product_only_keeps_company_name_none(self):
        """Test legacy Product-only CSVs continue mapping Product to asx_code."""
        content = b"Product,Short Qty,Issued Qty\ncba,1000,100000\n"
        test_date = date(2024, 1, 15)

        records = parse_csv_content(content, test_date)

        assert len(records) == 1
        assert records[0]["asx_code"] == "CBA"
        assert records[0]["company_name"] is None
        assert records[0]["raw"] == {
            "Product": "cba",
            "Short Qty": "1000",
            "Issued Qty": "100000",
        }

    def test_parse_utf8_bom_and_raw_preservation(self):
        """Test UTF-8 BOM is stripped and original row values are preserved in raw."""
        content = (
            "\ufeffProduct,Product Code,Reported Short Positions,"
            "Total Product in Issue,% Short\n"
            "ANZ GROUP HOLDINGS,ANZ,2 000,3 000 000,0.06%\n"
        ).encode()
        assert content.startswith(b"\xef\xbb\xbf")

        records = parse_csv_content(content, date(2024, 1, 15))

        assert len(records) == 1
        assert records[0]["asx_code"] == "ANZ"
        assert records[0]["company_name"] == "ANZ GROUP HOLDINGS"
        assert records[0]["short_sold"] == 2000
        assert records[0]["issued_shares"] == 3000000
        assert records[0]["percent_short"] == 0.06
        assert "Product" in records[0]["raw"]
        assert "\ufeffProduct" not in records[0]["raw"]
        assert records[0]["raw"]["Reported Short Positions"] == "2 000"
        assert records[0]["raw"]["% Short"] == "0.06%"


class TestValidateRecords:
    """Test record validation functionality."""

    def test_validate_basic_records(self):
        """Test validating basic records."""
        records = [
            {
                "asx_code": "CBA",
                "short_sold": 1000,
                "issued_shares": 100000,
                "percent_short": 1.0,
            },
            {
                "asx_code": "ANZ",
                "short_sold": 2000,
                "issued_shares": 200000,
                "percent_short": 1.0,
            },
        ]
        test_date = date(2024, 1, 15)

        validated = validate_records(records, test_date)

        assert len(validated) == 2
        assert validated[0]["asx_code"] == "CBA"
        assert validated[0]["short_sold"] == 1000
        assert validated[1]["asx_code"] == "ANZ"

    def test_validate_with_company_name(self):
        """Test validating records with company names."""
        records = [
            {
                "asx_code": "CBA",
                "company_name": "Commonwealth Bank",
                "short_sold": 1000,
                "issued_shares": 100000,
            }
        ]
        test_date = date(2024, 1, 15)

        validated = validate_records(records, test_date)

        assert len(validated) == 1
        assert validated[0]["company_name"] == "Commonwealth Bank"

    def test_validate_with_percentage(self):
        """Test validating records with percentage values."""
        records = [
            {
                "asx_code": "CBA",
                "short_sold": 1000,
                "issued_shares": 100000,
                "percent_short": 1.0,
            }
        ]
        test_date = date(2024, 1, 15)

        validated = validate_records(records, test_date)

        assert len(validated) == 1
        assert validated[0]["percent_short"] == 1.0

    def test_validate_empty_records(self):
        """Test validating empty records list."""
        records = []
        test_date = date(2024, 1, 15)

        validated = validate_records(records, test_date)
        assert validated == []

    def test_validate_missing_required_fields(self):
        """Test validating records missing required fields."""
        records = [
            {"short_sold": 1000},  # Missing asx_code
            {"asx_code": ""},  # Empty asx_code
            {},  # Empty record
        ]
        test_date = date(2024, 1, 15)

        validated = validate_records(records, test_date)

        # Should filter out invalid records
        assert len(validated) == 0

    def test_validate_with_invalid_numbers(self):
        """Test validating records with invalid numeric values."""
        records = [
            {"asx_code": "CBA", "short_sold": "invalid", "issued_shares": 100000},
            {"asx_code": "ANZ", "short_sold": 1000, "issued_shares": "invalid"},
        ]
        test_date = date(2024, 1, 15)

        validated = validate_records(records, test_date)

        # Should still include records
        assert len(validated) == 2
        assert validated[0]["asx_code"] == "CBA"
        assert validated[1]["asx_code"] == "ANZ"

    def test_validate_zero_division(self):
        """Test validating records with extreme percentage values."""
        records = [
            {
                "asx_code": "CBA",
                "short_sold": 1000,
                "issued_shares": 0,
                "percent_short": 2000.0,
            }
        ]
        test_date = date(2024, 1, 15)

        validated = validate_records(records, test_date)

        assert len(validated) == 1
        assert validated[0]["percent_short"] == 1000.0  # Should clamp to max 1000%

    def test_validate_percentage_clamping(self):
        """Test percentage value clamping."""
        records = [
            {"asx_code": "CBA", "percent_short": -5.0},  # Negative percentage
            {"asx_code": "ANZ", "percent_short": 1500.0},  # Very high percentage
        ]
        test_date = date(2024, 1, 15)

        validated = validate_records(records, test_date)

        assert len(validated) == 2
        assert validated[0]["percent_short"] == 0.0  # Clamped to 0
        assert validated[1]["percent_short"] == 1000.0  # Clamped to 1000

    def test_validate_large_dataset(self):
        """Test validating large dataset."""
        # Create large dataset
        records = []
        for i in range(1000):
            records.append(
                {
                    "asx_code": f"STOCK{i}",
                    "short_sold": i * 1000,
                    "issued_shares": i * 100000,
                }
            )

        test_date = date(2024, 1, 15)

        validated = validate_records(records, test_date)

        assert len(validated) == 1000
        assert validated[0]["asx_code"] == "STOCK0"
        assert validated[999]["asx_code"] == "STOCK999"

    def test_validate_preserves_and_normalizes_raw(self):
        """Test validate_records keeps raw mappings and defaults missing raw to {}."""
        raw_row = {"Product": "COMMONWEALTH BANK.", "Product Code": "CBA"}
        records = [
            {"asx_code": "CBA", "company_name": "COMMONWEALTH BANK.", "raw": raw_row},
            {"asx_code": "ANZ", "raw": None},
            {"asx_code": "WBC"},
        ]

        validated = validate_records(records, date(2024, 1, 15))

        assert len(validated) == 3
        assert validated[0]["raw"] == raw_row
        assert validated[1]["raw"] == {}
        assert validated[2]["raw"] == {}

    def test_validate_skips_malformed_footer_rows_with_warning(self, caplog):
        """Test blank and >10 character asx_code footer rows are skipped with warning."""
        records = [
            {"asx_code": "cba", "short_sold": 100},
            {"asx_code": "   ", "short_sold": 200},
            {"asx_code": "DISCLAIMER: DATA SUBJECT TO REVISION", "short_sold": None},
            {"asx_code": "12345678901", "short_sold": None},
            {"asx_code": "ABCDEFGHIJ", "short_sold": 300},
        ]

        with caplog.at_level(logging.WARNING, logger="asxshorts.parse"):
            validated = validate_records(records, date(2024, 1, 15))

        assert [r["asx_code"] for r in validated] == ["CBA", "ABCDEFGHIJ"]
        warning_messages = [
            rec.message for rec in caplog.records if rec.levelno == logging.WARNING
        ]
        assert len(warning_messages) == 3

    def test_validate_clears_non_finite_float_fields(self, caplog):
        """Test non-finite float values in numeric fields are cleared with warning."""
        records = [
            {
                "asx_code": "CBA",
                "short_sold": float("inf"),
                "issued_shares": float("-inf"),
                "percent_short": float("nan"),
            }
        ]

        with caplog.at_level(logging.WARNING, logger="asxshorts.parse"):
            validated = validate_records(records, date(2024, 1, 15))

        assert len(validated) == 1
        assert validated[0]["short_sold"] is None
        assert validated[0]["issued_shares"] is None
        assert validated[0]["percent_short"] is None
        assert any("non-finite" in rec.message for rec in caplog.records)


def test_full_report_resilient_parsing_and_strict_json(caplog):
    """Full report parsing handles NaN/Inf cells, footer rows, and strict JSON."""
    content = (
        b"Product,Product Code,Reported Short Positions,"
        b"Total Product in Issue,% Short\n"
        b"COMMONWEALTH BANK.,CBA,1000,100000,1.0\n"
        b"ANZ GROUP,ANZ,inf,200000,NaN\n"
        b"WESTPAC,WBC,NaN,-inf,-inf\n"
        b"Disclaimer: ASIC does not guarantee accuracy,"
        b"DISCLAIMER: ASIC DOES NOT GUARANTEE ACCURACY,,,\n"
        b"Blank footer row,   ,,,\n"
    )
    report_date = date(2024, 1, 15)

    with caplog.at_level(logging.WARNING, logger="asxshorts.parse"):
        records = ShortsClient._parse_records(content, report_date)

    assert [r.asx_code for r in records] == ["CBA", "ANZ", "WBC"]
    assert records[0].percent_short == 1.0
    assert records[1].short_sold == "inf"
    assert records[1].percent_short == "NaN"
    assert records[2].short_sold == "NaN"
    assert records[2].issued_shares == "-inf"
    assert records[2].percent_short == "-inf"

    serialized = json.dumps(
        [r.model_dump() for r in records], allow_nan=False, default=str
    )
    parsed_json = json.loads(serialized)
    assert len(parsed_json) == 3
    assert parsed_json[1]["percent_short"] == "NaN"
    assert any("footer" in rec.message for rec in caplog.records)


def test_report_encodings():
    """Keep punctuation intact in modern and legacy ASIC files."""
    text = "ASX Code,Company Name\nABC,Smith\u2019s Ltd\n"
    for encoding in ("utf-16", "utf-8-sig", "cp1252"):
        rows = parse_csv_content(text.encode(encoding), date(2024, 1, 15))
        assert rows[0]["company_name"] == "Smith\u2019s Ltd"


def test_australian_dollar_prefix():
    """Strip the whole currency marker before removing dollar signs."""
    assert clean_numeric_value("A$1,234.50") == "1234.50"


def test_header_only_report():
    """A recognized header without any rows is still a valid report."""
    assert parse_csv_content(b"ASX Code,Company Name\n", date(2024, 1, 15)) == []
