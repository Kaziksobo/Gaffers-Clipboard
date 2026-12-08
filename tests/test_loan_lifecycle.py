"""Tests for loan durations, automatic loan endings and the club-status helpers."""

from collections.abc import Callable
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from src.contracts.backend import PlayerSigningPayload
from src.data_manager import DataManager
from src.schemas import LoanTerms, Player, PlayerMovement
from src.services.app.match_service import MatchService
from src.services.app.player_service import PlayerService as AppPlayerService
from src.services.data.player_service import PlayerService as DataPlayerService
from src.utils import loan_end_date
from src.views.mixins import PlayerSigningMixin

LOANEE = "Giorgi Mamardashvili"
OTHER = "Second Keeper"
HEIGHT = "6'2\""


def _loan_in(length: float = 1.0, wage: int = 50) -> PlayerSigningPayload:
    return {
        "kind": "loaned_in",
        "loan_length_seasons": length,
        "loan_wage_percentage": wage,
    }


def _payload(name: str, in_game_date: str) -> dict[str, Any]:
    return {
        "name": name,
        "age": 23,
        "height": HEIGHT,
        "weight": 190,
        "country": "Georgia",
        "in_game_date": in_game_date,
        "diving": 80,
        "handling": 79,
        "kicking": 78,
        "reflexes": 82,
        "positioning": 77,
    }


def _id(dm: DataManager, name: str) -> int:
    """Return the id of the one player with this name."""
    players = dm.find_players_by_name(name)
    assert len(players) == 1
    return players[0].id


def _add(
    dm: DataManager,
    name: str,
    in_game_date: str,
    signing: PlayerSigningPayload | None = None,
) -> None:
    """Save a keeper: a new player first time, the same record afterwards."""
    existing = dm.find_players_by_name(name)
    dm.add_or_update_player(
        player_ui_data=_payload(name, in_game_date),
        position="GK",
        in_game_date=in_game_date,
        is_gk=True,
        signing=signing,
        player_id=existing[0].id if existing else None,
    )


def _player(dm: DataManager, name: str) -> Player:
    return dm.find_players_by_name(name)[0]


def _kinds(player: Player) -> list[str]:
    return [m.kind for m in player.movement_history]


@pytest.fixture
def loaned_pair_dm(loaded_data_manager: DataManager) -> DataManager:
    """Return a career with one loan in and one loan out, both from 15/08/24."""
    _add(loaded_data_manager, LOANEE, "15/08/24", signing=_loan_in(1.0))
    _add(loaded_data_manager, OTHER, "15/08/24")
    loaded_data_manager.loan_out_player(
        _id(loaded_data_manager, OTHER), "15/08/24", 1, 50
    )
    _add(loaded_data_manager, "Third Keeper", "15/08/24")
    return loaded_data_manager


@pytest.fixture
def squad(loaded_data_manager: DataManager) -> DataManager:
    """Return a career with a loaned-in keeper (15/08/24, 1 season) and another."""
    _add(loaded_data_manager, LOANEE, "15/08/24", signing=_loan_in(1.0))
    _add(loaded_data_manager, OTHER, "15/08/24")
    return loaded_data_manager


# ---------------------------------------------------------------------------
# loan_end_date
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "length", "expected"),
    [
        # Summer window: anchored on 1 July.
        ("01/07/24", 1, "01/07/25"),
        ("15/08/24", 1, "01/07/25"),
        ("31/08/24", 0.5, "01/01/25"),
        ("15/08/24", 2, "01/07/26"),
        ("01/07/24", 0.5, "01/01/25"),
        # Winter window: anchored on 1 January.
        ("01/01/25", 0.5, "01/07/25"),
        ("20/01/25", 1, "01/01/26"),
        ("20/01/25", 2, "01/01/27"),
        # Dates between windows fall back to the latest earlier anchor.
        ("15/10/24", 0.5, "01/01/25"),
        ("15/03/25", 0.5, "01/07/25"),
        # Year rollover.
        ("15/08/29", 2, "01/07/31"),
    ],
)
def test_loan_end_date(start: str, length: float, expected: str) -> None:
    """Loans out end at window start + length (6/12/24 months)."""
    result = loan_end_date(datetime.strptime(start, "%d/%m/%y"), length)
    assert result == datetime.strptime(expected, "%d/%m/%y")


