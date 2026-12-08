"""Tests for the app-layer MatchService."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock

import pytest

from src.exceptions import (
    DataDiscrepancyError,
    DataPersistenceError,
    IncompleteDataError,
)
from src.services.app.match_service import MatchService


@pytest.fixture
def mock_dm() -> MagicMock:
    """Return a MagicMock DataManager with no saved matches and no career loaded."""
    data_manager = MagicMock()
    data_manager.find_matching_match.return_value = None
    data_manager.get_current_career_metadata.return_value = None
    return data_manager


@pytest.fixture
def match_service(mock_dm: MagicMock) -> MatchService:
    """Return a MatchService wired to a mock DataManager."""
    return MatchService(mock_dm)


def _overview(
    home_stats: dict[str, object] | None = None,
    away_stats: dict[str, object] | None = None,
    home_score: int = 0,
    away_score: int = 0,
) -> dict[str, object]:
    """Return a minimal valid match overview payload."""
    if home_stats is None:
        home_stats = {
            "shots": 10,
            "fouls_committed": 5,
            "offsides": 2,
            "tackles": 8,
            "passes": 300,
            "xg": 1.2,
        }
    if away_stats is None:
        away_stats = {
            "shots": 5,
            "fouls_committed": 3,
            "offsides": 1,
            "tackles": 6,
            "passes": 200,
            "xg": 0.5,
        }
    return {
        "home_team_name": "Valencia CF",
        "away_team_name": "Sevilla",
        "home_score": home_score,
        "away_score": away_score,
        "home_stats": home_stats,
        "away_stats": away_stats,
    }


def _outfield(
    goals: int = 0,
    shots: int = 5,
    fouls_committed: int = 2,
    offsides: int = 1,
    tackles: int = 4,
    passes: int = 50,
) -> dict[str, object]:
    """Return a minimal outfield performance payload for cohesion checks."""
    return {
        "performance_type": "Outfield",
        "goals": goals,
        "shots": shots,
        "fouls_committed": fouls_committed,
        "offsides": offsides,
        "tackles": tackles,
        "passes": passes,
    }


def _active_career_meta(mock_dm: MagicMock) -> None:
    """Configure mock_dm to return a Valencia CF career meta."""
    meta = MagicMock()
    meta.club_name = "Valencia CF"
    mock_dm.get_current_career_metadata.return_value = meta


# ---------------------------------------------------------------------------
# save_match — guard clause
# ---------------------------------------------------------------------------


def test_save_match_raises_when_overview_is_empty(
    match_service: MatchService,
) -> None:
    """save_match raises IncompleteDataError when the overview payload is empty."""
    with pytest.raises(IncompleteDataError, match="Missing match overview data"):
        match_service.save_match({})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# save_match — happy path
# ---------------------------------------------------------------------------


def test_save_match_delegates_to_data_manager_without_performances(
    match_service: MatchService,
    mock_dm: MagicMock,
) -> None:
    """save_match calls DataManager.add_match with an empty performances list."""
    overview = _overview()

    match_service.save_match(overview)  # type: ignore[arg-type]

    mock_dm.add_match.assert_called_once_with(
        match_data=overview,
        player_performances=[],
    )


def test_save_match_passes_performances_through_with_force_save(
    match_service: MatchService,
    mock_dm: MagicMock,
) -> None:
    """save_match passes player performances to DataManager when force_save=True."""
    overview = _overview()
    performances = [_outfield()]

    match_service.save_match(  # type: ignore[arg-type]
        overview,
        player_performances=performances,
        force_save=True,  # type: ignore[arg-type]
    )

    mock_dm.add_match.assert_called_once_with(
        match_data=overview,
        player_performances=performances,
    )


def test_save_match_wraps_data_manager_error_as_persistence_error(
    match_service: MatchService,
    mock_dm: MagicMock,
) -> None:
    """save_match wraps a DataManager failure in DataPersistenceError."""
    mock_dm.add_match.side_effect = RuntimeError("write failed")

    with pytest.raises(DataPersistenceError, match="Failed to save match data"):
        match_service.save_match(_overview())  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# save_match — stat cohesion check
# ---------------------------------------------------------------------------


def test_save_match_raises_discrepancy_when_shots_mismatch(
    match_service: MatchService,
    mock_dm: MagicMock,
) -> None:
    """save_match raises DataDiscrepancyError when shot counts mismatch."""
    _active_career_meta(mock_dm)
    home_stats: dict[str, object] = {
        "shots": 10,
        "fouls_committed": 2,
        "offsides": 0,
        "tackles": 5,
        "passes": 60,
        "xg": 1.0,
    }
    overview = _overview(home_stats=home_stats)
    performances = [
        _outfield(shots=3, fouls_committed=2, offsides=0, tackles=5, passes=60)
    ]

    with pytest.raises(DataDiscrepancyError):
        match_service.save_match(overview, player_performances=performances)  # type: ignore[arg-type]


def test_save_match_skips_cohesion_check_when_force_save(
    match_service: MatchService,
    mock_dm: MagicMock,
) -> None:
    """force_save=True bypasses cohesion validation and calls DataManager.add_match."""
    _active_career_meta(mock_dm)
    home_stats: dict[str, object] = {
        "shots": 10,
        "fouls_committed": 2,
        "offsides": 0,
        "tackles": 5,
        "passes": 60,
        "xg": 1.0,
    }
    overview = _overview(home_stats=home_stats)
    performances = [
        _outfield(shots=3, fouls_committed=2, offsides=0, tackles=5, passes=60)
    ]

    match_service.save_match(  # type: ignore[arg-type]
        overview,
        player_performances=performances,
        force_save=True,  # type: ignore[arg-type]
    )

    mock_dm.add_match.assert_called_once()


def test_save_match_skips_cohesion_when_no_career_metadata(
    match_service: MatchService,
    mock_dm: MagicMock,
) -> None:
    """save_match proceeds without error when no career metadata is loaded."""
    mock_dm.get_current_career_metadata.return_value = None
    home_stats: dict[str, object] = {
        "shots": 99,
        "fouls_committed": 0,
        "offsides": 0,
        "tackles": 0,
        "passes": 0,
        "xg": 0,
    }
    overview = _overview(home_stats=home_stats)
    performances = [_outfield(shots=1)]

    match_service.save_match(overview, player_performances=performances)  # type: ignore[arg-type]

    mock_dm.add_match.assert_called_once()


def test_save_match_reports_an_own_goal_as_an_overridable_anomaly(
    match_service: MatchService,
    mock_dm: MagicMock,
) -> None:
    """Players scoring fewer than the club is flagged, but force-saving is allowed."""
    _active_career_meta(mock_dm)
    home_stats: dict[str, object] = {
        "shots": 2,
        "fouls_committed": 2,
        "offsides": 0,
        "tackles": 5,
        "passes": 60,
        "xg": 1.0,
    }
    # Valencia CF scored 2, the player scored 1: an own goal or a missing scorer
    overview = _overview(home_score=2, away_score=0, home_stats=home_stats)
    performances = [
        _outfield(goals=1, shots=2, fouls_committed=2, offsides=0, tackles=5, passes=60)
    ]

    with pytest.raises(DataDiscrepancyError) as raised:
        match_service.save_match(overview, player_performances=performances)  # type: ignore[arg-type]

    assert raised.value.discrepancies == {}
    assert raised.value.impossible == []
    assert "fewer than the club scored (2)" in raised.value.anomalies[0]
    mock_dm.add_match.assert_not_called()

    match_service.save_match(  # type: ignore[arg-type]
        overview, player_performances=performances, force_save=True
    )
    mock_dm.add_match.assert_called_once()


def test_save_match_allows_passes_within_tolerance(
    match_service: MatchService,
    mock_dm: MagicMock,
) -> None:
    """A passes gap of up to 20 (for GK passes) is allowed without a discrepancy."""
    _active_career_meta(mock_dm)
    home_stats: dict[str, object] = {
        "shots": 5,
        "fouls_committed": 2,
        "offsides": 0,
        "tackles": 4,
        "passes": 70,
        "xg": 1.0,
    }
    # 70 team passes vs 60 player passes: gap of 10 (within tolerance)
    overview = _overview(home_stats=home_stats)
    performances = [
        _outfield(shots=5, fouls_committed=2, offsides=0, tackles=4, passes=60)
    ]

    match_service.save_match(overview, player_performances=performances)  # type: ignore[arg-type]

    mock_dm.add_match.assert_called_once()


# ---------------------------------------------------------------------------
# get_latest_match_in_game_date
# ---------------------------------------------------------------------------


def test_get_latest_match_in_game_date_returns_date_from_data_manager(
    match_service: MatchService,
    mock_dm: MagicMock,
) -> None:
    """get_latest_match_in_game_date returns the datetime from DataManager."""
    expected = datetime(2024, 8, 15)
    mock_dm.get_latest_match_in_game_date.return_value = expected

    result = match_service.get_latest_match_in_game_date()

    assert result == expected


def test_get_latest_match_in_game_date_returns_none_on_error(
    match_service: MatchService,
    mock_dm: MagicMock,
) -> None:
    """get_latest_match_in_game_date returns None when DataManager raises."""
    mock_dm.get_latest_match_in_game_date.side_effect = Exception("no matches")

    result = match_service.get_latest_match_in_game_date()

    assert result is None


# ---------------------------------------------------------------------------
# save_match - impossible facts, anomalies and duplicates
# ---------------------------------------------------------------------------


def _keeper(
    goals_conceded: int = 0, penalty_goals_conceded: int = 0, **extra: int
) -> dict[str, object]:
    """Return a minimal goalkeeper performance payload."""
    return {
        "performance_type": "GK",
        "goals_conceded": goals_conceded,
        "penalty_goals_conceded": penalty_goals_conceded,
        **extra,
    }


def _matching_stats(shots: int, passes: int = 60) -> dict[str, object]:
    """Return team stats that agree with a single `_outfield` performance."""
    return {
        "shots": shots,
        "fouls_committed": 2,
        "offsides": 1,
        "tackles": 4,
        "passes": passes,
        "xg": 1.0,
    }


def test_players_scoring_more_than_the_club_can_never_be_force_saved(
    match_service: MatchService, mock_dm: MagicMock
) -> None:
    """Player goals above the club's score are refused even with force_save."""
    _active_career_meta(mock_dm)
    overview = _overview(
        home_score=1,
        home_stats=_matching_stats(shots=5, passes=50),
    )
    performances = [_outfield(goals=3, shots=5, passes=50)]

    for force in (False, True):
        with pytest.raises(DataDiscrepancyError) as raised:
            match_service.save_match(  # type: ignore[arg-type]
                overview, player_performances=performances, force_save=force
            )
        assert "more than the club scored (1)" in raised.value.impossible[0]

    mock_dm.add_match.assert_not_called()


