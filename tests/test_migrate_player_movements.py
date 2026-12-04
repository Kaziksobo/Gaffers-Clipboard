"""Tests for scripts/migrate_player_movements.py.

The script upgrades old-shape ``players.json`` files. The shipped ``datasets/`` are
already migrated, so these tests build their own old-shape careers from a real
player record (to get valid attribute snapshots) and never depend on what the
datasets currently contain.
"""

import copy
import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from src.schemas import Player

_SCRIPT = (
    Path(__file__).resolve().parent.parent / "scripts" / "migrate_player_movements.py"
)
CAREER = "scratch_career"

Records = tuple[list[dict[str, Any]], list[dict[str, Any]]]


@pytest.fixture(scope="module")
def migrate() -> ModuleType:
    """Load the migration script as a module."""
    spec = importlib.util.spec_from_file_location("migrate_player_movements", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules while it executes.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def template(careers_path: Path) -> Records:
    """Real players and matches (Arsenal), used only for valid record shapes."""
    folder = careers_path / "arsenal_2"
    return (
        json.loads((folder / "players.json").read_text(encoding="utf-8")),
        json.loads((folder / "matches.json").read_text(encoding="utf-8")),
    )


def _legacy(raw: dict[str, Any]) -> dict[str, Any]:
    """Return a player in the old shape: sold/date_sold/loaned, no history."""
    status = Player.model_validate(raw)
    old = {k: v for k, v in raw.items() if k != "movement_history"}
    old.update(
        sold=status.sold,
        date_sold=status.date_sold.isoformat() if status.date_sold else None,
        loaned=status.loaned,
    )
    return old


def _synthetic(
    base: dict[str, Any],
    player_id: int,
    name: str,
    first_seen: str,
    **flags: Any,
) -> dict[str, Any]:
    """Return an old-shape player with one snapshot, no performances, and flags."""
    player = copy.deepcopy(_legacy(base))
    player["id"] = player_id
    player["name"] = name
    player["attribute_history"] = [
        {**player["attribute_history"][0], "in_game_date": first_seen}
    ]
    player.update({"sold": False, "date_sold": None, "loaned": False} | flags)
    return player


@pytest.fixture
def career(template: Records) -> Records:
    """Return an old-shape career: real players plus six scripted ones."""
    players, matches = template
    base = players[0]
    old = [_legacy(p) for p in players]
    old += [
        _synthetic(base, 1001, "Test Keep", "2026-07-01T00:00:00"),
        # A typo duplicate of "Test Keep", made by a later attribute update.
        _synthetic(base, 1002, "Test Dup", "2026-08-01T00:00:00", loaned=True),
        _synthetic(base, 1003, "Test Out", "2026-07-01T00:00:00", loaned=True),
        _synthetic(base, 1004, "Test In", "2026-08-31T00:00:00"),
        _synthetic(base, 1005, "Test Lost", "2026-07-01T00:00:00", loaned=True),
        _synthetic(
            base,
            1006,
            "Test Sold",
            "2026-07-01T00:00:00",
            sold=True,
            date_sold="2026-07-10T00:00:00",
        ),
    ]
    return old, matches


@pytest.fixture
def plan(migrate: ModuleType, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Register a scripted plan for the scratch career and return the module."""
    monkeypatch.setitem(
        migrate.CAREER_PLANS,
        CAREER,
        migrate.CareerPlan(
            loans=(
                migrate.Loan("Test Keep", "out", "31/08/26", 1),
                migrate.Loan("Test Out", "out", "01/01/27", 0.5),
                migrate.Loan("Test In", "in", "31/08/26", 1),
            ),
            merges=(("Test Keep", "Test Dup"),),
        ),
    )
    return migrate


def _by_name(players: list[dict[str, Any]], name: str) -> dict[str, Any]:
    return next(p for p in players if p["name"] == name)


def _kinds(player: dict[str, Any]) -> list[str]:
    return [m["kind"] for m in player["movement_history"]]


def _write_career(folder: Path, career: Records) -> bytes:
    raw, matches = career
    folder.mkdir(parents=True)
    (folder / "players.json").write_text(json.dumps(raw), encoding="utf-8")
    (folder / "matches.json").write_text(json.dumps(matches), encoding="utf-8")
    return (folder / "players.json").read_bytes()


def test_known_loans_merge_and_lost_loans(plan: ModuleType, career: Records) -> None:
    """Planned loans are written in full, the duplicate merges, lost loans clear."""
    raw, matches = career
    result = plan.migrate_players(raw, matches, CAREER)
    assert result.errors == []
    players = result.players

    # Duplicate merged into the real player, snapshots in date order.
    assert all(p["name"] != "Test Dup" for p in players)
    keep = _by_name(players, "Test Keep")
    assert [a["in_game_date"][:10] for a in keep["attribute_history"]] == [
        "2026-07-01",
        "2026-08-01",
    ]

    # Loans out: signed, then the dated loan with length and wage.
    loan = keep["movement_history"][-1]
    assert _kinds(keep) == ["signed", "loaned_out"]
    assert loan["in_game_date"][:10] == "2026-08-31"
    assert loan["loan_terms"] == {"length_seasons": 1.0, "wage_percentage": 50}
    out = _by_name(players, "Test Out")
    assert out["movement_history"][-1]["in_game_date"][:10] == "2027-01-01"
    assert out["movement_history"][-1]["loan_terms"]["length_seasons"] == 0.5

    # A loan in replaces the derived signing: the loan is how they arrived.
    loaned_in = _by_name(players, "Test In")
    assert _kinds(loaned_in) == ["loaned_in"]
    assert loaned_in["movement_history"][0]["loan_terms"] == {
        "length_seasons": 1.0,
        "wage_percentage": 50,
    }

    # An unplanned old loan is treated as never having happened.
    lost = _by_name(players, "Test Lost")
    assert _kinds(lost) == ["signed"]
    assert Player.model_validate(lost).loaned is False

    # Sales keep their date as the date of the sold event.
    sold = _by_name(players, "Test Sold")
    assert _kinds(sold) == ["signed", "sold"]
    assert sold["movement_history"][-1]["in_game_date"] == "2026-07-10T00:00:00"

    # The stored status fields are no longer written.
    assert not any({"sold", "date_sold", "loaned"} & p.keys() for p in players)
    assert any("Cleared" in note and "Test Lost" in note for note in result.notes)


def test_scheduled_ends_follow_the_loan_rules(
    plan: ModuleType, career: Records
) -> None:
    """Loans out end on 01/07 or 01/01; a loan in ending in summer ends on 02/07."""
    raw, matches = career
    models = {
        p["name"]: Player.model_validate(p)
        for p in plan.migrate_players(raw, matches, CAREER).players
    }

    assert models["Test Keep"].scheduled_loan_end == datetime(2027, 7, 1)
    assert models["Test Out"].scheduled_loan_end == datetime(2027, 7, 1)
    assert models["Test In"].scheduled_loan_end == datetime(2027, 7, 2)
    assert models["Test Lost"].scheduled_loan_end is None


def test_every_old_loan_is_cleared_without_a_plan(
    migrate: ModuleType, template: Records
) -> None:
    """With no plan, loans vanish; sales keep dates; no other field changes."""
    players, matches = template
    raw = [_legacy(p) for p in players]
    for player in [p for p in raw if not p["sold"]][:3]:
        player["loaned"] = True

    result = migrate.migrate_players(raw, matches, "some_other_career")

    assert result.errors == []
    assert len(result.players) == len(raw)
    assert not any(Player.model_validate(p).loaned for p in result.players)
    for before, after in zip(raw, result.players, strict=True):
        assert Player.model_validate(after).sold == before["sold"]
        if before["sold"]:
            assert _kinds(after) == ["signed", "sold"]
            assert after["movement_history"][-1]["in_game_date"] == before["date_sold"]
        else:
            assert _kinds(after) == ["signed"]


def test_migration_is_idempotent(plan: ModuleType, career: Records) -> None:
    """Running the migration on its own output changes nothing."""
    raw, matches = career
    first = plan.migrate_players(raw, matches, CAREER)
    second = plan.migrate_players(first.players, matches, CAREER)

    assert second.errors == []
    assert second.changed is False
    assert second.players == first.players


def test_a_planned_player_missing_from_the_export_is_skipped_with_a_note(
    plan: ModuleType, career: Records
) -> None:
    """A career export lacking a planned player skips that loan, without failing."""
    raw, matches = career
    without = [p for p in raw if p["name"] != "Test In"]
    result = plan.migrate_players(without, matches, CAREER)

    assert result.errors == []
    assert any("test in" in note.lower() for note in result.notes)


def test_a_loan_dated_before_the_players_last_appearance_is_an_error(
    migrate: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    template: Records,
) -> None:
    """Loan dates must agree with the matches the player actually played in."""
    players, matches = template
    played = {perf["player_id"] for m in matches for perf in m["player_performances"]}
    regular = next(p for p in players if p["id"] in played)
    monkeypatch.setitem(
        migrate.CAREER_PLANS,
        CAREER,
        migrate.CareerPlan(
            loans=(migrate.Loan(regular["name"], "out", "01/01/20", 1),)
        ),
    )

    result = migrate.migrate_players([_legacy(p) for p in players], matches, CAREER)

    assert any("played on" in error for error in result.errors)


def test_the_shipped_ipswich_plan_is_well_formed(migrate: ModuleType) -> None:
    """The real plan has valid dates, lengths, wage shares and a sensible merge."""
    plan = migrate.CAREER_PLANS["ipswich_3"]

    assert len(plan.loans) == 6
    assert plan.merges == (("Finley Barbrook", "Finley Farbrook"),)
    for loan in plan.loans:
        datetime.strptime(loan.start, "%d/%m/%y")
        assert loan.length_seasons in (0.5, 1, 2)
        assert 0 <= loan.wage_percentage <= 100
        assert loan.direction in ("in", "out")
    assert {loan.name for loan in plan.loans if loan.direction == "in"} == {
        "Claudio Echeverri",
        "Dario Essugo",
    }


def test_apply_backs_up_then_writes_and_refuses_to_overwrite_a_backup(
    plan: ModuleType, career: Records, tmp_path: Path
) -> None:
    """--apply copies the original aside, writes valid data, and never overwrites."""
    folder = tmp_path / "data" / CAREER
    original = _write_career(folder, career)
    backups = tmp_path / "backups"

    assert plan._migrate_folder(folder, apply=False, backup_dir=None) is True
    assert (folder / "players.json").read_bytes() == original  # dry run: untouched

    assert plan._migrate_folder(folder, apply=True, backup_dir=backups) is True
    backup = backups / f"data_{CAREER}" / "players.json"
    assert backup.read_bytes() == original
    written = json.loads((folder / "players.json").read_text(encoding="utf-8"))
    for record in written:
        Player.model_validate(record)
    assert all(p["movement_history"] for p in written)
    assert not any({"sold", "date_sold", "loaned"} & p.keys() for p in written)

    # A second apply finds nothing left to do, so touches neither file.
    assert plan._migrate_folder(folder, apply=True, backup_dir=backups) is True
    assert backup.read_bytes() == original


def test_apply_requires_a_backup_dir(
    plan: ModuleType, career: Records, tmp_path: Path
) -> None:
    """Without a backup directory --apply refuses to write."""
    folder = tmp_path / "data" / CAREER
    original = _write_career(folder, career)

    assert plan._migrate_folder(folder, True, None) is False
    assert (folder / "players.json").read_bytes() == original


def test_datasets_folders_are_refused(migrate: ModuleType, careers_path: Path) -> None:
    """The controlled datasets/ copies must go through import_career.py instead."""
    before = (careers_path / "arsenal_2" / "players.json").read_bytes()

    assert migrate._migrate_folder(careers_path / "arsenal_2", False, None) is False
    assert (careers_path / "arsenal_2" / "players.json").read_bytes() == before
