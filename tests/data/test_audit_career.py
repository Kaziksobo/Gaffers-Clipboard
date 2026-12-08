"""Tests for ``scripts/audit_career.py``, the read-only career audit.

The audit is run on the real datasets (which must come back with nothing
impossible) and on copies that have been deliberately broken one way at a time, so
each check is shown to fire.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from tests.data.conftest import CareerRecords

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "audit_career.py"
_VALENCIA = "valencia_cf_1"


@pytest.fixture(scope="module")
def audit() -> ModuleType:
    """Load the audit script as a module."""
    spec = importlib.util.spec_from_file_location("audit_career", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses looks its own module up in sys.modules while the class is built.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def valencia(careers: dict[str, CareerRecords]) -> CareerRecords:
    """Return a private copy of the Valencia dataset that a test may break."""
    source = careers[_VALENCIA]
    return type(source)(
        name=source.name,
        club=source.club,
        metadata=copy.deepcopy(source.metadata),
        matches=copy.deepcopy(source.matches),
        players=copy.deepcopy(source.players),
    )


def _categories(findings: list[Any], severity: str | None = None) -> set[str]:
    return {f.category for f in findings if severity in (None, f.severity)}


def _run(audit: ModuleType, career: CareerRecords) -> list[Any]:
    return audit.audit_records(career.club, career.players, career.matches)


def _outfield(career: CareerRecords) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return a match and an outfield performance in it with some shots."""
    for match in career.matches:
        for performance in match["player_performances"]:
            if performance["performance_type"] == "Outfield" and performance["shots"]:
                return match, performance
    raise AssertionError("no outfield performance with shots")


# ---------------------------------------------------------------------------
# The real data
# ---------------------------------------------------------------------------


def test_real_datasets_have_nothing_impossible(
    audit: ModuleType, career_name: str, careers: dict[str, CareerRecords]
) -> None:
    """Every registered career comes back with no impossible finding."""
    findings = _run(audit, careers[career_name])

    assert [f for f in findings if f.severity == "impossible"] == []


# ---------------------------------------------------------------------------
# Each check fires on a deliberately broken copy
# ---------------------------------------------------------------------------