def test_a_player_with_more_goals_than_shots_is_refused_and_listed_for_review(
    match_service: MatchService, mock_dm: MagicMock
) -> None:
    """Goals above shots is impossible, and the review grid gets goals and shots."""
    _active_career_meta(mock_dm)
    overview = _overview(home_score=6, home_stats=_matching_stats(shots=6, passes=50))
    performance = _outfield(goals=6, shots=6, passes=50)
    performance.update({"player_name": "Almada", "goals": 8})

    with pytest.raises(DataDiscrepancyError) as raised:
        match_service.save_match(  # type: ignore[arg-type]
            overview, player_performances=[performance], force_save=True
        )

    error = raised.value
    assert any(line.startswith("Almada: goals (8)") for line in error.impossible)
    # Team shots match the players' sum, yet the stat is offered for correction.
    assert error.discrepancies["shots"] == {
        "expected": 6,
        "actual": 6,
        "strict": False,
    }
    assert error.discrepancies["goals"]["actual"] == 8


def test_force_save_skips_the_overridable_findings_only(
    match_service: MatchService, mock_dm: MagicMock
) -> None:
    """With nothing impossible, force_save bypasses totals and anomalies."""
    _active_career_meta(mock_dm)
    overview = _overview(
        home_score=3, away_score=0, home_stats=_matching_stats(shots=99)
    )
    performances = [_outfield(goals=1, shots=5), _keeper(goals_conceded=1)]

    with pytest.raises(DataDiscrepancyError) as raised:
        match_service.save_match(overview, player_performances=performances)  # type: ignore[arg-type]
    assert raised.value.discrepancies
    assert raised.value.anomalies

    match_service.save_match(  # type: ignore[arg-type]
        overview, player_performances=performances, force_save=True
    )
    mock_dm.add_match.assert_called_once()


