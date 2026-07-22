"""Unit tests for `_parse_flexible_datetime` (api/schema.py).

Pins the historically-fragile tz behavior: naive/compact strings are assumed UTC,
while explicit-offset strings and `datetime` inputs pass through untouched (the
documented asymmetry — this test guards current behavior, it does not change it).
"""

from datetime import UTC, datetime

import pytest

from weather_api.api.schema import _parse_flexible_datetime

UTC_1015 = datetime(2023, 12, 15, 10, 0, 0, tzinfo=UTC)


class TestCompactForms:
    @pytest.mark.parametrize(
        "value",
        ["20231215T10", "20231215T1000", "20231215T100000", "20231215T100000Z"],
    )
    def test_compact_parsed_as_utc(self, value):
        assert _parse_flexible_datetime(value) == UTC_1015

    def test_compact_with_minutes(self):
        assert _parse_flexible_datetime("20231215T1030") == datetime(
            2023, 12, 15, 10, 30, tzinfo=UTC
        )


class TestNaiveDashedAndSpaceForms:
    @pytest.mark.parametrize(
        "value",
        [
            "2023-12-15T10",
            "2023-12-15T10:00",
            "2023-12-15T10:00:00",
            "2023-12-15 10",
            "2023-12-15 10:00",
            "2023-12-15 10:00:00",
        ],
    )
    def test_naive_string_assumed_utc(self, value):
        result = _parse_flexible_datetime(value)
        assert result == UTC_1015
        assert result.tzinfo is not None  # UTC attached


class TestPassthrough:
    def test_explicit_offset_string_not_coerced(self):
        # Matches none of the strptime formats -> returned unchanged (Pydantic then
        # parses it downstream and preserves the offset; it is NOT normalized to UTC).
        value = "2026-02-01T00:00:00+05:00"
        assert _parse_flexible_datetime(value) == value

    def test_dashed_z_string_falls_through(self):
        # Trailing 'Z' isn't in the strptime list -> returned unchanged for Pydantic.
        value = "2023-12-15T10:30:45Z"
        assert _parse_flexible_datetime(value) == value

    def test_naive_datetime_input_unchanged(self):
        naive = datetime(2023, 12, 15, 10)
        result = _parse_flexible_datetime(naive)
        assert result is naive
        assert result.tzinfo is None  # asymmetry: datetime input is NOT coerced to UTC

    def test_aware_datetime_input_unchanged(self):
        aware = datetime(2023, 12, 15, 10, tzinfo=UTC)
        assert _parse_flexible_datetime(aware) is aware

    def test_unparseable_string_returned_unchanged(self):
        assert _parse_flexible_datetime("not-a-date") == "not-a-date"
