"""Tests for the pure stat rules shared by the forms, the review screen and the save."""

from __future__ import annotations

import pytest

from src.utils import (
    goalkeeper_pair_violations,
    match_anomalies,
    match_impossible_issues,
    outfield_pair_violations,
    rate_count_violations,
    stat_total_is_acceptable,
    zero_rates_for_empty_counts,
)

# ---------------------------------------------------------------------------
# Pair rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stats", "expected"),
    [
        ({"goals": 8, "shots": 6}, "Goals (8) should not be greater than Shots (6)"),
        ({"goals": 1, "shots": 0}, "Goals (1) should not be greater than Shots (0)"),
        (
            {"assists": 5, "passes": 4},
            "Assists (5) should not be greater than Passes (4)",
        ),
        (
            {"distance_sprinted": 2.5, "distance_covered": 2.0},
            "Distance Sprinted (2.5) should not be greater than Distance Covered (2)",
        ),
    ],
)
def test_outfield_pair_violations_flag_each_broken_pair(
    stats: dict[str, object], expected: str
) -> None:
    """Each broken pair is reported with both values."""
    assert outfield_pair_violations(stats) == [expected]


def test_outfield_pair_violations_allow_equal_missing_and_valid_values() -> None:
    """Equal values, missing keys and non-numbers are not violations."""
    assert outfield_pair_violations({"goals": 3, "shots": 3}) == []
    assert outfield_pair_violations({"goals": 3}) == []
    assert outfield_pair_violations({"goals": None, "shots": 0}) == []
    assert outfield_pair_violations({"goals": True, "shots": 0}) == []
    assert outfield_pair_violations({}) == []


def test_outfield_pair_violations_report_every_broken_pair() -> None:
    """Several broken pairs are all listed, in a stable order."""
    stats = {"goals": 2, "shots": 1, "assists": 3, "passes": 1}
    assert len(outfield_pair_violations(stats)) == 2


def test_goalkeeper_pair_violations_cover_saves_and_shots_on_target() -> None:
    """Saves cannot exceed shots on target, nor those exceed shots against."""
    assert goalkeeper_pair_violations(
        {"saves": 5, "shots_on_target": 4, "shots_against": 9}
    ) == ["Saves (5) should not be greater than Shots On Target (4)"]
    assert goalkeeper_pair_violations(
        {"saves": 1, "shots_on_target": 6, "shots_against": 5}
    ) == ["Shots On Target (6) should not be greater than Shots Against (5)"]
    assert (
        goalkeeper_pair_violations(
            {"saves": 3, "shots_on_target": 4, "shots_against": 9}
        )
        == []
    )


# ---------------------------------------------------------------------------
# Rate versus count
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rate_key", "count_key"),
    [
        ("tackle_success_rate", "tackles"),
        ("shot_accuracy", "shots"),
        ("pass_accuracy", "passes"),
        ("dribble_success_rate", "dribbles"),
    ],
)
def test_rate_above_zero_with_a_zero_count_is_a_violation(
    rate_key: str, count_key: str
) -> None:
    """A rate must be 0 when its count is 0, for all four pairs."""
    (message,) = rate_count_violations({rate_key: 80, count_key: 0})
    assert "is 80% but" in message
    assert "is 0" in message


@pytest.mark.parametrize(
    "stats",
    [
        {"shot_accuracy": 0, "shots": 0},
        {"shot_accuracy": 60, "shots": 3},
        {"shot_accuracy": 60},
        {"shots": 0},
        {},
    ],
)
def test_rate_count_violations_accept_consistent_or_missing_values(
    stats: dict[str, object],
) -> None:
    """Zero rate with zero count, a real count, and missing keys are all fine."""
    assert rate_count_violations(stats) == []


def test_zero_rates_for_empty_counts_returns_only_the_needed_updates() -> None:
    """Only rates above 0 with a zero count are zeroed."""
    stats = {
        "tackles": 0,
        "tackle_success_rate": 100,
        "shots": 4,
        "shot_accuracy": 50,
        "passes": 0,
        "pass_accuracy": 0,
    }
    assert zero_rates_for_empty_counts(stats) == {"tackle_success_rate": 0}
    assert zero_rates_for_empty_counts({}) == {}


# ---------------------------------------------------------------------------
# Match-level impossible facts
# ---------------------------------------------------------------------------


def _player(name: str = "Saka", **stats: int) -> dict[str, object]:
    return {"player_name": name, **stats}


