"""Tests for scripts/migrate_contract_expiry.py.

The script rewrites a career's ``players.json`` from the old whole-years
``contract_length`` to ``contract_expiry``. The tests build small careers of their
own, so they never depend on what the datasets currently contain.
"""

import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_SCRIPT = (
    Path(__file__).resolve().parent.parent / "scripts" / "migrate_contract_expiry.py"
)
START = datetime(2026, 7, 1)


@pytest.fixture(scope="module")
def migrate() -> ModuleType:
    """Load the migration script as a module."""
    spec = importlib.util.spec_from_file_location("migrate_contract_expiry", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _snapshot(date: str, years: int) -> dict[str, Any]:
    return {
        "datetime": "2026-07-01T10:00:00",
        "in_game_date": f"{date}T00:00:00",
        "wage": 1000,
        "market_value": 2000,
        "contract_length": years,
        "release_clause": 0,
        "sell_on_clause": 0,
    }


def _player(
    player_id: int,
    name: str,
    snapshots: list[dict[str, Any]],
    movements: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": player_id,
        "name": name,
        "nationality": "Spain",
        "age": 25,
        "height": "6'0\"",
        "weight": 175,
        "positions": ["CM"],
        "attribute_history": [],
        "financial_history": snapshots,
        "injury_history": [],
        "suspension_history": [],
        "movement_history": movements
        or [{"kind": "signed", "in_game_date": "2026-07-01T00:00:00"}],
    }


@pytest.fixture
def players() -> list[dict[str, Any]]:
    """Return players covering day one, truncation, a loan and a day-one zero."""
    return [
        _player(1, "Steady", [_snapshot("2026-07-01", 3), _snapshot("2027-07-01", 1)]),
        _player(
            2,
            "Loanee",
            [_snapshot("2026-08-31", 0), _snapshot("2027-07-01", 0)],
            [
                {
                    "kind": "loaned_in",
                    "in_game_date": "2026-08-31T00:00:00",
                    "loan_terms": {"length_seasons": 1.0, "wage_percentage": 50},
                }
            ],
        ),
        _player(3, "Expiring", [_snapshot("2026-07-01", 0)]),
        _player(
            4, "Shrinking", [_snapshot("2026-09-30", 2), _snapshot("2027-09-30", 0)]
        ),
    ]


def _expiries(result: ModuleType, player_id: int) -> list[str | None]:
    player = next(p for p in result.players if p["id"] == player_id)
    return [s["contract_expiry"] for s in player["financial_history"]]


def test_snapshots_convert_by_rule(migrate: ModuleType, players: list[dict]) -> None:
    """Day one, truncation and loan snapshots each get the expected expiry."""
    result = migrate.migrate_players(players, START)

    assert result.errors == []
    assert result.changed is True
    assert _expiries(result, 1) == ["2029-06-30T00:00:00", "2029-06-30T00:00:00"]
    assert _expiries(result, 2) == ["2027-06-30T00:00:00", "2027-06-30T00:00:00"]
    assert _expiries(result, 3) == ["2027-06-30T00:00:00"]
    assert "2 from a loan" in result.notes[0]
    assert "contract_length" not in json.dumps(result.players)


def test_day_one_zero_and_backwards_expiry_are_in_the_review(
    migrate: ModuleType, players: list[dict]
) -> None:
    """Things a human should check are listed, and nothing else is."""
    result = migrate.migrate_players(players, START)

    text = "\n".join(result.review)
    assert "Expiring" in text
    assert "stored 0 on day one" in text
    assert "Shrinking" in text
    assert "earlier than 30/06/2029" in text
    assert "Steady" not in text
    assert "Loanee" not in text


def test_nothing_but_the_contract_changes(
    migrate: ModuleType, players: list[dict]
) -> None:
    """Every other field of every player comes out as it went in."""
    result = migrate.migrate_players(players, START)

    for original, new in zip(players, result.players, strict=True):
        for key in (
            "id",
            "name",
            "nationality",
            "age",
            "height",
            "weight",
            "positions",
        ):
            assert new[key] == original[key]
        assert [m["kind"] for m in new["movement_history"]] == [
            m["kind"] for m in original["movement_history"]
        ]
        for old_snapshot, new_snapshot in zip(
            original["financial_history"], new["financial_history"], strict=True
        ):
            assert new_snapshot["wage"] == old_snapshot["wage"]
            assert new_snapshot["in_game_date"] == old_snapshot["in_game_date"]


def test_migrating_twice_changes_nothing(
    migrate: ModuleType, players: list[dict]
) -> None:
    """Already-migrated players are left alone."""
    first = migrate.migrate_players(players, START)

    second = migrate.migrate_players(first.players, START)

    assert second.errors == []
    assert second.changed is False
    assert second.players == first.players


def test_players_without_a_movement_history_are_refused(
    migrate: ModuleType, players: list[dict]
) -> None:
    """Old-shape players need migrate_player_movements.py first."""
    del players[0]["movement_history"]
    players[0]["sold"] = False

    result = migrate.migrate_players(players, START)

    assert "migrate_player_movements.py" in result.errors[0]
    assert result.players == []


def _career_folder(tmp_path: Path, players: list[dict]) -> Path:
    folder = tmp_path / "data" / "scratch_1"
    folder.mkdir(parents=True)
    (folder / "players.json").write_text(json.dumps(players), encoding="utf-8")
    (folder / "metadata.json").write_text(
        json.dumps({"starting_season": "26/27"}), encoding="utf-8"
    )
    return folder


def test_dry_run_writes_nothing(
    migrate: ModuleType, players: list[dict], tmp_path: Path
) -> None:
    """Without --apply the file is untouched."""
    folder = _career_folder(tmp_path, players)
    before = (folder / "players.json").read_text(encoding="utf-8")

    assert migrate._migrate_folder(folder, apply=False, backup_dir=None) is True
    assert (folder / "players.json").read_text(encoding="utf-8") == before


def test_apply_backs_up_then_writes(
    migrate: ModuleType, players: list[dict], tmp_path: Path
) -> None:
    """--apply keeps the original aside and writes the new field."""
    folder = _career_folder(tmp_path, players)
    backups = tmp_path / "backups"

    assert migrate._migrate_folder(folder, apply=True, backup_dir=backups) is True

    written = json.loads((folder / "players.json").read_text(encoding="utf-8"))
    assert written[0]["financial_history"][0]["contract_expiry"].startswith(
        "2029-06-30"
    )
    backed_up = json.loads(
        (backups / "data_scratch_1" / "players.json").read_text(encoding="utf-8")
    )
    assert backed_up[0]["financial_history"][0]["contract_length"] == 3


def test_apply_refuses_to_overwrite_a_backup(
    migrate: ModuleType, players: list[dict], tmp_path: Path
) -> None:
    """An existing backup is never replaced."""
    folder = _career_folder(tmp_path, players)
    backups = tmp_path / "backups"
    (backups / "data_scratch_1").mkdir(parents=True)
    (backups / "data_scratch_1" / "players.json").write_text("[]", encoding="utf-8")

    assert migrate._migrate_folder(folder, apply=True, backup_dir=backups) is False
    assert "contract_length" in (folder / "players.json").read_text(encoding="utf-8")


def test_datasets_folders_are_refused(migrate: ModuleType) -> None:
    """datasets/ is managed by import_career.py, not this script."""
    folder = migrate.DATASETS_DIR / "careers" / "arsenal_2"

    assert migrate._migrate_folder(folder, apply=False, backup_dir=None) is False


# ---------------------------------------------------------------------------
# The conversion rules
# ---------------------------------------------------------------------------


def test_truncation_picks_the_unique_30_june(migrate: ModuleType) -> None:
    """Whole years 2 on 30/09/26 point at 30/06/29."""
    converted = migrate.legacy_contract_expiry(2, datetime(2026, 9, 30))

    assert converted.expiry == datetime(2029, 6, 30)
    assert converted.rule == "truncation"


def test_zero_means_the_next_30_june(migrate: ModuleType) -> None:
    """A stored 0 is under a year left: the next 30 June."""
    converted = migrate.legacy_contract_expiry(0, datetime(2027, 1, 17))

    assert converted.expiry == datetime(2027, 6, 30)


def test_career_start_reads_whole_years(migrate: ModuleType) -> None:
    """On day one the stored years count from the season start."""
    converted = migrate.legacy_contract_expiry(3, START, career_start=START)

    assert converted.expiry == datetime(2029, 6, 30)
    assert converted.rule == "career_start"


def test_day_one_zero_falls_back_to_truncation(migrate: ModuleType) -> None:
    """A day-one 0 would be 30/06/26, already past, so it is read by truncation."""
    converted = migrate.legacy_contract_expiry(0, START, career_start=START)

    assert converted.expiry == datetime(2027, 6, 30)
    assert converted.rule == "truncation"


def test_first_of_july_a_year_later_uses_truncation(migrate: ModuleType) -> None:
    """Only the career's first day is special; 01/07 a year on is truncated."""
    converted = migrate.legacy_contract_expiry(
        1, datetime(2027, 7, 1), career_start=START
    )

    assert converted.expiry == datetime(2029, 6, 30)


def test_loan_expiry_wins_when_years_agree(migrate: ModuleType) -> None:
    """While on loan the contract is the loan's, if the years match."""
    converted = migrate.legacy_contract_expiry(
        0, datetime(2026, 8, 31), loan_expiry=datetime(2027, 6, 30)
    )

    assert converted.expiry == datetime(2027, 6, 30)
    assert converted.rule == "loan"


def test_loan_expiry_ignored_when_years_disagree(migrate: ModuleType) -> None:
    """A snapshot that is clearly a new permanent contract is not the loan's."""
    converted = migrate.legacy_contract_expiry(
        5, datetime(2027, 8, 31), loan_expiry=datetime(2028, 6, 30)
    )

    assert converted.rule == "truncation"
    assert converted.expiry == datetime(2033, 6, 30)


def test_loan_snapshot_on_the_buy_date_with_a_new_contract_is_permanent(
    migrate: ModuleType,
) -> None:
    """A new multi-year contract on the day the loan is bought is not the loan's."""
    player = _player(
        5,
        "Bought",
        [_snapshot("2027-08-31", 5)],
        [
            {
                "kind": "loaned_in",
                "in_game_date": "2026-08-31T00:00:00",
                "loan_terms": {"length_seasons": 2.0, "wage_percentage": 50},
            },
            {"kind": "loan_bought", "in_game_date": "2027-08-31T00:00:00"},
        ],
    )

    upgraded, conversions = migrate.upgrade_legacy_contracts(player, START)

    assert conversions[0].rule == "truncation"
    assert upgraded["financial_history"][0]["contract_expiry"].startswith("2033-06-30")


def test_upgrade_leaves_the_new_format_alone(migrate: ModuleType) -> None:
    """A player with no legacy contracts comes back unchanged."""
    raw = _player(6, "Done", [{**_snapshot("2026-09-30", 2), "contract_length": None}])
    del raw["financial_history"][0]["contract_length"]

    upgraded, conversions = migrate.upgrade_legacy_contracts(raw, START)

    assert upgraded is raw
    assert conversions == [None]


@pytest.mark.parametrize(
    ("season", "expected"),
    [("26/27", datetime(2026, 7, 1)), ("29/30", datetime(2029, 7, 1)), ("2026", None)],
)
def test_career_start_date(
    migrate: ModuleType, season: str, expected: datetime | None
) -> None:
    """A career starts on 1 July of its first season."""
    assert migrate.career_start_date(season) == expected
