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
from src.schemas import FinancialSnapshot
from src.services.app.financials_service import (
    FinancialsService,
    contract_expiry_from_entry,
    describe_contract,
    financial_entry_warnings,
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
            {"wage": 1, "market_value": 2},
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
        "carried": False,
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


# ---------------------------------------------------------------------------
# Blank fields carried forward from the player's last entry
# ---------------------------------------------------------------------------


def _snapshot(
    in_game_date: datetime,
    *,
    wage: int = 50_000,
    market_value: int = 5_000_000,
    contract_expiry: datetime | None = JUNE_30_2029,
    release_clause: int = 20_000_000,
    sell_on_clause: int = 10,
) -> FinancialSnapshot:
    return FinancialSnapshot(
        datetime=datetime(2026, 1, 1),
        in_game_date=in_game_date,
        wage=wage,
        market_value=market_value,
        contract_expiry=contract_expiry,
        release_clause=release_clause,
        sell_on_clause=sell_on_clause,
    )


def _with_history(mock_dm: MagicMock, *snapshots: FinancialSnapshot) -> MagicMock:
    """Make the data manager return a player with these snapshots and no loan."""
    player = MagicMock()
    player.loan_in_contract_expiry = None
    player.financial_history = list(snapshots)
    mock_dm.find_player_by_id.return_value = player
    return player


LAST = datetime(2026, 9, 30)


def _saved(mock_dm: MagicMock) -> dict:
    return mock_dm.add_financial_data.call_args.args[1]


def test_blank_fields_take_the_last_entry(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """Only the wage is typed: everything else comes from the last snapshot."""
    _with_history(mock_dm, _snapshot(LAST))

    player_service.save_financial_data(
        7,
        {"wage": 60_000, "market_value": None, "contract_left": ""},
        "30/03/27",
    )

    assert _saved(mock_dm) == {
        "wage": 60_000,
        "market_value": 5_000_000,
        "release_clause": 20_000_000,
        "sell_on_clause": 10,
        "contract_expiry": JUNE_30_2029,
    }


def test_typed_zero_is_a_value_and_clears_a_clause(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """Typing 0 for a clause records 0 instead of carrying the old clause."""
    _with_history(mock_dm, _snapshot(LAST))

    player_service.save_financial_data(
        7, {"release_clause": 0, "sell_on_clause": 0}, "30/03/27"
    )

    assert _saved(mock_dm)["release_clause"] == 0
    assert _saved(mock_dm)["sell_on_clause"] == 0


def test_a_typed_contract_replaces_the_previous_one(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """A typed contract is never overridden by the carried one."""
    _with_history(mock_dm, _snapshot(LAST))

    player_service.save_financial_data(7, {"contract_left": "4y 3m"}, "30/03/27")

    assert _saved(mock_dm)["contract_expiry"] == datetime(2031, 6, 30)


def test_carry_forward_lists_exactly_the_blank_fields(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """The warning names each blank field with its display value and the source date."""
    _with_history(mock_dm, _snapshot(LAST))

    carry = player_service.get_financial_carry_forward(
        7, {"wage": 60_000, "market_value": None}, "30/03/27"
    )

    assert [(c["label"], c["value"]) for c in carry["carried"]] == [
        ("Market Value", "5,000,000"),
        ("Release Clause", "20,000,000"),
        ("Sell On Clause (%)", "10%"),
        ("Contract", "Expires 30 Jun 2029 (2y 3m left)"),
    ]
    assert carry["missing"] == []
    assert carry["from_date"] == LAST


def test_nothing_is_carried_when_everything_is_typed(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """A complete entry produces no warning."""
    _with_history(mock_dm, _snapshot(LAST))

    carry = player_service.get_financial_carry_forward(
        7,
        {
            "wage": 1,
            "market_value": 2,
            "contract_left": "2y 3m",
            "release_clause": 0,
            "sell_on_clause": 0,
        },
        "30/03/27",
    )

    assert carry["carried"] == []


def test_without_an_earlier_entry_wage_and_value_are_missing(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """A first entry still needs wage and market value; the rest default."""
    _with_history(mock_dm)

    carry = player_service.get_financial_carry_forward(7, {}, "30/03/27")

    assert carry["carried"] == []
    assert carry["missing"] == ["Wage", "Market Value"]
    assert carry["from_date"] is None
    with pytest.raises(IncompleteDataError, match="Wage, Market Value"):
        player_service.save_financial_data(
            7, {"wage": None, "market_value": None}, "30/03/27"
        )
    mock_dm.add_financial_data.assert_not_called()


def test_first_entry_defaults_clauses_and_contract_as_before(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """With nothing to carry, blank clauses and contract are simply left out."""
    _with_history(mock_dm)

    player_service.save_financial_data(7, {"wage": 1, "market_value": 2}, "30/03/27")

    assert _saved(mock_dm) == {"wage": 1, "market_value": 2, "contract_expiry": None}


def test_entry_dated_before_the_first_snapshot_has_nothing_to_carry(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """Later values are never carried back into the past."""
    _with_history(mock_dm, _snapshot(datetime(2027, 1, 1)))

    carry = player_service.get_financial_carry_forward(7, {}, "30/09/26")

    assert carry["carried"] == []
    assert carry["missing"] == ["Wage", "Market Value"]


def test_back_dated_entry_uses_the_snapshot_on_or_before_its_date(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """With two snapshots, the one before the entered date is carried."""
    _with_history(
        mock_dm,
        _snapshot(datetime(2026, 9, 30), wage=50_000),
        _snapshot(datetime(2027, 3, 1), wage=90_000),
    )

    player_service.save_financial_data(7, {"market_value": 1}, "01/12/26")

    assert _saved(mock_dm)["wage"] == 50_000


def test_previous_contract_that_has_ended_blocks_a_blank_contract(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """Carrying an expired contract would record a contract that no longer exists."""
    _with_history(mock_dm, _snapshot(LAST, contract_expiry=datetime(2027, 6, 30)))

    state = player_service.get_contract_entry_state(7, "", "02/07/27")
    assert state["valid"] is False
    assert "ended on 30 Jun 2027" in state["message"]
    with pytest.raises(ContractEntryError, match="Enter the new contract"):
        player_service.save_financial_data(7, {"wage": 1}, "02/07/27")
    mock_dm.add_financial_data.assert_not_called()


def test_previous_contract_is_still_running_on_its_last_day(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """On the expiry date itself the contract can still be carried."""
    _with_history(mock_dm, _snapshot(LAST, contract_expiry=datetime(2027, 6, 30)))

    state = player_service.get_contract_entry_state(7, "", "30/06/27")

    assert state["valid"] is True
    assert state["carried"] is True


def test_no_contract_on_the_last_entry_stays_no_contract(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """A blank contract after an entry with none records none, with no warning line."""
    _with_history(mock_dm, _snapshot(LAST, contract_expiry=None))

    state = player_service.get_contract_entry_state(7, "", "30/03/27")
    carry = player_service.get_financial_carry_forward(7, {}, "30/03/27")

    assert state["carried"] is False
    assert state["expiry"] is None
    assert all(item["key"] != "contract_left" for item in carry["carried"])


def test_blank_contract_state_previews_the_previous_contract(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """The live preview says which contract a blank entry will use."""
    _with_history(mock_dm, _snapshot(LAST))

    state = player_service.get_contract_entry_state(7, "", "30/03/27")

    assert state["carried"] is True
    assert state["expiry"] == JUNE_30_2029
    assert state["message"] == (
        "Blank: using the previous contract. Expires 30 Jun 2029 (2y 3m left)"
    )


def test_blank_contract_with_history_but_no_date_waits_for_the_date(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """Without an in-game date the previous contract can't be chosen yet."""
    _with_history(mock_dm, _snapshot(LAST))

    state = player_service.get_contract_entry_state(7, "", "")

    assert state["valid"] is True
    assert state["carried"] is False
    assert "Enter the in-game date" in state["message"]


def test_a_loaned_in_players_contract_is_not_carried(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """The loan decides the contract; the previous snapshot's is ignored."""
    player = _with_history(mock_dm, _snapshot(LAST))
    player.loan_in_contract_expiry = datetime(2027, 6, 30)

    carry = player_service.get_financial_carry_forward(7, {}, "30/03/27")

    assert all(item["key"] != "contract_left" for item in carry["carried"])


# ---------------------------------------------------------------------------
# Typed values compared with the last entry
# ---------------------------------------------------------------------------


def _previous() -> FinancialSnapshot:
    return _snapshot(
        datetime(2029, 7, 1),
        wage=20_000,
        market_value=4_000_000,
        release_clause=0,
    )


def test_entry_warnings_are_empty_without_a_previous_entry_or_typed_values() -> None:
    """With nothing to compare against, and nothing typed, there is nothing to say."""
    assert financial_entry_warnings(None, {"wage": 900_000, "market_value": 10}) == []
    assert financial_entry_warnings(_previous(), {}) == []


@pytest.mark.parametrize(
    ("wage", "warns"),
    [
        (100_000, False),  # exactly 5x is allowed
        (100_001, True),  # just over 5x
        (4_000, False),  # exactly a fifth is allowed
        (3_999, True),  # just under a fifth
        (20_000, False),
    ],
)
def test_entry_warnings_flag_wage_beyond_five_times_either_way(
    wage: int, warns: bool
) -> None:
    """A wage more than 5x above or below the last entry is flagged."""
    result = financial_entry_warnings(_previous(), {"wage": wage})
    assert bool(result) is warns
    if warns:
        assert result[0].startswith("Wage ")


def test_entry_warnings_flag_a_market_value_jump_with_the_ratio() -> None:
    """The warning names the field, the typed value, the ratio and the old value."""
    (message,) = financial_entry_warnings(_previous(), {"market_value": 33_500_000})
    assert message == "Market Value 33,500,000 is 8.4x the last entry (4,000,000)."


def test_entry_warnings_ignore_blank_and_zero_fields() -> None:
    """A blank field carries forward and a zero is refused elsewhere, so no jump."""
    assert (
        financial_entry_warnings(_previous(), {"wage": None, "market_value": 0}) == []
    )


def test_entry_warnings_accept_typed_text_amounts() -> None:
    """Text such as `1.5m` is read the same way the form reads it."""
    (message,) = financial_entry_warnings(_previous(), {"market_value": "40m"})
    assert message.startswith("Market Value 40,000,000 is 10.0x")


def test_entry_warnings_flag_a_release_clause_below_the_typed_market_value() -> None:
    """A clause under the typed market value is allowed in game but unusual."""
    (message,) = financial_entry_warnings(
        None, {"market_value": 35_500_000, "release_clause": 29_000_000}
    )
    assert "Release Clause 29,000,000 is below the Market Value (35,500,000)" in message


def test_entry_warnings_use_the_previous_market_value_when_none_is_typed() -> None:
    """With the market value left blank, the clause is judged against the last one."""
    (message,) = financial_entry_warnings(_previous(), {"release_clause": 3_000_000})
    assert "(4,000,000)" in message


@pytest.mark.parametrize("clause", [0, None, 4_000_000, 9_000_000])
def test_entry_warnings_accept_no_clause_or_a_clause_at_or_above_value(
    clause: int | None,
) -> None:
    """No clause (0 or blank) and a clause at or above value are fine."""
    assert financial_entry_warnings(_previous(), {"release_clause": clause}) == []


def test_service_warnings_compare_with_the_entry_on_or_before_the_date(
    player_service: FinancialsService, mock_dm: MagicMock
) -> None:
    """The service finds the last entry on or before the date and compares."""
    player = MagicMock()
    player.financial_history = [
        _snapshot(datetime(2029, 7, 1), wage=20_000),
        _snapshot(datetime(2031, 7, 1), wage=900_000),
    ]
    mock_dm.find_player_by_id.return_value = player

    assert player_service.get_financial_entry_warnings(
        1, {"wage": 400_000}, "01/07/30"
    ) == ["Wage 400,000 is 20.0x the last entry (20,000)."]
    assert (
        player_service.get_financial_entry_warnings(1, {"wage": 400_000}, "01/07/31")
        == []
    )