@pytest.mark.parametrize(
    ("assists", "expected_note"),
    [(4, "assists (4) are more than the club scored (3)"), (3, None)],
)
def test_assists_above_the_club_score_are_an_anomaly(
    match_service: MatchService,
    mock_dm: MagicMock,
    assists: int,
    expected_note: str | None,
) -> None:
    """Assists beyond the club's goals are flagged; equal is fine."""
    _active_career_meta(mock_dm)
    overview = _overview(home_score=3, home_stats=_matching_stats(shots=5, passes=50))
    performance = _outfield(goals=3, shots=5, passes=50)
    performance["assists"] = assists

    if expected_note is None:
        match_service.save_match(overview, player_performances=[performance])  # type: ignore[arg-type]
        mock_dm.add_match.assert_called_once()
        return
    with pytest.raises(DataDiscrepancyError) as raised:
        match_service.save_match(overview, player_performances=[performance])  # type: ignore[arg-type]
    assert any(expected_note in note for note in raised.value.anomalies)


@pytest.mark.parametrize(
    ("keeper", "opponent", "raises"),
    [
        (_keeper(2, 1), 3, False),
        (_keeper(2, 0), 3, True),
        (_keeper(0, 2), 0, True),
        (_keeper(3, 0, shoot_out_goals_conceded=8), 3, False),
    ],
)
def test_goalkeeper_goals_conceded_include_penalties(
    match_service: MatchService,
    mock_dm: MagicMock,
    keeper: dict[str, object],
    opponent: int,
    raises: bool,
) -> None:
    """Goals conceded plus penalties must equal the opponent's score."""
    _active_career_meta(mock_dm)
    overview = _overview(
        home_score=0,
        away_score=opponent,
        home_stats=_matching_stats(shots=5, passes=50),
    )
    performances = [_outfield(goals=0, shots=5, passes=50), keeper]

    if raises:
        with pytest.raises(DataDiscrepancyError):
            match_service.save_match(overview, player_performances=performances)  # type: ignore[arg-type]
        mock_dm.add_match.assert_not_called()
    else:
        match_service.save_match(overview, player_performances=performances)  # type: ignore[arg-type]
        mock_dm.add_match.assert_called_once()


