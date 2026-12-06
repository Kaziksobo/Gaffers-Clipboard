"""Tests for the app-layer FinancialsService and its contract entry rules."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

from src.exceptions import (
    ContractEntryError,
    DataPersistenceError,
    IncompleteDataError,
)
from src.services.app.financials_service import (
    FinancialsService,
    contract_expiry_from_entry,
    describe_contract,
    parse_contract_entry,
)
from src.utils import contract_remaining_months, format_contract_remaining

SEPT_30_2026 = datetime(2026, 9, 30)
JUNE_30_2029 = datetime(2029, 6, 30)


@pytest.fixture
def mock_dm() -> MagicMock:
    """Return a MagicMock DataManager."""
    return MagicMock()


@pytest.fixture
def player_service(mock_dm: MagicMock) -> FinancialsService:
    """Return a FinancialsService wired to a mock DataManager."""
    return FinancialsService(mock_dm)


def _mock_player(name: str) -> MagicMock:
    """Return a mock Player."""
    player = MagicMock()
    player.name = name
    return player


def test_describe_contract() -> None:
    """A contract is described with its expiry and the time left."""
    assert describe_contract(JUNE_30_2029, SEPT_30_2026) == (
        "Expires 30 Jun 2029 (2y 9m left)"
    )


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text", ["2y 9m", "2y9m", "2 9", "2y 9", "2 9m", "2Y 9M", "  2y 9m  "]
)
def test_parse_accepts_every_years_and_months_form(text: str) -> None:
    """All the ways of writing 2 years 9 months read the same."""
    assert parse_contract_entry(text) == (2, 9)


@pytest.mark.parametrize("text", ["2y", "2", " 2 ", "2Y"])
def test_parse_accepts_years_only_forms(text: str) -> None:
    """Years alone are accepted, with no months."""
    assert parse_contract_entry(text) == (2, None)


@pytest.mark.parametrize("text", ["", "   "])
def test_parse_blank_means_no_contract(text: str) -> None:
    """Blank text is 'no contract recorded', not an error."""
    assert parse_contract_entry(text) is None


@pytest.mark.parametrize(
    "text",
    ["9m", "2m", "m", "y", "2y m", "2.9", "2,9", "two", "2y 9m left", "-2", "2 9 1"],
)
def test_parse_rejects_anything_else(text: str) -> None:
    """Text that isn't one of the accepted forms is refused with the examples."""
    with pytest.raises(ContractEntryError, match=r"like 2y 9m"):
        parse_contract_entry(text)


def test_parse_rejects_too_many_months() -> None:
    """Months above 11 are refused."""
    with pytest.raises(ContractEntryError, match="Months must be between 0 and 11"):
        parse_contract_entry("2y 12m")


def test_parse_rejects_too_many_years() -> None:
    """Years above the cap are refused."""
    with pytest.raises(ContractEntryError, match="Years must be between 0 and 15"):
        parse_contract_entry("16y")


# ---------------------------------------------------------------------------
# Typed entry -> expiry
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["2y 9m", "2y9m", "2 9", "2y 9", "2 9m", "2y", "2"])
def test_every_accepted_form_of_2y_9m_gives_the_same_expiry(text: str) -> None:
    """The forms listed for 2y 9m all land on 30 June 2029."""
    assert contract_expiry_from_entry(text, SEPT_30_2026) == JUNE_30_2029


def test_blank_entry_gives_no_expiry() -> None:
    """No contract typed means None."""
    assert contract_expiry_from_entry("  ", SEPT_30_2026) is None


def test_months_off_by_one_are_rejected_with_a_suggestion() -> None:
    """2y 8m on 30/09/26 misses 30 June and suggests the right reading."""
    with pytest.raises(ContractEntryError) as excinfo:
        contract_expiry_from_entry("2y 8m", SEPT_30_2026)
    message = str(excinfo.value)
    assert "doesn't end on 30 June or 31 December" in message
    assert "Did you mean 2y 9m?" in message


def test_december_expiry_is_accepted() -> None:
    """A 31 December end date is as valid as 30 June."""
    assert contract_expiry_from_entry("2y 9m", datetime(2027, 3, 12)) == datetime(
        2029, 12, 31
    )


def test_day_one_whole_years_reading_is_accepted() -> None:
    """On the first day the game shows `3y 0m` for a contract ending 30 June."""
    assert contract_expiry_from_entry("3y 0m", datetime(2026, 7, 1)) == datetime(
        2029, 6, 30
    )


