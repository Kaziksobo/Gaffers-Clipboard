"""Tests for the season, duplicate-career, minutes-cap and club-name checks."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from src.data_manager import DataManager
from src.exceptions import DataDiscrepancyError
from src.services.app.career_service import CareerService
from src.services.app.match_service import MatchService
from src.views.base_view_frame import BaseViewFrame
from src.views.create_career_frame import CreateCareerFrame
from src.views.match_stats_frame import MatchStatsFrame

# ---------------------------------------------------------------------------
# validate_season
# ---------------------------------------------------------------------------


def _frame() -> SimpleNamespace:
    """Return a stand-in frame that records dialogs, answering 'confirm' to prompts."""
    warnings: list[dict[str, Any]] = []
    host = SimpleNamespace(
        warnings=warnings,
        _dismissed_warnings=[],
        show_warning=lambda **kwargs: (warnings.append(kwargs), "Yes, it's correct")[1],
    )
    host.soft_validate = lambda **kw: BaseViewFrame.soft_validate(
        host, kw["warning_key"], kw["value"], kw["title"], kw["message"]
    )
    return host


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("24/25", "24/25"),
        ("2024/2025", "24/25"),  # used to come out as "20/20"
        (" 99/00 ", "99/00"),
    ],
)
def test_a_valid_season_is_normalised(typed: str, expected: str) -> None:
    """Short and long forms of a real season return YY/YY and show nothing."""
    host = _frame()

    assert BaseViewFrame.validate_season(host, typed) == expected
    assert host.warnings == []


@pytest.mark.parametrize("typed", ["24/30", "2024/2026", "24/24", "25/24"])
def test_years_that_do_not_follow_each_other_are_refused(typed: str) -> None:
    """The second year must be the year after the first."""
    host = _frame()

    assert BaseViewFrame.validate_season(host, typed) is None
    assert host.warnings[0]["title"] == "Invalid Season"


@pytest.mark.parametrize("typed", ["", "abcd", "24-25", "2024/25"])
def test_text_that_is_not_a_season_is_refused_as_a_format_error(typed: str) -> None:
    """Anything not shaped like a season gets the format message."""
    host = _frame()

    assert BaseViewFrame.validate_season(host, typed) is None
    assert host.warnings[0]["title"] == "Invalid Season Format"


# ---------------------------------------------------------------------------
# Duplicate careers
# ---------------------------------------------------------------------------


def _create(dm: DataManager, club: str, season: str = "24/25") -> None:
    dm.create_new_career(club, "Ruben Baraja", season, 6, "Professional", "La Liga")


def test_a_career_with_the_same_club_and_season_is_found(tmp_path: Path) -> None:
    """The match is on club (ignoring case and FC/CF) and starting season."""
    dm = DataManager(project_root=tmp_path)
    _create(dm, "Valencia CF")

    found = dm.find_matching_career("valencia", "24/25")

    assert found is not None
    assert found.club_name == "Valencia CF"


@pytest.mark.parametrize(
    ("club", "season"),
    [("Valencia CF", "25/26"), ("Arsenal", "24/25")],
)
def test_a_different_season_or_club_is_not_a_duplicate(
    tmp_path: Path, club: str, season: str
) -> None:
    """Both the club and the season have to match."""
    dm = DataManager(project_root=tmp_path)
    _create(dm, "Valencia CF")

    assert dm.find_matching_career(club, season) is None


def test_no_careers_means_no_duplicate(tmp_path: Path) -> None:
    """With nothing created yet there is nothing to match."""
    assert DataManager(project_root=tmp_path).find_matching_career("X", "24/25") is None


def test_a_career_whose_metadata_is_unreadable_is_skipped(tmp_path: Path) -> None:
    """A damaged metadata file does not stop the check."""
    dm = DataManager(project_root=tmp_path)
    _create(dm, "Valencia CF")
    (tmp_path / "data" / "valencia_cf_1" / "metadata.json").write_text("{bad")

    assert dm.find_matching_career("Valencia CF", "24/25") is None


def test_the_matching_career_is_described_for_the_warning(tmp_path: Path) -> None:
    """The app service words the existing career for the prompt."""
    dm = DataManager(project_root=tmp_path)
    _create(dm, "Valencia CF")

    service = CareerService(dm)

    assert service.describe_matching_career("Valencia CF", "24/25") == (
        "Valencia CF, managed by Ruben Baraja (started 24/25)"
    )
    assert service.describe_matching_career("Arsenal", "24/25") is None


def _create_host(existing: str | None, answer: str) -> SimpleNamespace:
    prompts: list[dict[str, Any]] = []
    host = SimpleNamespace(
        prompts=prompts,
        _dismissed_warnings=[],
        controller=SimpleNamespace(describe_matching_career=lambda *_a: existing),
        show_warning=lambda **kwargs: (prompts.append(kwargs), answer)[1],
    )
    host.soft_validate = lambda **kw: BaseViewFrame.soft_validate(
        host, kw["warning_key"], kw["value"], kw["title"], kw["message"]
    )
    return host


def test_creating_a_duplicate_career_asks_first() -> None:
    """An existing career with the club and season triggers a confirmation."""
    host = _create_host(
        "Valencia CF, managed by Ruben (started 24/25)", "No, I'll fix it"
    )

    assert CreateCareerFrame._confirm_new_career(host, "Valencia CF", "24/25") is False
    assert "You already have a career with Valencia CF" in host.prompts[0]["message"]


def test_a_duplicate_career_can_be_confirmed() -> None:
    """Confirming goes ahead."""
    host = _create_host(
        "Valencia CF, managed by Ruben (started 24/25)", "Yes, it's correct"
    )

    assert CreateCareerFrame._confirm_new_career(host, "Valencia CF", "24/25") is True


def test_a_new_club_and_season_is_not_questioned() -> None:
    """With no matching career there is no prompt."""
    host = _create_host(None, "No, I'll fix it")

    assert CreateCareerFrame._confirm_new_career(host, "Arsenal", "24/25") is True
    assert host.prompts == []


# ---------------------------------------------------------------------------
# Minutes cap
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("minutes", "prompts"),
    [(90, False), (122, False), (130, False), (131, True), (150, True), (0, True)],
)
def test_minutes_over_130_are_questioned(minutes: int, prompts: bool) -> None:
    """Extra-time minutes (about 122) pass; far beyond that asks."""
    host = _frame()

    assert BaseViewFrame.validate_minutes_played(host, minutes) is True
    assert bool(host.warnings) is prompts


# ---------------------------------------------------------------------------
# Neither team is the club
# ---------------------------------------------------------------------------


def _club_host(club: str | None, home: str, away: str, answer: str) -> SimpleNamespace:
    prompts: list[dict[str, Any]] = []
    host = SimpleNamespace(
        prompts=prompts,
        _dismissed_warnings=[],
        home_team_name_var=SimpleNamespace(get=lambda: home),
        away_team_name_var=SimpleNamespace(get=lambda: away),
        current_club_name=lambda: club,
        show_warning=lambda **kwargs: (prompts.append(kwargs), answer)[1],
    )
    host.soft_validate = lambda **kw: BaseViewFrame.soft_validate(
        host, kw["warning_key"], kw["value"], kw["title"], kw["message"]
    )
    return host


@pytest.mark.parametrize(
    ("home", "away"),
    [("Valencia CF", "Sevilla"), ("Sevilla", "valencia cf"), ("Atlético", "Valencia")],
)
def test_the_form_accepts_the_club_on_either_side(home: str, away: str) -> None:
    """Case and FC/CF differences do not matter."""
    host = _club_host("Valencia CF", home, away, "No, I'll fix it")

    assert MatchStatsFrame._confirm_club_is_playing(host) is True
    assert host.prompts == []


def test_the_form_asks_when_neither_team_is_the_club() -> None:
    """A mistyped club name is questioned at once."""
    host = _club_host("Valencia CF", "Valenci", "Sevilla", "No, I'll fix it")

    assert MatchStatsFrame._confirm_club_is_playing(host) is False
    assert host.prompts[0]["title"] == "Your Club Isn't In This Match"
    assert "Neither Valenci nor Sevilla is Valencia CF" in host.prompts[0]["message"]


def test_the_form_asks_nothing_without_a_known_club() -> None:
    """With no career loaded the check cannot apply."""
    host = _club_host(None, "A", "B", "No, I'll fix it")

    assert MatchStatsFrame._confirm_club_is_playing(host) is True


# ---------------------------------------------------------------------------
# The save: club side found loosely, and the missing-club warning
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_dm() -> MagicMock:
    """Return a DataManager stand-in for a Valencia CF career with no saved matches."""
    dm = MagicMock()
    dm.find_matching_match.return_value = None
    dm.find_player_by_id.return_value = None
    dm.get_current_career_metadata.return_value = SimpleNamespace(
        club_name="Valencia CF"
    )
    return dm


def _overview(home: str, away: str, home_score: int = 0) -> dict[str, Any]:
    stats = {
        "shots": 5,
        "fouls_committed": 0,
        "offsides": 0,
        "tackles": 0,
        "passes": 50,
        "xg": 0.0,
    }
    return {
        "in_game_date": "16/08/26",
        "home_team_name": home,
        "away_team_name": away,
        "home_score": home_score,
        "away_score": 0,
        "home_stats": dict(stats),
        "away_stats": dict(stats),
    }


def _outfield(goals: int = 0, shots: int = 5) -> dict[str, Any]:
    return {
        "performance_type": "Outfield",
        "player_id": 1,
        "player_name": "Saka",
        "goals": goals,
        "shots": shots,
        "fouls_committed": 0,
        "offsides": 0,
        "tackles": 0,
        "passes": 50,
    }


def test_the_club_is_found_whatever_its_capitalisation(mock_dm: MagicMock) -> None:
    """Valencia cf as the away side is still the club, so its checks run on it."""
    service = MatchService(mock_dm)
    overview = _overview("Sevilla", "valencia cf")
    overview["away_stats"]["shots"] = 5

    # The club (away) scored 0 with goals 0: consistent, so it saves.
    service.save_match(overview, [_outfield()])  # type: ignore[arg-type]

    mock_dm.add_match.assert_called_once()


def test_stats_are_checked_against_the_club_even_when_it_is_the_away_side(
    mock_dm: MagicMock,
) -> None:
    """A player scoring more than the club (away) is still refused."""
    overview = _overview("Sevilla", "Valencia CF")
    overview["away_score"] = 0

    with pytest.raises(DataDiscrepancyError) as raised:
        MatchService(mock_dm).save_match(  # type: ignore[arg-type]
            overview, [_outfield(goals=2)]
        )

    assert any("more than the club scored" in m for m in raised.value.impossible)


def test_neither_team_being_the_club_is_an_overridable_warning(
    mock_dm: MagicMock,
) -> None:
    """The typo is reported and the side-based checks are skipped, not run wrongly."""
    overview = _overview("Valenci", "Sevilla")
    service = MatchService(mock_dm)

    with pytest.raises(DataDiscrepancyError) as raised:
        service.save_match(overview, [_outfield(goals=3)])  # type: ignore[arg-type]

    error = raised.value
    assert error.impossible == []
    assert error.discrepancies == {}
    assert "Neither Valenci nor Sevilla is Valencia CF" in error.anomalies[0]

    service.save_match(overview, [_outfield(goals=3)], force_save=True)  # type: ignore[arg-type]
    mock_dm.add_match.assert_called_once()


def test_the_warning_is_silent_without_a_career(mock_dm: MagicMock) -> None:
    """No career, no club to be missing."""
    mock_dm.get_current_career_metadata.return_value = None

    MatchService(mock_dm).save_match(_overview("A", "B"), [_outfield()])  # type: ignore[arg-type]

    mock_dm.add_match.assert_called_once()


# ---------------------------------------------------------------------------
# A saved match that breaks the data model is reported, not silently dropped
# ---------------------------------------------------------------------------


def test_a_match_row_that_breaks_the_model_is_reported(
    loaded_data_manager: DataManager,
) -> None:
    """Goals above shots makes the match unreadable and says why."""
    dm = loaded_data_manager
    assert dm.matches_path is not None
    row = {
        "id": 1,
        "datetime": "2026-01-01T00:00:00",
        "data": {"in_game_date": "bad"},
        "player_performances": [],
    }
    dm.matches_path.write_text(json.dumps([row]), encoding="utf-8")

    dm.load_career("Valencia CF")

    (problem,) = dm.load_problems
    assert "records in matches.json could not be read" in problem