@pytest.mark.parametrize(
    ("start", "length", "expected"),
    [
        # Summer endings are on the 2nd, winter endings on the 1st.
        ("15/08/24", 1, "02/07/25"),
        ("15/08/24", 2, "02/07/26"),
        ("20/01/25", 0.5, "02/07/25"),
        ("15/08/24", 0.5, "01/01/25"),
        ("20/01/25", 1, "01/01/26"),
        ("15/08/29", 2, "02/07/31"),
    ],
)
def test_loan_in_end_date(start: str, length: float, expected: str) -> None:
    """Loans in ending in the summer end on 02/07; winter ones on 01/01."""
    result = loan_end_date(datetime.strptime(start, "%d/%m/%y"), length, loan_in=True)
    assert result == datetime.strptime(expected, "%d/%m/%y")


# ---------------------------------------------------------------------------
# Schema: terms, scheduled end, club status
# ---------------------------------------------------------------------------


def test_loan_out_records_length_and_wage_percentage(
    loaded_data_manager: DataManager,
) -> None:
    """A loan out stores both the length and the other club's wage share."""
    _add(loaded_data_manager, OTHER, "15/08/24")
    loaded_data_manager.loan_out_player(
        _id(loaded_data_manager, OTHER), "01/09/24", 1, 80
    )

    loan = _player(loaded_data_manager, OTHER).movement_history[-1]
    assert loan.kind == "loaned_out"
    assert loan.loan_terms == LoanTerms(length_seasons=1, wage_percentage=80)


def test_loan_out_needs_a_wage_percentage(loaded_data_manager: DataManager) -> None:
    """A new loan out without a wage percentage is rejected."""
    _add(loaded_data_manager, OTHER, "15/08/24")
    with pytest.raises(ValueError, match="wage percentage"):
        loaded_data_manager._record_movement(
            _id(loaded_data_manager, OTHER),
            kind="loaned_out",
            in_game_date="01/09/24",
            loan_length_seasons=1,
        )


def test_loan_out_without_a_wage_percentage_still_loads() -> None:
    """A loan out saved with a length only (earlier build) stays valid on load."""
    movement = PlayerMovement(
        kind="loaned_out",
        in_game_date="15/08/24",
        loan_terms=LoanTerms(length_seasons=1),
    )
    assert movement.loan_terms is not None
    assert movement.loan_terms.wage_percentage is None


def test_loan_terms_reject_wage_outside_range() -> None:
    """Wage percentages above 100 or below 0 are invalid for any loan."""
    with pytest.raises(ValidationError):
        LoanTerms(length_seasons=1, wage_percentage=101)


def test_loan_in_needs_a_wage_percentage() -> None:
    """A loan in is invalid without a wage percentage."""
    with pytest.raises(ValidationError):
        PlayerMovement(
            kind="loaned_in",
            in_game_date="15/08/24",
            loan_terms=LoanTerms(length_seasons=1),
        )


def test_loan_terms_with_a_length_need_a_start_date() -> None:
    """Only a legacy loan out (no terms) may be undated."""
    with pytest.raises(ValidationError):
        PlayerMovement(kind="loaned_out", loan_terms=LoanTerms(length_seasons=1))


def test_scheduled_end_and_status_for_a_loan_in(squad: DataManager) -> None:
    """A loaned-in player's end date is derived from the start and length."""
    player = _player(squad, LOANEE)

    assert player.club_status == "loaned_in"
    assert player.scheduled_loan_end == datetime(2025, 7, 2)
    assert _player(squad, OTHER).club_status == "owned"
    assert _player(squad, OTHER).scheduled_loan_end is None


def test_legacy_undated_loan_has_no_scheduled_end() -> None:
    """A loan recorded before durations existed can only end manually."""
    player = Player.model_validate(
        {
            "id": 1,
            "name": "Legacy Lad",
            "nationality": "England",
            "age": 22,
            "height": "5'8\"",
            "weight": 145,
            "positions": ["CM"],
            "loaned": True,
        }
    )
    assert player.club_status == "loaned_out"
    assert player.scheduled_loan_end is None
    assert (
        DataPlayerService().find_expired_loans(
            players=[player], as_of=datetime(2099, 1, 1), exclude_ids=set()
        )
        == []
    )


