"""Tests for duplicate-match lookup, failed-save safety and the match findings UI."""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest

from src.data_manager import DataManager
from src.exceptions import DataDiscrepancyError
from src.services.app.buffer_service import BufferService
from src.services.app.match_service import MatchService
from src.views.base_view_frame import BaseViewFrame

_STATS = {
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


def _overview(
    date: str = "10/05/25",
    home: str = "Valencia CF",
    away: str = "Sevilla",
    home_score: int = 1,
    away_score: int = 0,
) -> dict[str, Any]:
    return {
        "in_game_date": date,
        "competition": "La Liga",
        "home_team_name": home,
        "away_team_name": away,
        "home_score": home_score,
        "away_score": away_score,
        "home_stats": dict(_STATS),
        "away_stats": dict(_STATS),
    }


def _keeper(dm: DataManager, name: str = "David Raya", date: str = "01/08/24") -> int:
    return dm.add_or_update_player(
        player_ui_data={
            "name": name,
            "age": 29,
            "height": "6'1\"",
            "weight": 183,
            "country": "Spain",
            "in_game_date": date,
            "diving": 84,
            "handling": 78,
            "kicking": 74,
            "reflexes": 86,
            "positioning": 81,
        },
        position="GK",
        in_game_date=date,
        is_gk=True,
    )


# ---------------------------------------------------------------------------
# find_matching_match
# ---------------------------------------------------------------------------


@pytest.fixture
def dm_with_match(loaded_data_manager: DataManager) -> DataManager:
    """Return a career holding one saved match: Valencia CF 1-0 Sevilla, 10/05/25."""
    MatchService(loaded_data_manager).save_match(_overview(), player_performances=[])
    return loaded_data_manager


def test_find_matching_match_finds_the_same_date_teams_and_score(
    dm_with_match: DataManager,
) -> None:
    """An identical match is found, however the date is written."""
    for date in ("10/05/25", "10/05/2025", "2025-05-10"):
        found = dm_with_match.find_matching_match(date, "Valencia CF", "Sevilla", 1, 0)
        assert found is not None
        assert found.data.home_team_name == "Valencia CF"


def test_find_matching_match_ignores_team_name_case(
    dm_with_match: DataManager,
) -> None:
    """Teams are matched after the same normalization the save uses."""
    assert (
        dm_with_match.find_matching_match("10/05/25", "valencia cf", "SEVILLA", 1, 0)
        is not None
    )


@pytest.mark.parametrize(
    ("date", "home", "away", "home_score", "away_score"),
    [
        ("11/05/25", "Valencia CF", "Sevilla", 1, 0),
        ("10/05/25", "Valencia CF", "Betis", 1, 0),
        ("10/05/25", "Sevilla", "Valencia CF", 1, 0),
        ("10/05/25", "Valencia CF", "Sevilla", 2, 0),
        ("10/05/25", "Valencia CF", "Sevilla", 1, 1),
    ],
)
def test_find_matching_match_needs_every_part_to_match(
    dm_with_match: DataManager,
    date: str,
    home: str,
    away: str,
    home_score: int,
    away_score: int,
) -> None:
    """A different date, team, side or score is a different match."""
    assert (
        dm_with_match.find_matching_match(date, home, away, home_score, away_score)
        is None
    )


@pytest.mark.parametrize("date", [None, "not a date"])
def test_find_matching_match_returns_none_for_a_missing_or_bad_date(
    dm_with_match: DataManager, date: str | None
) -> None:
    """Without a usable date there is nothing to match."""
    assert (
        dm_with_match.find_matching_match(date, "Valencia CF", "Sevilla", 1, 0) is None
    )


def test_saving_the_same_match_twice_warns_through_the_service(
    dm_with_match: DataManager,
) -> None:
    """The real DataManager feeds the duplicate warning end to end."""
    service = MatchService(dm_with_match)

    with pytest.raises(DataDiscrepancyError) as raised:
        service.save_match(_overview(), player_performances=[])

    assert "already saved" in raised.value.anomalies[0]
    assert len(dm_with_match.matches) == 1

    service.save_match(_overview(), player_performances=[], force_save=True)
    dm_with_match.refresh_matches()
    assert len(dm_with_match.matches) == 2


# ---------------------------------------------------------------------------
# A match that fails on an unknown player must not change players.json
# ---------------------------------------------------------------------------


def test_unknown_player_fails_before_loans_are_settled(
    loaded_data_manager: DataManager,
) -> None:
    """A rejected match leaves players.json byte-for-byte as it was."""
    dm = loaded_data_manager
    loanee = dm.add_or_update_player(
        player_ui_data={
            "name": "Loan Keeper",
            "age": 23,
            "height": "6'2\"",
            "weight": 190,
            "country": "Georgia",
            "in_game_date": "15/08/24",
            "diving": 80,
            "handling": 79,
            "kicking": 78,
            "reflexes": 82,
            "positioning": 77,
        },
        position="GK",
        in_game_date="15/08/24",
        is_gk=True,
        signing={
            "kind": "loaned_in",
            "loan_length_seasons": 1.0,
            "loan_wage_percentage": 50,
        },
    )
    assert dm.players_path is not None
    before = dm.players_path.read_bytes()

    # The loan ends 01/07/25, so a match on 10/05/26 would settle it; the unknown
    # player id must stop the save first.
    ghost = {
        "performance_type": "GK",
        "player_id": 999,
        "player_name": "Ghost",
        "shots_against": 1,
        "shots_on_target": 1,
        "saves": 1,
        "goals_conceded": 0,
        "save_success_rate": 100,
        "punch_saves": 0,
        "rush_saves": 0,
        "penalty_saves": 0,
        "penalty_goals_conceded": 0,
        "shoot_out_saves": 0,
        "shoot_out_goals_conceded": 0,
    }
    with pytest.raises(ValueError, match="not in the database"):
        dm.add_match(_overview(date="10/05/26"), [ghost])  # type: ignore[list-item]

    assert dm.players_path.read_bytes() == before
    assert json.loads(before)[0]["id"] == loanee


# ---------------------------------------------------------------------------
# The review screen cannot edit rates, so zeroing a count zeroes its rate
# ---------------------------------------------------------------------------


def test_correcting_a_count_to_zero_zeroes_its_rate() -> None:
    """update_player_performance keeps tackles and tackle success consistent."""
    buffer = BufferService()
    buffer.buffer_player_performance(
        {
            "player_id": 7,
            "player_name": "Saka",
            "tackles": 3,
            "tackle_success_rate": 66,
            "shots": 2,
            "shot_accuracy": 50,
        }
    )

    buffer.update_player_performance(7, {"tackles": 0})

    performance = buffer._player_performances_buffer[0]
    assert performance["tackles"] == 0
    assert performance["tackle_success_rate"] == 0
    assert performance["shot_accuracy"] == 50


# ---------------------------------------------------------------------------
# The findings dialog and its handler
# ---------------------------------------------------------------------------


def _host(
    answer: str | None = None, *, raises: list[Exception] | None = None
) -> SimpleNamespace:
    """Build a stand-in frame that records dialogs, saves and navigation."""
    warnings: list[dict[str, Any]] = []
    errors: list[tuple[Any, ...]] = []
    saves: list[bool] = []
    removed: list[int] = []
    frames: list[str] = []
    pending = list(raises or [])

    def save_buffered_match(force_save: bool = False) -> None:
        saves.append(force_save)
        if pending:
            raise pending.pop(0)

    host = SimpleNamespace(
        warnings=warnings,
        errors=errors,
        saves=saves,
        removed=removed,
        frames=frames,
        show_warning=lambda **kwargs: (warnings.append(kwargs), answer)[1],
        show_error=lambda *args: errors.append(args),
        controller=SimpleNamespace(
            save_buffered_match=save_buffered_match,
            remove_player_from_buffer=removed.append,
            show_frame=frames.append,
            get_frame_class=lambda name: name,
        ),
    )
    host.show_discrepancy_alert = lambda error: BaseViewFrame.show_discrepancy_alert(
        host, error
    )
    host.handle_match_discrepancy = lambda error: (
        BaseViewFrame.handle_match_discrepancy(host, error)
    )
    host._ask_about_impossible = lambda error, body: (
        BaseViewFrame._ask_about_impossible(host, error, body)
    )
    host._save_after_choice = lambda **kwargs: BaseViewFrame._save_after_choice(
        host, **kwargs
    )
    return host


def _error(**kwargs: Any) -> DataDiscrepancyError:
    return DataDiscrepancyError("x", kwargs.pop("discrepancies", {}), **kwargs)


def test_impossible_findings_only_offer_the_review_screen() -> None:
    """With an impossible fact there is no way to force-save."""
    host = _host(answer="Review Match Data")

    choice, _ = BaseViewFrame.show_discrepancy_alert(
        host,
        _error(impossible=["Players' goals (3) are more than the club scored (1)."]),
    )

    assert choice == "review"
    assert host.warnings[0]["options"] == ["Review Match Data"]
    assert "must be corrected" in host.warnings[0]["message"]


def test_total_mismatches_offer_force_save_or_review() -> None:
    """Team-total mismatches keep the two original choices."""
    discrepancies = {"shots": {"expected": 10, "actual": 7, "strict": True}}
    force = _host(answer="Force Save Match")
    review = _host(answer="Review Match Data")

    assert BaseViewFrame.show_discrepancy_alert(
        force, _error(discrepancies=discrepancies)
    ) == ("force", None)
    assert BaseViewFrame.show_discrepancy_alert(
        review, _error(discrepancies=discrepancies)
    ) == ("review", None)
    assert force.warnings[0]["options"] == ["Force Save Match", "Review Match Data"]
    assert "team total = 10, player sum = 7 (strict)" in force.warnings[0]["message"]


@pytest.mark.parametrize(
    ("answer", "expected"),
    [("Save Anyway", "force"), ("Go Back", "back"), (None, "back")],
)
def test_anomalies_alone_offer_save_anyway_or_go_back(
    answer: str | None, expected: str
) -> None:
    """Unusual facts with no total mismatch do not send the user to a blank grid."""
    host = _host(answer=answer)

    choice, _ = BaseViewFrame.show_discrepancy_alert(
        host, _error(anomalies=["A match on 10/05/25 is already saved."])
    )

    assert choice == expected
    assert host.warnings[0]["options"] == ["Save Anyway", "Go Back"]


def test_the_handler_force_saves_when_the_user_chooses_to() -> None:
    """Save Anyway force-saves and shows the match-added screen."""
    host = _host(answer="Save Anyway")

    BaseViewFrame.handle_match_discrepancy(host, _error(anomalies=["check"]))

    assert host.saves == [True]
    assert host.frames == ["MatchAddedFrame"]


def test_the_handler_opens_the_review_screen_without_saving() -> None:
    """Choosing review never saves; a back choice does nothing at all."""
    review = _host(answer="Review Match Data")
    back = _host(answer="Go Back")
    discrepancies = {"shots": {"expected": 10, "actual": 7, "strict": True}}

    BaseViewFrame.handle_match_discrepancy(review, _error(discrepancies=discrepancies))
    BaseViewFrame.handle_match_discrepancy(back, _error(anomalies=["check"]))

    assert review.saves == [] and review.frames == ["MatchReviewFrame"]
    assert back.saves == [] and back.frames == []


def test_a_refused_force_save_is_explained_instead_of_failing() -> None:
    """An impossible fact found at the final check sends the user to review."""
    host = _host(
        answer="Save Anyway",
        raises=[_error(impossible=["Players' goals (3) are more than the club (1)."])],
    )

    BaseViewFrame.handle_match_discrepancy(host, _error(anomalies=["check"]))

    assert host.saves == [True]
    assert host.frames == ["MatchReviewFrame"]
    assert host.errors == []


def test_an_unexpected_save_error_is_shown() -> None:
    """Any other failure while force-saving is reported, not raised."""
    host = _host(answer="Save Anyway", raises=[RuntimeError("disk full")])

    BaseViewFrame.handle_match_discrepancy(host, _error(anomalies=["check"]))

    assert host.frames == []
    assert "disk full" in host.errors[0][1]


def test_show_rule_violations_warns_only_when_there_are_violations() -> None:
    """No violations pass silently; violations are listed and block."""
    quiet = _host()
    loud = _host()

    assert BaseViewFrame.show_rule_violations(quiet, []) is True
    assert quiet.warnings == []
    assert (
        BaseViewFrame.show_rule_violations(loud, ["Goals (8) should not be greater"])
        is False
    )
    assert "- Goals (8) should not be greater" in loud.warnings[0]["message"]


# ---------------------------------------------------------------------------
# A player who was not at the club cannot be force-saved, only removed
# ---------------------------------------------------------------------------

_NOT_AT_CLUB = [
    "Vitor Reis wasn't at the club on 16/08/26 (first at the club on 31/08/26)."
]


def _unavailable_error() -> DataDiscrepancyError:
    return _error(impossible=_NOT_AT_CLUB, unavailable={33: "Vitor Reis"})


def test_an_unavailable_player_offers_removal_or_going_back() -> None:
    """The user can remove the player from the match or go back, never force-save."""
    host = _host(answer="Remove Vitor Reis from this match")

    action = BaseViewFrame.show_discrepancy_alert(host, _unavailable_error())

    assert action == ("remove", 33)
    assert host.warnings[0]["options"] == [
        "Remove Vitor Reis from this match",
        "Go Back",
    ]
    assert "correct the player's club history" in host.warnings[0]["message"]


def test_going_back_from_an_unavailable_player_changes_nothing() -> None:
    """Go Back stays put without saving or removing anyone."""
    host = _host(answer="Go Back")

    BaseViewFrame.handle_match_discrepancy(host, _unavailable_error())

    assert host.removed == [] and host.saves == [] and host.frames == []


def test_removing_an_unavailable_player_drops_them_and_saves_without_force() -> None:
    """Removal drops the player's stats and saves normally (not forced)."""
    host = _host(answer="Remove Vitor Reis from this match")

    BaseViewFrame.handle_match_discrepancy(host, _unavailable_error())

    assert host.removed == [33]
    assert host.saves == [False]
    assert host.frames == ["MatchAddedFrame"]


def test_other_impossible_facts_alongside_an_unavailable_player_add_review() -> None:
    """If stats are also impossible, the review screen is offered too."""
    host = _host(answer="Review Match Data")
    error = _error(
        impossible=[
            *_NOT_AT_CLUB,
            "The players' goals (3) are more than the club scored (1).",
        ],
        unavailable={33: "Vitor Reis"},
    )

    action = BaseViewFrame.show_discrepancy_alert(host, error)

    assert action == ("review", None)
    assert host.warnings[0]["options"] == [
        "Remove Vitor Reis from this match",
        "Review Match Data",
        "Go Back",
    ]


# ---------------------------------------------------------------------------
# DataManager.get_player_appearance_dates
# ---------------------------------------------------------------------------


def test_appearance_dates_list_each_match_the_player_played_in(
    loaded_data_manager: DataManager,
) -> None:
    """Only matches with a performance by the player count, oldest first."""
    dm = loaded_data_manager
    keeper = _keeper(dm, date="01/08/24")
    other = _keeper(dm, name="Second Keeper", date="01/08/24")
    performance = {
        "performance_type": "GK",
        "player_id": keeper,
        "player_name": "David Raya",
        "shots_against": 1,
        "shots_on_target": 1,
        "saves": 1,
        "goals_conceded": 0,
        "save_success_rate": 100,
        "punch_saves": 0,
        "rush_saves": 0,
        "penalty_saves": 0,
        "penalty_goals_conceded": 0,
        "shoot_out_saves": 0,
        "shoot_out_goals_conceded": 0,
    }
    dm.add_match(_overview(date="20/09/24"), [performance])  # type: ignore[list-item]
    dm.add_match(_overview(date="10/09/24", away="Betis"), [performance])  # type: ignore[list-item]
    dm.add_match(_overview(date="30/09/24", away="Girona"), [])

    assert dm.get_player_appearance_dates(keeper) == [
        datetime(2024, 9, 10),
        datetime(2024, 9, 20),
    ]
    assert dm.get_player_appearance_dates(other) == []