def test_a_match_already_saved_is_an_overridable_duplicate_warning(
    match_service: MatchService, mock_dm: MagicMock
) -> None:
    """A saved match with the same date, teams and score warns, and can be forced."""
    saved = MagicMock()
    saved.id = 12
    saved.data.in_game_date = datetime(2030, 5, 10)
    saved.data.home_team_name = "Valencia CF"
    saved.data.away_team_name = "Sevilla"
    saved.data.home_score = 1
    saved.data.away_score = 0
    mock_dm.find_matching_match.return_value = saved
    overview = _overview(home_score=1)
    overview["in_game_date"] = "10/05/30"

    with pytest.raises(DataDiscrepancyError) as raised:
        match_service.save_match(overview)  # type: ignore[arg-type]

    assert "already saved (match 12)" in raised.value.anomalies[0]
    mock_dm.find_matching_match.assert_called_once_with(
        "10/05/30", "Valencia CF", "Sevilla", 1, 0
    )

    match_service.save_match(overview, force_save=True)  # type: ignore[arg-type]
    mock_dm.add_match.assert_called_once()


def test_a_failed_duplicate_lookup_never_blocks_a_save(
    match_service: MatchService, mock_dm: MagicMock
) -> None:
    """If the duplicate look-up errors, the save carries on."""
    mock_dm.find_matching_match.side_effect = RuntimeError("cache not ready")

    match_service.save_match(_overview())  # type: ignore[arg-type]

    mock_dm.add_match.assert_called_once()


def test_no_findings_without_career_metadata_even_with_odd_stats(
    match_service: MatchService, mock_dm: MagicMock
) -> None:
    """Without a career there is no club side, so only the duplicate check runs."""
    mock_dm.get_current_career_metadata.return_value = None
    performances = [_outfield(goals=9, shots=1)]

    match_service.save_match(_overview(), player_performances=performances)  # type: ignore[arg-type]

    mock_dm.add_match.assert_called_once()