def test_movement_dated_before_the_last_one_is_rejected(
    loaded_data_manager: DataManager,
) -> None:
    """A new movement cannot be dated earlier than the last recorded one."""
    _add(loaded_data_manager, OTHER, "15/08/24")
    loaded_data_manager.loan_out_player(
        _id(loaded_data_manager, OTHER), "01/09/24", 1, 50
    )

    with pytest.raises(ValueError, match="before their last recorded movement"):
        loaded_data_manager.return_loan_player(
            _id(loaded_data_manager, OTHER), "01/08/24"
        )


def test_loan_out_requires_a_length(loaded_data_manager: DataManager) -> None:
    """Loaning a player out without a length is rejected."""
    _add(loaded_data_manager, OTHER, "15/08/24")
    with pytest.raises(ValueError, match="loan length"):
        loaded_data_manager._record_movement(
            _id(loaded_data_manager, OTHER), kind="loaned_out", in_game_date="01/09/24"
        )


# ---------------------------------------------------------------------------
# Automatic endings
# ---------------------------------------------------------------------------


def _financial(dm: DataManager, name: str, date: str) -> None:
    dm.add_financial_data(
        player_id=_id(dm, name),
        financial_data={
            "wage": "50,000",
            "market_value": "5,000,000",
            "contract_expiry": datetime(2035, 6, 30),
            "release_clause": "0",
            "sell_on_clause": 0,
        },
        in_game_date=date,
    )


def _injury(dm: DataManager, name: str, date: str) -> None:
    dm.add_injury_record(
        player_id=_id(dm, name),
        injury_data={
            "in_game_date": date,
            "injury_detail": "Sprained ankle",
            "time_out": 2,
            "time_out_unit": "Weeks",
        },
    )


def _suspension(dm: DataManager, name: str, date: str) -> None:
    dm.add_suspension_record(
        player_id=_id(dm, name),
        suspension_data={"in_game_date": date, "reason": "Red Card", "matches_out": 3},
    )


def _attributes(dm: DataManager, name: str, date: str) -> None:
    _add(dm, name, date)


def _sale(dm: DataManager, name: str, date: str) -> None:
    dm.sell_player(_id(dm, name), date)


def _match(dm: DataManager, _name: str, date: str) -> None:
    stats = {
        "possession": 50,
        "ball_recovery": 10,
        "shots": 5,
        "xg": 1.0,
        "passes": 100,
        "tackles": 10,
        "tackles_won": 5,
        "interceptions": 5,
        "saves": 2,
        "fouls_committed": 5,
        "offsides": 1,
        "corners": 3,
        "free_kicks": 4,
        "penalty_kicks": 0,
        "yellow_cards": 1,
    }
    MatchService(dm).save_match(
        match_overview={
            "in_game_date": date,
            "competition": "La Liga",
            "home_team_name": "Valencia CF",
            "away_team_name": "Sevilla",
            "home_score": 1,
            "away_score": 0,
            "home_stats": stats,
            "away_stats": stats,
        },
        player_performances=[],
    )


_TRIGGERS: dict[str, Callable[[DataManager, str, str], None]] = {
    "financial": _financial,
    "injury": _injury,
    "suspension": _suspension,
    "attributes": _attributes,
    "sale": _sale,
    "match": _match,
}


@pytest.mark.parametrize("trigger", list(_TRIGGERS))
def test_loan_in_ends_automatically_on_a_later_update(
    squad: DataManager, trigger: str
) -> None:
    """Any dated update on or after the end date ends the loan, dated at its end."""
    _TRIGGERS[trigger](squad, OTHER, "02/07/25")

    player = _player(squad, LOANEE)
    assert not player.is_active_at_club
    assert player.club_status == "loan_in_ended"
    assert player.date_left == datetime(2025, 7, 2)
    last = player.movement_history[-1]
    assert last.kind == "loan_in_ended"
    assert last.automatic is True
    assert last.in_game_date == datetime(2025, 7, 2)


def test_loan_in_is_untouched_by_an_earlier_update(squad: DataManager) -> None:
    """An update dated before the end date leaves the loan running."""
    _financial(squad, OTHER, "30/06/25")

    player = _player(squad, LOANEE)
    assert player.is_loaned_in
    assert _kinds(player) == ["loaned_in"]