def test_impossible_when_players_score_more_than_the_club() -> None:
    """Players' goals above the club's score cannot be true and point at goals."""
    issues = match_impossible_issues(
        2, [_player(goals=2, shots=3), _player("Rice", goals=1, shots=2)]
    )
    assert [i.stats for i in issues] == [("goals",)]
    assert "(3) are more than the club scored (2)" in issues[0].message


def test_impossible_when_a_player_has_more_goals_than_shots() -> None:
    """A player's goals above their shots names the player and both stats."""
    (issue,) = match_impossible_issues(8, [_player("Almada", goals=8, shots=6)])
    assert issue.stats == ("goals", "shots")
    assert issue.message.startswith("Almada: goals (8) are more than shots (6)")


def test_no_impossible_facts_for_a_consistent_match() -> None:
    """Fewer goals than the score (an own goal) is not impossible."""
    assert match_impossible_issues(3, [_player(goals=1, shots=2)]) == []
    assert match_impossible_issues(0, []) == []


# ---------------------------------------------------------------------------
# Match-level anomalies
# ---------------------------------------------------------------------------


def test_anomaly_when_players_score_fewer_than_the_club() -> None:
    """An own goal or a missing scorer is reported once there are outfield rows."""
    (note,) = match_anomalies(4, 0, [_player(goals=3, shots=4)], [])
    assert "fewer than the club scored (4)" in note
    assert match_anomalies(2, 0, [], []) == []


def test_anomaly_when_assists_exceed_the_club_score() -> None:
    """More assists than goals the club scored is flagged."""
    notes = match_anomalies(3, 0, [_player(goals=3, shots=3, assists=5)], [])
    assert any("assists (5) are more than the club scored (3)" in n for n in notes)


@pytest.mark.parametrize(
    ("gk", "opponent", "flagged"),
    [
        ({"goals_conceded": 2, "penalty_goals_conceded": 1}, 3, False),
        ({"goals_conceded": 2, "penalty_goals_conceded": 0}, 3, True),
        ({"goals_conceded": 1, "penalty_goals_conceded": 0}, 0, True),
        ({"goals_conceded": 0, "penalty_goals_conceded": 2}, 0, True),
        # Shoot-out goals are not part of the score and are not counted.
        (
            {
                "goals_conceded": 3,
                "penalty_goals_conceded": 0,
                "shoot_out_goals_conceded": 8,
            },
            3,
            False,
        ),
    ],
)
def test_goalkeeper_conceded_is_compared_with_the_opponent_score(
    gk: dict[str, int], opponent: int, flagged: bool
) -> None:
    """Penalties count towards goals conceded; shoot-outs do not."""
    notes = match_anomalies(0, opponent, [], [gk])
    assert bool(notes) is flagged


def test_goalkeeper_note_says_what_is_unusual() -> None:
    """Conceding fewer suggests an own goal or a missing keeper; more is just wrong."""
    (fewer,) = match_anomalies(0, 2, [], [{"goals_conceded": 1}])
    assert "an own goal, or a goalkeeper is missing" in fewer
    (more,) = match_anomalies(0, 0, [], [{"goals_conceded": 1}])
    assert "missing" not in more


def test_no_goalkeeper_note_without_a_goalkeeper() -> None:
    """With no keeper recorded nothing is said about goals conceded."""
    assert match_anomalies(0, 3, [], []) == []


# ---------------------------------------------------------------------------
# Totals that must agree with the team (passes have a tolerance)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("team_total", "player_sum", "acceptable"),
    [
        (300, 300, True),  # exact
        (300, 290, True),  # goalkeeper's passes unrecorded
        (300, 280, True),  # exactly 20 short is the limit
        (300, 279, False),  # 21 short
        (300, 301, False),  # players can never pass more than the team
        (0, 0, True),
    ],
)
def test_passes_may_fall_short_of_the_team_total_by_the_goalkeepers_passes(
    team_total: int, player_sum: int, acceptable: bool
) -> None:
    """The players' pass sum is acceptable up to 20 below the team total."""
    assert stat_total_is_acceptable("passes", team_total, player_sum) is acceptable


@pytest.mark.parametrize("stat", ["goals", "shots", "tackles", "offsides"])
def test_other_stats_must_match_exactly(stat: str) -> None:
    """Every stat other than passes needs an exact match."""
    assert stat_total_is_acceptable(stat, 10, 10) is True
    assert stat_total_is_acceptable(stat, 10, 9) is False
    assert stat_total_is_acceptable(stat, 10, 11) is False
