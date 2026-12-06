"""Tests for the contract date helpers in src/utils.py."""

from datetime import datetime

import pytest

from src.utils import (
    add_months,
    contract_remaining_months,
    format_contract_expiry,
    format_contract_remaining,
    is_contract_expiry_date,
    loan_in_contract_expiry,
)

JUNE_30_2029 = datetime(2029, 6, 30)


# ---------------------------------------------------------------------------
# Month arithmetic
# ---------------------------------------------------------------------------


def test_add_months_clamps_to_month_end() -> None:
    """The day is clamped to the target month's length."""
    assert add_months(datetime(2026, 10, 31), 8) == datetime(2027, 6, 30)
    assert add_months(datetime(2027, 1, 31), 1) == datetime(2027, 2, 28)
    assert add_months(datetime(2027, 1, 31), -2) == datetime(2026, 11, 30)


@pytest.mark.parametrize(
    ("on_date", "expected"),
    [
        (datetime(2026, 9, 30), 33),  # 2y 9m exactly
        (datetime(2026, 10, 31), 32),  # month-end clamp: 2y 8m
        (datetime(2027, 7, 1), 23),  # 1y 11m and 29 days
        (datetime(2029, 6, 30), 0),  # the expiry itself
        (datetime(2030, 1, 1), 0),  # already expired
    ],
)
def test_contract_remaining_months(on_date: datetime, expected: int) -> None:
    """Whole months left are counted the way the game does."""
    assert contract_remaining_months(JUNE_30_2029, on_date) == expected


def test_format_remaining_and_expiry() -> None:
    """Remaining time reads like the squad list; the expiry is spelled out."""
    assert format_contract_remaining(33) == "2y 9m"
    assert format_contract_remaining(5) == "0y 5m"
    assert format_contract_expiry(JUNE_30_2029) == "30 Jun 2029"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (datetime(2029, 6, 30), True),
        (datetime(2027, 12, 31), True),
        (datetime(2029, 7, 1), False),
        (datetime(2029, 6, 29), False),
        (datetime(2029, 12, 30), False),
    ],
)
def test_is_contract_expiry_date(value: datetime, expected: bool) -> None:
    """Only 30 June and 31 December are contract end dates."""
    assert is_contract_expiry_date(value) is expected


# ---------------------------------------------------------------------------
# Loans
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "length", "expected"),
    [
        (datetime(2026, 8, 31), 1.0, datetime(2027, 6, 30)),
        (datetime(2026, 8, 31), 2.0, datetime(2028, 6, 30)),
        (datetime(2026, 8, 31), 0.5, datetime(2026, 12, 31)),
        (datetime(2027, 1, 31), 0.5, datetime(2027, 6, 30)),
    ],
)
def test_loan_in_contract_expiry(
    start: datetime, length: float, expected: datetime
) -> None:
    """A loan-in contract ends the day before the player leaves."""
    assert loan_in_contract_expiry(start, length) == expected