def test_loan_ends_on_the_end_date_itself(squad: DataManager) -> None:
    """An update dated exactly on the end date ends the loan."""
    _financial(squad, OTHER, "02/07/25")
    assert _player(squad, LOANEE).club_status == "loan_in_ended"


def test_loan_in_survives_01_07_but_a_loan_out_ends_on_it(
    loaned_pair_dm: DataManager,
) -> None:
    """On 01/07 a loan out has ended but a loan in (ending 02/07) has not."""
    dm = loaned_pair_dm
    _financial(dm, "Third Keeper", "01/07/25")

    assert _player(dm, LOANEE).is_loaned_in
    returned = _player(dm, OTHER)
    assert returned.loaned is False
    assert returned.movement_history[-1].kind == "loan_return"


def test_players_the_update_is_about_are_not_auto_ended(squad: DataManager) -> None:
    """Updating the loanee themselves past their end date does not end the loan."""
    _financial(squad, LOANEE, "02/07/25")

    player = _player(squad, LOANEE)
    assert player.is_loaned_in
    assert len(player.financial_history) == 1

    # The next update about someone else settles them.
    _financial(squad, OTHER, "03/07/25")
    assert _player(squad, LOANEE).club_status == "loan_in_ended"


def test_loan_out_returns_automatically(loaded_data_manager: DataManager) -> None:
    """A loaned-out player comes back on their scheduled return date."""
    _add(loaded_data_manager, LOANEE, "01/08/24")
    _add(loaded_data_manager, OTHER, "01/08/24")
    loaded_data_manager.loan_out_player(
        _id(loaded_data_manager, LOANEE), "15/08/24", 0.5, 30
    )

    _financial(loaded_data_manager, OTHER, "05/01/25")

    player = _player(loaded_data_manager, LOANEE)
    assert player.loaned is False
    assert player.is_active_at_club
    assert _kinds(player) == ["signed", "loaned_out", "loan_return"]
    assert player.movement_history[-1].automatic is True
    assert player.movement_history[-1].in_game_date == datetime(2025, 1, 1)


def test_nothing_changes_when_no_loan_has_expired(squad: DataManager) -> None:
    """Updates before any end date add no automatic movements."""
    before = {p.name: _kinds(p) for p in squad.players}
    _financial(squad, OTHER, "01/09/24")
    assert {p.name: _kinds(p) for p in squad.players} == before


def test_auto_ended_loanee_can_be_signed_permanently_or_on_loan(
    squad: DataManager,
) -> None:
    """After an automatic end, the same player can be signed again either way."""
    _financial(squad, OTHER, "02/07/25")
    original_id = _player(squad, LOANEE).id

    _add(squad, LOANEE, "10/07/25", signing={"kind": "signed"})
    player = _player(squad, LOANEE)
    assert player.id == original_id
    assert _kinds(player) == ["loaned_in", "loan_in_ended", "signed"]
    assert player.club_status == "owned"
    assert player.scheduled_loan_end is None


def test_auto_ended_loanee_can_be_loaned_in_again(squad: DataManager) -> None:
    """A fresh loan-in after an automatic end gets new terms and a new end date."""
    _financial(squad, OTHER, "02/07/25")

    _add(squad, LOANEE, "10/07/25", signing=_loan_in(2.0, 70))
    player = _player(squad, LOANEE)
    assert _kinds(player) == ["loaned_in", "loan_in_ended", "loaned_in"]
    assert player.current_loan_terms == LoanTerms(length_seasons=2, wage_percentage=70)
    assert player.scheduled_loan_end == datetime(2027, 7, 2)


def test_re_signing_before_the_loan_end_date_is_rejected(squad: DataManager) -> None:
    """The chronology guard stops a signing dated before the loan ended."""
    squad.end_loan_in_player(_id(squad, LOANEE), "01/06/25")
    with pytest.raises(ValueError, match="before their last recorded movement"):
        _add(squad, LOANEE, "01/05/25", signing={"kind": "signed"})


# ---------------------------------------------------------------------------
# App-level helpers
# ---------------------------------------------------------------------------