def test_goals_above_shots_is_impossible(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """A player with more goals than shots makes the row unreadable, with the reason.

    The data model refuses such a row, so the match is reported as unreadable.
    """
    _, performance = _outfield(valencia)
    performance["goals"] = performance["shots"] + 1

    findings = _run(audit, valencia)

    assert any(
        f.severity == "impossible"
        and f.category == "unreadable"
        and "should not be greater than Shots" in f.message
        for f in findings
    )


def test_a_rate_above_zero_with_a_zero_count_is_impossible(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """Shot accuracy with no shots makes the row unreadable, with the reason."""
    _, performance = _outfield(valencia)
    performance["shots"] = 0
    performance["goals"] = 0
    performance["shot_accuracy"] = 60

    findings = _run(audit, valencia)

    assert any(
        f.severity == "impossible"
        and f.category == "unreadable"
        and "Shot Accuracy is 60%" in f.message
        for f in findings
    )


def test_assists_above_passes_is_a_stat_rule_break(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """Assists above passes is not part of the data model, so the audit reports it."""
    _, performance = _outfield(valencia)
    performance["assists"] = performance["passes"] + 1

    findings = _run(audit, valencia)

    assert any(f.category == "stat rule" and "Assists" in f.message for f in findings)


def test_players_scoring_more_than_the_club_is_impossible(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """Raising a player's goals above the club's score is a match-level fact."""
    match, performance = _outfield(valencia)
    performance["goals"] = 0
    club_home = match["data"]["home_team_name"] == valencia.club
    score = match["data"]["home_score" if club_home else "away_score"]
    performance["goals"] = score + 1
    performance["shots"] = score + 1

    findings = _run(audit, valencia)

    assert any(
        f.severity == "impossible" and "more than the club scored" in f.message
        for f in findings
    )


def test_an_own_goal_is_something_to_check_not_impossible(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """Fewer player goals than the club scored is a check, not an error."""
    findings = _run(audit, valencia)

    assert any(
        f.severity == "check" and "fewer than the club scored" in f.message
        for f in findings
    )


def test_an_unknown_player_id_is_impossible(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """Stats for a player who does not exist are reported."""
    _, performance = _outfield(valencia)
    performance["player_id"] = 999_999

    findings = _run(audit, valencia)

    assert "unknown player" in _categories(findings, "impossible")


def test_a_player_who_had_not_joined_is_impossible(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """Moving a player's signing to after a match they played in is reported."""
    _, performance = _outfield(valencia)
    player = next(p for p in valencia.players if p["id"] == performance["player_id"])
    player["movement_history"] = [
        {
            "kind": "signed",
            "in_game_date": "2099-01-01T00:00:00",
            "loan_terms": None,
            "automatic": False,
            "datetime": None,
        }
    ]

    findings = _run(audit, valencia)

    assert "not at the club" in _categories(findings, "impossible")


def test_an_injury_played_through_is_a_check(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """An injury that began the day before a match he played, lasting months."""
    match, performance = _outfield(valencia)
    player = next(p for p in valencia.players if p["id"] == performance["player_id"])
    day_before = _shift_day(match["data"]["in_game_date"], -1)
    player["injury_history"].append(
        {
            "datetime": "2026-01-01T00:00:00",
            "in_game_date": day_before,
            "injury_detail": "Broken Toe",
            "time_out": 3,
            "time_out_unit": "Months",
        }
    )

    findings = _run(audit, valencia)

    assert "played through an injury" in _categories(findings, "check")


def _shift_day(iso: str, days: int) -> str:
    from datetime import datetime, timedelta

    return (datetime.fromisoformat(iso) + timedelta(days=days)).isoformat()


def test_a_duplicate_match_is_a_check(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """The same date, teams and score under a new id is reported."""
    clone = copy.deepcopy(valencia.matches[0])
    clone["id"] = max(m["id"] for m in valencia.matches) + 1
    valencia.matches.append(clone)

    findings = _run(audit, valencia)

    assert "duplicate match" in _categories(findings, "check")


def test_possession_that_does_not_add_up_is_a_check(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """A possession total far from 100 is reported."""
    valencia.matches[0]["data"]["home_stats"]["possession"] = 8
    valencia.matches[0]["data"]["away_stats"]["possession"] = 60

    findings = _run(audit, valencia)

    assert "possession" in _categories(findings, "check")


def test_a_player_with_no_financials_is_a_check(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """A player without any financial entry is listed."""
    valencia.players[0]["financial_history"] = []

    findings = _run(audit, valencia)

    assert any(
        f.category == "no financials"
        and f.subject == valencia.players[0]["name"].title()
        for f in findings
    )


def test_a_repeated_attribute_update_is_a_check(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """The same screen saved twice is reported as a duplicate snapshot."""
    player = valencia.players[0]
    twin = copy.deepcopy(player["attribute_history"][-1])
    twin["datetime"] = "2030-01-01T00:00:00"
    player["attribute_history"].append(twin)

    findings = _run(audit, valencia)

    assert "duplicate snapshot" in _categories(findings, "check")


def test_a_sale_before_the_last_match_is_a_check(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """A manual sale dated before the player's last appearance is reported."""
    _, performance = _outfield(valencia)
    player = next(p for p in valencia.players if p["id"] == performance["player_id"])
    player["movement_history"] = [
        {
            "kind": "signed",
            "in_game_date": "2000-01-01T00:00:00",
            "loan_terms": None,
            "automatic": False,
            "datetime": None,
        },
        {
            "kind": "sold",
            "in_game_date": "2000-06-01T00:00:00",
            "loan_terms": None,
            "automatic": False,
            "datetime": None,
        },
    ]

    findings = _run(audit, valencia)

    assert "transfer before a match" in _categories(findings, "check")


def test_near_identical_player_names_are_a_check(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """An accent variant of another player's name is reported once."""
    first, second = valencia.players[0], valencia.players[1]
    second["name"] = first["name"] + "é"

    findings = _run(audit, valencia)

    similar = [f for f in findings if f.category == "similar player names"]
    assert len(similar) == 1


def test_a_typo_in_a_team_name_is_a_check(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """Two spellings of the same opponent are reported."""
    names = [
        n
        for m in valencia.matches
        for n in (m["data"]["home_team_name"], m["data"]["away_team_name"])
        if n != valencia.club
    ]
    target = max(set(names), key=names.count)
    for match in valencia.matches:
        if match["data"]["away_team_name"] == target:
            match["data"]["away_team_name"] = target + "r"
            break

    findings = _run(audit, valencia)

    assert "similar team names" in _categories(findings, "check")


def test_unreadable_rows_are_reported_and_the_rest_still_audited(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """A broken player row is impossible, and other checks carry on."""
    del valencia.players[3]["positions"]
    valencia.players[0]["financial_history"] = []

    findings = _run(audit, valencia)

    assert "unreadable" in _categories(findings, "impossible")
    assert "no financials" in _categories(findings, "check")


def test_a_file_that_is_not_a_list_is_reported(
    audit: ModuleType, valencia: CareerRecords
) -> None:
    """A players.json holding an object is one impossible finding, not a crash."""
    findings = audit.audit_records(valencia.club, {"oops": 1}, valencia.matches)

    assert "unreadable" in _categories(findings, "impossible")


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _write(folder: Path, career: CareerRecords) -> Path:
    folder.mkdir()
    for name, rows in (
        ("metadata", career.metadata),
        ("players", career.players),
        ("matches", career.matches),
    ):
        (folder / f"{name}.json").write_text(json.dumps(rows), encoding="utf-8")
    return folder


def test_the_command_exits_zero_for_a_clean_career(
    audit: ModuleType,
    careers: dict[str, CareerRecords],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Nothing impossible means exit code 0 and a summary line."""
    folder = _write(tmp_path / "clean", careers["ipswich_3"])

    code = audit.main([str(folder)])

    assert code == 0
    assert "Result: 0 impossible" in capsys.readouterr().out


def test_the_command_exits_one_when_something_is_impossible(
    audit: ModuleType,
    valencia: CareerRecords,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An impossible finding gives exit code 1 and is listed even with --quiet."""
    _, performance = _outfield(valencia)
    performance["goals"] = performance["shots"] + 1
    folder = _write(tmp_path / "broken", valencia)

    code = audit.main([str(folder), "--quiet"])

    out = capsys.readouterr().out
    assert code == 1
    assert "unreadable" in out
    assert "CHECK (" in out


def test_the_command_never_writes_to_the_folder(
    audit: ModuleType, careers: dict[str, CareerRecords], tmp_path: Path
) -> None:
    """The audit leaves the audited files byte-for-byte as they were."""
    folder = _write(tmp_path / "career", careers["arsenal_2"])
    before = {p.name: p.read_bytes() for p in folder.iterdir()}

    audit.main([str(folder)])

    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before


def test_the_command_reports_a_missing_file_with_exit_two(
    audit: ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A folder without the three files is an error, not a crash."""
    (tmp_path / "empty").mkdir()

    code = audit.main([str(tmp_path / "empty")])

    assert code == 2
    assert "is missing" in capsys.readouterr().out
