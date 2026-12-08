"""Tests for club availability, injury timing and the checks built on them."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.exceptions import DataDiscrepancyError
from src.schemas import InjuryRecord, Player, PlayerMovement
from src.services.app.match_service import MatchService
from src.services.app.player_service import PlayerService
from src.utils import (
    injury_length_days,
    injury_return_date,
    played_during_injury,
)
from src.views.add_injury_frame import AddInjuryFrame
from src.views.base_view_frame import BaseViewFrame


def _move(kind: str, when: str | None, **extra: Any) -> PlayerMovement:
    return PlayerMovement.model_validate({"kind": kind, "in_game_date": when, **extra})


_LOAN = {"loan_terms": {"length_seasons": 1.0, "wage_percentage": 50}}


def _player(
    movements: list[PlayerMovement], injuries: list[InjuryRecord] | None = None
) -> Player:
    return Player(
        id=33,
        name="vitor reis",
        nationality="Portugal",
        age=21,
        height="6'1\"",
        weight=170,
        positions=["CB"],
        attribute_history=[],
        movement_history=movements,
        injury_history=injuries or [],
    )


def _injury(
    when: str, time_out: int, unit: str, detail: str = "Broken Elbow"
) -> InjuryRecord:
    return InjuryRecord.model_validate(
        {
            "datetime": "2026-12-02T12:00:00",
            "in_game_date": when,
            "injury_detail": detail,
            "time_out": time_out,
            "time_out_unit": unit,
        }
    )


# ---------------------------------------------------------------------------
# Injury timing helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("amount", "unit", "days"),
    [(5, "Days", 5), (4, "Weeks", 28), (3, "Months", 90), (2, "Fortnights", None)],
)
def test_injury_length_in_days(amount: int, unit: str, days: int | None) -> None:
    """A week is 7 days, a month 30, and an unknown unit has no length."""
    assert injury_length_days(amount, unit) == days


def test_injury_return_date_adds_the_stated_length() -> None:
    """The return date is the start plus the stated time out."""
    start = datetime(2027, 8, 14)
    assert injury_return_date(start, 2, "Months") == datetime(2027, 10, 13)
    assert injury_return_date(start, 2, "Eras") is None


@pytest.mark.parametrize(
    ("match_day", "expected"),
    [
        (datetime(2026, 8, 14), False),  # the day it happened: played in that match
        (datetime(2026, 8, 16), True),  # two days into a two-month injury
        (datetime(2026, 9, 18), True),  # day 35 of 60, under 60%
        (datetime(2026, 9, 19), False),  # day 36 is exactly 60%: allowed
        (datetime(2026, 10, 20), False),  # after it has ended
        (datetime(2026, 8, 10), False),  # before it began
    ],
)
def test_played_during_injury_flags_only_a_match_before_sixty_percent(
    match_day: datetime, expected: bool
) -> None:
    """Early recoveries (75%+) pass; days into a two-month injury do not."""
    assert (
        played_during_injury(datetime(2026, 8, 14), 2, "Months", match_day) is expected
    )


def test_played_during_injury_ignores_unknown_units_and_empty_lengths() -> None:
    """With no usable length there is nothing to contradict."""
    start = datetime(2026, 8, 14)
    assert played_during_injury(start, 2, "Eras", datetime(2026, 8, 16)) is False
    assert played_during_injury(start, 0, "Days", datetime(2026, 8, 16)) is False


# ---------------------------------------------------------------------------
# Player.was_at_club_on
# ---------------------------------------------------------------------------


def test_a_player_is_not_at_the_club_before_they_joined() -> None:
    """Before the first signing or loan-in, the player was not at the club."""
    player = _player([_move("loaned_in", "2026-08-31", **_LOAN)])

    assert player.was_at_club_on(datetime(2026, 8, 16)) is False
    assert player.club_status_note_on(datetime(2026, 8, 16)) == (
        "first at the club on 31/08/26"
    )


def test_a_player_can_play_on_the_day_they_arrive() -> None:
    """A signing counts from its own day."""
    player = _player([_move("signed", "2026-08-31")])

    assert player.was_at_club_on(datetime(2026, 8, 31)) is True
    assert player.was_at_club_on(datetime(2026, 8, 30)) is False


def test_a_player_can_play_on_the_day_they_are_sold() -> None:
    """A sale counts from the next day (it is usually recorded after the match)."""
    player = _player([_move("signed", "2026-07-01"), _move("sold", "2027-01-05")])

    assert player.was_at_club_on(datetime(2027, 1, 5)) is True
    assert player.was_at_club_on(datetime(2027, 1, 6)) is False
    assert player.club_status_note_on(datetime(2027, 1, 6)) == "sold on 05/01/27"


@pytest.mark.parametrize(
    ("movements", "on_date", "available", "note"),
    [
        (
            [_move("signed", "2026-07-01"), _move("retired", "2027-05-01")],
            datetime(2027, 6, 1),
            False,
            "retired on 01/05/27",
        ),
        (
            [
                _move("loaned_in", "2026-07-01", **_LOAN),
                _move("loan_in_ended", "2027-07-01"),
            ],
            datetime(2027, 8, 1),
            False,
            "loan ended on 01/07/27",
        ),
        (
            [_move("signed", "2026-07-01"), _move("loaned_out", "2026-08-01", **_LOAN)],
            datetime(2026, 9, 1),
            False,
            "out on loan since 01/08/26",
        ),
        (
            [
                _move("signed", "2026-07-01"),
                _move("loaned_out", "2026-08-01", **_LOAN),
                _move("loan_return", "2027-01-01"),
            ],
            datetime(2027, 2, 1),
            True,
            "",
        ),
    ],
)
def test_was_at_club_on_follows_the_whole_history(
    movements: list[PlayerMovement],
    on_date: datetime,
    available: bool,
    note: str,
) -> None:
    """Retired, loan ended and loaned out are unavailable; a loan return is back."""
    player = _player(movements)

    assert player.was_at_club_on(on_date) is available
    if note:
        assert player.club_status_note_on(on_date) == note


def test_an_undated_movement_makes_availability_unknown() -> None:
    """Loan-outs from before dates were recorded cannot be placed: no claim is made."""
    player = _player([_move("signed", "2026-07-01"), _move("loaned_out", None)])

    assert player.was_at_club_on(datetime(2026, 9, 1)) is None
    assert _player([]).was_at_club_on(datetime(2026, 9, 1)) is None


# ---------------------------------------------------------------------------
# MatchService: availability (impossible) and injuries (once per injury)
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_dm() -> MagicMock:
    """Return a DataManager stand-in with a Valencia CF career and no saved matches."""
    dm = MagicMock()
    dm.find_matching_match.return_value = None
    meta = MagicMock()
    meta.club_name = "Valencia CF"
    dm.get_current_career_metadata.return_value = meta
    return dm


def _overview(date: str = "16/08/26") -> dict[str, Any]:
    stats = {
        "shots": 0,
        "fouls_committed": 0,
        "offsides": 0,
        "tackles": 0,
        "passes": 0,
        "xg": 0.0,
    }
    return {
        "in_game_date": date,
        "home_team_name": "Valencia CF",
        "away_team_name": "Sevilla",
        "home_score": 0,
        "away_score": 0,
        "home_stats": dict(stats),
        "away_stats": dict(stats),
    }


def _performance() -> dict[str, Any]:
    return {
        "performance_type": "Outfield",
        "player_id": 33,
        "player_name": "Vitor Reis",
        "goals": 0,
        "shots": 0,
        "fouls_committed": 0,
        "offsides": 0,
        "tackles": 0,
        "passes": 0,
    }


def test_a_player_who_was_not_at_the_club_can_never_be_saved(
    mock_dm: MagicMock,
) -> None:
    """Availability is impossible: even force_save refuses it and names the player."""
    mock_dm.find_player_by_id.return_value = _player(
        [_move("loaned_in", "2026-08-31", **_LOAN)]
    )
    service = MatchService(mock_dm)

    for force in (False, True):
        with pytest.raises(DataDiscrepancyError) as raised:
            service.save_match(  # type: ignore[arg-type]
                _overview(), [_performance()], force_save=force
            )
        error = raised.value
        assert error.unavailable == {33: "Vitor Reis"}
        assert error.impossible == [
            "Vitor Reis wasn't at the club on 16/08/26 (first at the club on 31/08/26)."
        ]
    mock_dm.add_match.assert_not_called()


def test_a_player_at_the_club_is_not_flagged(mock_dm: MagicMock) -> None:
    """Someone signed before the match raises nothing."""
    mock_dm.find_player_by_id.return_value = _player([_move("signed", "2026-07-18")])

    MatchService(mock_dm).save_match(_overview(), [_performance()])  # type: ignore[arg-type]

    mock_dm.add_match.assert_called_once()


def test_an_injured_player_who_plays_early_is_an_overridable_one_time_warning(
    mock_dm: MagicMock,
) -> None:
    """Playing two days into a two-month injury warns once, then not again."""
    mock_dm.find_player_by_id.return_value = _player(
        [_move("signed", "2026-07-18")], [_injury("2026-08-14", 2, "Months")]
    )
    service = MatchService(mock_dm)

    with pytest.raises(DataDiscrepancyError) as raised:
        service.save_match(_overview(), [_performance()])  # type: ignore[arg-type]
    error = raised.value
    assert error.impossible == []
    assert "recorded injured since 14/08/26" in error.anomalies[0]
    assert "back around 13/10/26" in error.anomalies[0]
    assert error.one_time_keys == ["injury:33:2026-12-02T12:00:00"]

    # Saving anyway is allowed, and once acknowledged it is not raised again.
    service.save_match(_overview(), [_performance()], force_save=True)  # type: ignore[arg-type]
    service.save_match(  # type: ignore[arg-type]
        _overview(), [_performance()], acknowledged=error.one_time_keys
    )
    assert mock_dm.add_match.call_count == 2


def test_an_acknowledged_injury_does_not_hide_a_different_one(
    mock_dm: MagicMock,
) -> None:
    """Acknowledging one injury leaves a second, different injury still warned."""
    second = _injury("2026-08-15", 3, "Months", "Broken Toe")
    second = second.model_copy(update={"datetime": datetime(2026, 12, 5)})
    mock_dm.find_player_by_id.return_value = _player(
        [_move("signed", "2026-07-18")],
        [_injury("2026-08-14", 2, "Months"), second],
    )

    with pytest.raises(DataDiscrepancyError) as raised:
        MatchService(mock_dm).save_match(  # type: ignore[arg-type]
            _overview(),
            [_performance()],
            acknowledged=["injury:33:2026-12-02T12:00:00"],
        )

    assert raised.value.one_time_keys == ["injury:33:2026-12-05T00:00:00"]


def test_playing_the_day_an_injury_happened_is_never_flagged(
    mock_dm: MagicMock,
) -> None:
    """Injuries are entered on the day of the match they happened in."""
    mock_dm.find_player_by_id.return_value = _player(
        [_move("signed", "2026-07-18")], [_injury("2026-08-16", 3, "Months")]
    )

    MatchService(mock_dm).save_match(_overview("16/08/26"), [_performance()])  # type: ignore[arg-type]

    mock_dm.add_match.assert_called_once()


# ---------------------------------------------------------------------------
# App PlayerService: injury form helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def player_service() -> tuple[PlayerService, MagicMock]:
    """Return an app PlayerService with a mock DataManager."""
    dm = MagicMock()
    return PlayerService(dm), dm


@pytest.mark.parametrize(
    ("date", "amount", "unit", "expected"),
    [
        ("14/08/27", "2", "Months", "Back around 13/10/27"),
        ("14/08/27", "3", "Weeks", "Back around 04/09/27"),
        ("", "2", "Months", ""),
        ("14/08/27", "", "Months", ""),
        ("14/08/27", "0", "Months", ""),
        ("14/08/27", "abc", "Months", ""),
        ("14/08/27", "2", "Select unit", ""),
        ("not a date", "2", "Months", ""),
    ],
)
def test_injury_return_preview_waits_for_a_complete_entry(
    player_service: tuple[PlayerService, MagicMock],
    date: str,
    amount: str,
    unit: str,
    expected: str,
) -> None:
    """The preview shows once the date, number and unit are all usable."""
    service, _ = player_service
    assert service.injury_return_preview(date, amount, unit) == expected


def test_the_injury_entry_check_catches_the_wrong_year(
    player_service: tuple[PlayerService, MagicMock],
) -> None:
    """The Reis case: a 2026 date for an injury he played straight through."""
    service, dm = player_service
    dm.get_player_appearance_dates.return_value = [
        datetime(2026, 8, 16),
        datetime(2026, 8, 22),
        datetime(2027, 8, 14),
    ]

    wrong = service.injury_played_through_warning(33, "14/08/26", "2", "Months")
    right = service.injury_played_through_warning(33, "14/08/27", "2", "Months")

    assert wrong is not None
    assert "played a match on 16/08/26, only 2 days after" in wrong
    assert right is None


def test_the_injury_entry_check_stays_quiet_on_unusable_input(
    player_service: tuple[PlayerService, MagicMock],
) -> None:
    """A blank number or a bad date never raises."""
    service, dm = player_service
    dm.get_player_appearance_dates.return_value = [datetime(2026, 8, 16)]

    assert service.injury_played_through_warning(33, "14/08/26", "", "Months") is None
    assert service.injury_played_through_warning(33, "nope", "2", "Months") is None


def test_last_appearance_date_is_the_latest_match(
    player_service: tuple[PlayerService, MagicMock],
) -> None:
    """The last appearance is the latest date, or None for a player who never played."""
    service, dm = player_service
    dm.get_player_appearance_dates.return_value = [
        datetime(2026, 8, 16),
        datetime(2026, 9, 1),
    ]
    assert service.get_last_appearance_date(33) == datetime(2026, 9, 1)

    dm.get_player_appearance_dates.return_value = []
    assert service.get_last_appearance_date(33) is None


# ---------------------------------------------------------------------------
# Views: the transfer-date floor and the injury entry confirmation
# ---------------------------------------------------------------------------


def _frame_host(
    last_match: datetime | None, answer: str = "Yes, it's correct"
) -> SimpleNamespace:
    prompts: list[dict[str, Any]] = []
    host = SimpleNamespace(
        prompts=prompts,
        _dismissed_warnings=[],
        controller=SimpleNamespace(get_last_appearance_date=lambda _id: last_match),
        show_warning=lambda **kwargs: (prompts.append(kwargs), answer)[1],
    )
    host.soft_validate = lambda **kw: BaseViewFrame.soft_validate(
        host,
        kw["warning_key"],
        kw["value"],
        kw["title"],
        kw["message"],
    )
    host._check_history_date_floor = lambda **kw: (
        BaseViewFrame._check_history_date_floor(host, **kw)
    )
    return host


def test_a_transfer_before_the_last_match_asks_for_confirmation() -> None:
    """Selling a player before a match he then played in is questioned."""
    host = _frame_host(datetime(2027, 1, 9))

    ok = BaseViewFrame._check_appearance_floor(
        host, "05/01/27", datetime(2027, 1, 5), "Jon Smith", 7
    )

    assert ok is True  # confirmed
    assert host.prompts[0]["title"] == "Date Before Last Match"
    assert "Jon Smith's last match appearance (09/01/27)" in host.prompts[0]["message"]


@pytest.mark.parametrize(
    ("last_match", "player_id"),
    [
        (datetime(2027, 1, 5), 7),  # on the day of the last match
        (datetime(2027, 1, 1), 7),  # after it
        (None, 7),  # never played
        (datetime(2027, 1, 9), None),  # no player given
    ],
)
def test_a_transfer_on_or_after_the_last_match_is_not_questioned(
    last_match: datetime | None, player_id: int | None
) -> None:
    """Nothing is asked when the date is not before the last appearance."""
    host = _frame_host(last_match)

    assert BaseViewFrame._check_appearance_floor(
        host, "05/01/27", datetime(2027, 1, 5), "Jon Smith", player_id
    )
    assert host.prompts == []


def test_declining_the_transfer_date_warning_blocks_the_transfer() -> None:
    """Choosing to fix the date returns False."""
    host = _frame_host(datetime(2027, 1, 9), answer="No, I'll fix it")

    assert not BaseViewFrame._check_appearance_floor(
        host, "05/01/27", datetime(2027, 1, 5), "Jon Smith", 7
    )


def test_the_injury_form_asks_before_saving_an_injury_the_player_played_through() -> (
    None
):
    """The entry-time check shows the message and honours the answer."""
    prompts: list[dict[str, Any]] = []
    host = SimpleNamespace(
        _dismissed_warnings=[],
        controller=SimpleNamespace(
            get_injury_played_through_warning=lambda *_args: "He played on 16/08/26."
        ),
        show_warning=lambda **kwargs: (prompts.append(kwargs), "No, I'll fix it")[1],
    )
    host.soft_validate = lambda **kw: BaseViewFrame.soft_validate(
        host, kw["warning_key"], kw["value"], kw["title"], kw["message"]
    )

    ok = AddInjuryFrame._confirm_not_played_through(host, 33, "14/08/26", 2, "Months")

    assert ok is False
    assert prompts[0]["message"] == (
        "He played on 16/08/26.\n\nIs the injury recorded correctly?"
    )


def test_the_injury_form_saves_without_asking_when_nothing_contradicts_it() -> None:
    """No warning means no prompt."""
    host = SimpleNamespace(
        controller=SimpleNamespace(get_injury_played_through_warning=lambda *_a: None),
    )

    assert AddInjuryFrame._confirm_not_played_through(host, 33, "14/08/27", 2, "Months")