def test_club_status_for_each_kind_of_player(squad: DataManager) -> None:
    """get_club_status reports status, scheduled end and departure date."""
    service = AppPlayerService(squad)
    squad.loan_out_player(_id(squad, OTHER), "01/09/24", 0.5, 30)

    assert service.get_club_status(_id(squad, LOANEE)) == {
        "status": "loaned_in",
        "loan_end_date": datetime(2025, 7, 2),
        "left_on": None,
    }
    other = service.get_club_status(_id(squad, OTHER))
    assert other is not None
    assert other["status"] == "loaned_out"
    assert other["loan_end_date"] == datetime(2025, 1, 1)

    squad.end_loan_in_player(_id(squad, LOANEE), "01/06/25")
    ended = service.get_club_status(_id(squad, LOANEE))
    assert ended is not None
    assert ended["status"] == "loan_in_ended"
    assert ended["left_on"] == datetime(2025, 6, 1)
    assert service.get_club_status(9999) is None


def test_owned_player_status(loaded_data_manager: DataManager) -> None:
    """A permanent player has no loan end date."""
    _add(loaded_data_manager, OTHER, "15/08/24")
    status = AppPlayerService(loaded_data_manager).get_club_status(
        _id(loaded_data_manager, OTHER)
    )
    assert status == {"status": "owned", "loan_end_date": None, "left_on": None}


def test_sold_player_status(loaded_data_manager: DataManager) -> None:
    """A sold player reports when they were sold."""
    _add(loaded_data_manager, OTHER, "15/08/24")
    loaded_data_manager.sell_player(_id(loaded_data_manager, OTHER), "01/09/24")
    status = AppPlayerService(loaded_data_manager).get_club_status(
        _id(loaded_data_manager, OTHER)
    )
    assert status == {
        "status": "sold",
        "loan_end_date": None,
        "left_on": datetime(2024, 9, 1),
    }


@pytest.mark.parametrize(
    ("date", "expected"),
    [
        ("01/01/25", datetime(2025, 7, 2)),
        ("30/06/25", datetime(2025, 7, 2)),
        ("01/07/25", datetime(2025, 7, 2)),
    ],
)
def test_early_loan_end_is_flagged(
    squad: DataManager, date: str, expected: datetime
) -> None:
    """Ending a loan before its scheduled end returns that end date."""
    assert (
        AppPlayerService(squad).check_early_loan_end(_id(squad, LOANEE), date)
        == expected
    )


@pytest.mark.parametrize("date", ["02/07/25", "15/07/25", "not a date"])
def test_on_time_or_unparseable_loan_end_is_not_flagged(
    squad: DataManager, date: str
) -> None:
    """On or after the end date (or an unreadable date) raises no warning."""
    assert (
        AppPlayerService(squad).check_early_loan_end(_id(squad, LOANEE), date) is None
    )


def test_early_loan_end_for_players_without_a_loan_is_none(
    squad: DataManager,
) -> None:
    """Owned and unknown players have no scheduled end to compare with."""
    service = AppPlayerService(squad)
    assert service.check_early_loan_end(_id(squad, OTHER), "01/01/25") is None
    assert service.check_early_loan_end(9999, "01/01/25") is None


# ---------------------------------------------------------------------------
# Player-already-exists prompt (view mixin, driven through a stand-in host)
# ---------------------------------------------------------------------------


class _Var:
    """Minimal stand-in for a Tk variable or entry exposing `get()`."""

    def __init__(self, value: bool | str) -> None:
        self._value = value

    def get(self) -> bool | str:
        """Return the stored value."""
        return self._value


def _match(
    player_id: int, label: str, status: str, left_on: datetime | None = None
) -> dict[str, Any]:
    return {"id": player_id, "label": label, "status": status, "left_on": left_on}


_SOLD = _match(5, "Some Player", "sold", datetime(2024, 8, 15))
_AT_CLUB = _match(6, "Some Player", "owned")