def test_day_one_accepts_the_normal_reading_too() -> None:
    """`2y 11m` on 01/07 is the same 30 June expiry."""
    assert contract_expiry_from_entry("2y 11m", datetime(2026, 7, 1)) == datetime(
        2029, 6, 30
    )


def test_bare_years_are_ambiguous_on_1_july() -> None:
    """Whole years on 01/07 could mean either of two years, so are refused."""
    with pytest.raises(ContractEntryError, match="is unclear on this date"):
        contract_expiry_from_entry("3", datetime(2026, 7, 1))


@pytest.mark.parametrize("day", [29, 30])
def test_bare_years_are_ambiguous_around_30_june(day: int) -> None:
    """Whole years within two days of the boundary are refused too."""
    with pytest.raises(ContractEntryError, match="is unclear"):
        contract_expiry_from_entry("2", datetime(2027, 6, day))


def test_contract_that_has_already_ended_is_rejected() -> None:
    """`0y 0m` on 01/07 would be the 30 June just gone."""
    with pytest.raises(ContractEntryError, match="already ended"):
        contract_expiry_from_entry("0y 0m", datetime(2026, 7, 1))


@pytest.mark.parametrize("start_offset", range(0, 350, 7))
def test_sweep_exact_months_resolve_to_the_true_expiry(start_offset: int) -> None:
    """Every in-game date: what the game would show for 30/06/29 is accepted.

    Dates within two days of 30 June / 1 July are skipped for years-only text
    (deliberately ambiguous there).
    """
    on_date = datetime(2026, 7, 5) + timedelta(days=start_offset)
    months = contract_remaining_months(JUNE_30_2029, on_date)
    shown = format_contract_remaining(months)

    assert contract_expiry_from_entry(shown, on_date) == JUNE_30_2029
    assert contract_expiry_from_entry(str(months // 12), on_date) == JUNE_30_2029


@pytest.mark.parametrize("start_offset", range(0, 360, 5))
def test_sweep_wrong_months_are_rejected(start_offset: int) -> None:
    """One month either side of the true reading never lands on a contract end."""
    on_date = datetime(2026, 7, 2) + timedelta(days=start_offset)
    months = contract_remaining_months(JUNE_30_2029, on_date)

    for wrong in (months - 1, months + 1):
        # 6 months away is the only other reading that could land on 31 December.
        text = format_contract_remaining(wrong)
        with pytest.raises(ContractEntryError):
            contract_expiry_from_entry(text, on_date)


# ---------------------------------------------------------------------------
# save_financial_data
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("financial_data", "in_game_date", "expected_msg"),
    [
        ({}, "01/08/24", "Financial data fields are empty"),
        ({"wage": 50000}, "", "In-game date is required"),
        ({"wage": 50000}, "   ", "In-game date is required"),
    ],
)
def test_save_financial_data_rejects_incomplete_input(
    financial_data: dict[str, int],
    in_game_date: str,
    expected_msg: str,
    player_service: FinancialsService,
) -> None:
    """save_financial_data raises IncompleteDataError for any missing required field."""
    with pytest.raises(IncompleteDataError, match=expected_msg):
        player_service.save_financial_data(
            7,
            financial_data,
            in_game_date,  # type: ignore[arg-type]
        )


def test_save_financial_data_delegates_on_valid_input(
    player_service: FinancialsService,
    mock_dm: MagicMock,
) -> None:
    """save_financial_data delegates to DataManager when all fields are present."""
    mock_dm.find_player_by_id.return_value = None
    payload = {"wage": 50000, "market_value": 5000000}

    player_service.save_financial_data(
        7,
        payload,
        "01/08/24",  # type: ignore[arg-type]
    )

    mock_dm.add_financial_data.assert_called_once_with(
        7, {**payload, "contract_expiry": None}, "01/08/24"
    )


def test_save_financial_data_resolves_typed_contract_to_expiry(
    player_service: FinancialsService,
    mock_dm: MagicMock,
) -> None:
    """The typed contract becomes a 30 June expiry in the persisted payload."""
    mock_dm.find_player_by_id.return_value = None

    player_service.save_financial_data(
        7,
        {"wage": 1, "market_value": 2, "contract_left": "2y 9m"},  # type: ignore[arg-type]
        "30/09/26",
    )

    saved = mock_dm.add_financial_data.call_args.args[1]
    assert saved["contract_expiry"] == datetime(2029, 6, 30)
    assert "contract_left" not in saved


def test_save_financial_data_rejects_contract_that_misses_an_end_date(
    player_service: FinancialsService,
    mock_dm: MagicMock,
) -> None:
    """A typed contract not ending 30 June / 31 December is refused before saving."""
    mock_dm.find_player_by_id.return_value = None

    with pytest.raises(ContractEntryError, match="30 June or 31 December"):
        player_service.save_financial_data(
            7,
            {"wage": 1, "market_value": 2, "contract_left": "2y 8m"},  # type: ignore[arg-type]
            "30/09/26",
        )
    mock_dm.add_financial_data.assert_not_called()


def test_save_financial_data_uses_the_loan_for_a_loaned_in_player(
    player_service: FinancialsService,
    mock_dm: MagicMock,
) -> None:
    """A player on loan in takes the loan's expiry; typed text is ignored."""
    mock_dm.find_player_by_id.return_value.loan_in_contract_expiry = datetime(
        2027, 6, 30
    )

    player_service.save_financial_data(
        7,
        {"wage": 1, "market_value": 2, "contract_left": "9y 9m"},  # type: ignore[arg-type]
        "30/09/26",
    )

    saved = mock_dm.add_financial_data.call_args.args[1]
    assert saved["contract_expiry"] == datetime(2027, 6, 30)


def test_save_financial_data_wraps_backend_error(
    player_service: FinancialsService,
    mock_dm: MagicMock,
) -> None:
    """save_financial_data wraps a DataManager failure in DataPersistenceError."""
    mock_dm.add_financial_data.side_effect = RuntimeError("oops")

    mock_dm.find_player_by_id.return_value = None

    with pytest.raises(DataPersistenceError, match="Backend failed to save financial"):
        player_service.save_financial_data(
            7,
            {"wage": 1},
            "01/08/24",  # type: ignore[arg-type]
        )


# ---------------------------------------------------------------------------
# has_financial_data
# ---------------------------------------------------------------------------


def test_has_financial_data_true_when_snapshot_exists(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """A player with a current financial snapshot reports True."""
    player = _mock_player("A")
    player.current_financials = MagicMock()
    mock_dm.find_player_by_id.return_value = player
    assert player_service.has_financial_data(1) is True


def test_has_financial_data_false_without_snapshot(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """A player with no financial history reports False."""
    player = _mock_player("A")
    player.current_financials = None
    mock_dm.find_player_by_id.return_value = player
    assert player_service.has_financial_data(1) is False


def test_has_financial_data_false_for_unknown_player(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """An unknown player reports False."""
    mock_dm.find_player_by_id.return_value = None
    assert player_service.has_financial_data(99) is False


# ---------------------------------------------------------------------------
# get_contract_entry_state
# ---------------------------------------------------------------------------


def test_contract_state_previews_a_valid_entry(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """A valid entry previews the expiry and the time left."""
    mock_dm.find_player_by_id.return_value = None

    state = player_service.get_contract_entry_state(7, "2y 9m", "30/09/26")

    assert state == {
        "loan_locked": False,
        "valid": True,
        "expiry": datetime(2029, 6, 30),
        "message": "Expires 30 Jun 2029 (2y 9m left)",
    }


def test_contract_state_rejects_an_entry_that_misses_an_end_date(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """An entry that doesn't end 30 June / 31 December is invalid, with the reason."""
    mock_dm.find_player_by_id.return_value = None

    state = player_service.get_contract_entry_state(7, "2y 8m", "30/09/26")

    assert state["valid"] is False
    assert state["expiry"] is None
    assert "Did you mean 2y 9m?" in state["message"]


@pytest.mark.parametrize(
    ("contract", "date", "message"),
    [
        ("", "30/09/26", "No contract will be recorded."),
        ("2y 9m", "", "Enter the in-game date to check the contract."),
        ("2y 9m", "not a date", "Enter the in-game date to check the contract."),
    ],
)
def test_contract_state_waits_for_what_is_missing(
    contract: str,
    date: str,
    message: str,
    player_service: FinancialsService,
    mock_dm: MagicMock,
) -> None:
    """Blank contract or date is not an error, just a prompt."""
    mock_dm.find_player_by_id.return_value = None

    state = player_service.get_contract_entry_state(7, contract, date)

    assert state["valid"] is True
    assert state["expiry"] is None
    assert state["message"] == message


def test_contract_state_locks_entry_for_a_loaned_in_player(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """A player on loan in has no entry; the loan's end is described."""
    mock_dm.find_player_by_id.return_value.loan_in_contract_expiry = datetime(
        2026, 12, 31
    )

    state = player_service.get_contract_entry_state(7, "5y", "30/09/26")

    assert state["loan_locked"] is True
    assert state["expiry"] == datetime(2026, 12, 31)
    assert state["message"] == "On loan: contract ends 31 Dec 2026 (0y 3m left)"