def _host(
    matches: list[dict[str, Any]],
    answer: str | None,
    *,
    loan: bool = False,
    wage: str = "40",
    twin: dict[str, Any] | None = None,
    similar: list[dict[str, Any]] | None = None,
) -> SimpleNamespace:
    """Build a stand-in view host and record what it was asked."""
    staged: list[Any] = []
    staged_ids: list[Any] = []
    prompts: list[dict[str, Any]] = []
    errors: list[tuple[Any, ...]] = []

    def show_warning(**kwargs: Any) -> str | None:
        prompts.append(kwargs)
        return answer

    controller = SimpleNamespace(
        find_players_named=lambda _name: matches,
        find_similar_players=lambda _name: similar or [],
        find_identical_player=lambda *_details: twin,
        buffer_player_signing=staged.append,
        buffer_player_id=staged_ids.append,
    )
    host = SimpleNamespace(
        controller=controller,
        staged=staged,
        staged_ids=staged_ids,
        prompts=prompts,
        errors=errors,
        loan_in_var=_Var(loan),
        loan_wage_entry=_Var(wage),
        loan_length_var=_Var("2 seasons"),
        show_warning=show_warning,
        show_error=lambda *args: errors.append(args),
    )
    host._refuse_duplicate = lambda *details: PlayerSigningMixin._refuse_duplicate(
        host, *details
    )
    host._read_loan_signing = lambda existing: PlayerSigningMixin._read_loan_signing(
        host, existing
    )
    host._find_name_candidates = lambda name: PlayerSigningMixin._find_name_candidates(
        host, name
    )
    return host


def _resolve(
    host: SimpleNamespace, selected: dict[str, Any] | None = None, **details: Any
) -> tuple[bool, int | None, Any]:
    return PlayerSigningMixin.resolve_signing(host, "Some Player", selected, **details)


def test_a_dropdown_selection_updates_that_player_without_a_prompt() -> None:
    """Picking from the dropdown names the player by id and asks nothing."""
    host = _host([_AT_CLUB], "Cancel")

    result = _resolve(host, {"id": 6, "label": "Some Player"})

    assert result == (True, 6, None)
    assert host.prompts == []


def test_a_new_name_continues_as_a_new_player_without_a_prompt() -> None:
    """A typed name nobody has needs no confirmation."""
    host = _host([], "Cancel")

    assert _resolve(host) == (True, None, None)
    assert host.prompts == []


def test_a_new_name_with_a_loan_ticked_signs_them_on_loan() -> None:
    """A brand-new player can join on loan."""
    host = _host([], None, loan=True)

    assert _resolve(host) == (
        True,
        None,
        {"kind": "loaned_in", "loan_length_seasons": 2.0, "loan_wage_percentage": 40},
    )


def test_cancelling_the_prompt_stops_and_clears_anything_staged() -> None:
    """Cancel stops the save and discards any signing and id staged earlier."""
    host = _host([_SOLD], "Cancel")

    assert _resolve(host) == (False, None, None)
    assert host.staged == [None]
    assert host.staged_ids == [None]


def test_closing_the_prompt_is_treated_as_cancel() -> None:
    """A dismissed dialog (no answer) cancels rather than guessing."""
    host = _host([_SOLD], None)

    assert _resolve(host) == (False, None, None)


def test_the_prompt_lists_each_existing_player_with_their_status() -> None:
    """The prompt offers cancel, add as new, and one option per existing player."""
    host = _host([_AT_CLUB, _SOLD], "Cancel")

    _resolve(host)

    prompt = host.prompts[0]
    assert prompt["options"] == [
        "Cancel",
        "Add as a different player",
        "Update Some Player",
        "Re-sign Some Player",
    ]
    assert "at the club" in prompt["message"]
    assert "sold on 15/08/24" in prompt["message"]
    assert "already exists" in prompt["message"]


def test_updating_an_existing_player_returns_their_id() -> None:
    """Choosing 'Update' for someone at the club updates that record."""
    host = _host([_AT_CLUB], "Update Some Player")

    assert _resolve(host) == (True, 6, None)


def test_re_signing_a_departed_player_signs_them_permanently() -> None:
    """Choosing 'Re-sign' re-signs under the same id when no loan is ticked."""
    host = _host([_SOLD], "Re-sign Some Player")

    assert _resolve(host) == (True, 5, {"kind": "signed"})


def test_re_signing_with_a_loan_ticked_loans_them_in() -> None:
    """Ticking 'joining on loan' re-signs the player on loan with the terms."""
    host = _host([_SOLD], "Re-sign Some Player", loan=True)

    assert _resolve(host) == (
        True,
        5,
        {"kind": "loaned_in", "loan_length_seasons": 2.0, "loan_wage_percentage": 40},
    )


def test_adding_as_a_new_player_creates_a_different_player() -> None:
    """'Add as a different player' leaves the id empty even though the name exists."""
    host = _host([_AT_CLUB], "Add as a different player")

    assert _resolve(host) == (True, None, None)


def test_a_different_player_identical_in_every_detail_is_refused() -> None:
    """'Add as a different player' is refused, with an error and nothing staged."""
    host = _host([_AT_CLUB], "Add as a different player", twin=_AT_CLUB)

    result = _resolve(host, position="CB", age=30, nationality="England")

    assert result == (False, None, None)
    assert len(host.errors) == 1
    title, message = host.errors[0]
    assert title == "Duplicate Player"
    assert "same name, position, age and nationality" in message
    assert "Change at least one of those details" in message
    assert host.staged == [None]
    assert host.staged_ids == [None]


def test_a_different_player_who_differs_in_a_detail_is_allowed() -> None:
    """With no identical player, 'Add as a different player' goes ahead."""
    host = _host([_AT_CLUB], "Add as a different player", twin=None)

    assert _resolve(host, position="ST", age=19, nationality="England") == (
        True,
        None,
        None,
    )
    assert host.errors == []


def test_updating_someone_at_the_club_with_a_loan_ticked_is_an_error() -> None:
    """Loan details only apply to a new or departed player."""
    host = _host([_AT_CLUB], "Update Some Player", loan=True)

    assert _resolve(host) == (False, None, None)
    assert len(host.errors) == 1


@pytest.mark.parametrize("wage", ["", "abc", "101", "-1"])
def test_an_invalid_loan_wage_is_rejected_before_anything_else(wage: str) -> None:
    """A bad wage share stops the save without prompting."""
    host = _host([_SOLD], "Re-sign Some Player", loan=True, wage=wage)

    assert _resolve(host) == (False, None, None)
    assert host.prompts == []
    assert len(host.errors) == 1


# ---------------------------------------------------------------------------
# A typed name that nearly matches an existing player
# ---------------------------------------------------------------------------

_NEAR = _match(8, "John Smith", "owned")
_NEAR_SOLD = _match(9, "John Smith", "sold", datetime(2025, 1, 5))


def test_a_near_match_asks_whether_it_is_a_typo_of_that_player() -> None:
    """Nobody has the exact name, but a similar one exists: the user is asked."""
    host = _host([], "Cancel", similar=[_NEAR])

    _resolve(host)

    (prompt,) = host.prompts
    assert prompt["title"] == "Similar Player Found"
    assert "Nobody is called Some Player" in prompt["message"]
    assert "John Smith: at the club" in prompt["message"]
    assert prompt["options"] == [
        "Cancel",
        "Add as a different player",
        "Update John Smith",
    ]


def test_choosing_the_near_match_updates_that_player() -> None:
    """Saying it was a typo uses the existing player's record, not a new one."""
    host = _host([], "Update John Smith", similar=[_NEAR])

    assert _resolve(host) == (True, 8, None)


def test_choosing_a_departed_near_match_re_signs_them() -> None:
    """A near match who has left is re-signed under the same record."""
    host = _host([], "Re-sign John Smith", similar=[_NEAR_SOLD])

    assert _resolve(host) == (True, 9, {"kind": "signed"})


def test_a_near_match_can_be_added_as_a_different_player() -> None:
    """The user can say the similar name is a different person."""
    host = _host([], "Add as a different player", similar=[_NEAR])

    assert _resolve(host) == (True, None, None)
    assert host.errors == []


def test_cancelling_the_near_match_prompt_stops_and_clears_staged_data() -> None:
    """Cancel returns to the form and drops anything staged earlier."""
    host = _host([], "Cancel", similar=[_NEAR])

    assert _resolve(host) == (False, None, None)
    assert host.staged == [None] and host.staged_ids == [None]


def test_an_exact_name_match_takes_priority_over_near_matches() -> None:
    """When someone has exactly this name only they are offered."""
    host = _host([_AT_CLUB], "Cancel", similar=[_NEAR])

    _resolve(host)

    (prompt,) = host.prompts
    assert prompt["title"] == "Player Already Exists"
    assert "John Smith" not in prompt["message"]


def test_a_dropdown_selection_never_looks_for_near_matches() -> None:
    """Picking a player from the dropdown asks nothing, even if names are similar."""
    host = _host([], "Cancel", similar=[_NEAR])

    assert _resolve(host, {"id": 6, "label": "Some Player"}) == (True, 6, None)
    assert host.prompts == []
