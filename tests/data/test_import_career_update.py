"""Tests for the removed-player rules of ``scripts/import_career.py --update``.

These build their own small records instead of reading ``datasets/``, so they
do not change when a career is refreshed.
"""

import copy
import json
import shutil
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

DUPLICATE = 2  # a typo duplicate with no performances
REGULAR = 3  # a player with performances


def _match(match_id: int, *player_ids: int) -> dict[str, Any]:
    return {
        "id": match_id,
        "data": {"in_game_date": "2026-08-16T00:00:00"},
        "player_performances": [
            {"player_id": pid, "match_rating": None} for pid in player_ids
        ],
    }


MATCHES = [_match(1, REGULAR), _match(2, REGULAR)]
PLAYERS = [
    {"id": 1, "name": "Keeper"},
    {"id": DUPLICATE, "name": "Typo Duplicate"},
    {"id": REGULAR, "name": "Regular"},
]


def _without(player_id: int) -> list[dict[str, Any]]:
    return [p for p in PLAYERS if p["id"] != player_id]


def _problems(
    import_career: ModuleType,
    new_players: list[dict[str, Any]],
    allowed: frozenset[int] = frozenset(),
    old_players: list[dict[str, Any]] | None = None,
) -> list[str]:
    old = PLAYERS if old_players is None else old_players
    return import_career.update_problems(MATCHES, MATCHES, old, new_players, allowed)


def test_unchanged_export_is_a_valid_update(import_career: ModuleType) -> None:
    """An export identical to the existing career raises no problems."""
    assert _problems(import_career, PLAYERS) == []


def test_a_vanished_player_is_rejected_and_the_message_names_the_flag(
    import_career: ModuleType,
) -> None:
    """A missing player id fails unless the removal is allowed explicitly."""
    problems = _problems(import_career, _without(DUPLICATE))

    assert len(problems) == 1
    assert f"player id={DUPLICATE}" in problems[0]
    assert f"--allow-removed-ids {DUPLICATE}" in problems[0]


def test_an_allowed_removal_of_a_player_without_performances_passes(
    import_career: ModuleType,
) -> None:
    """Naming the id makes the removal acceptable."""
    assert _problems(import_career, _without(DUPLICATE), frozenset({DUPLICATE})) == []


def test_a_player_with_performances_cannot_be_removed_even_if_allowed(
    import_career: ModuleType,
) -> None:
    """Removing someone who played would orphan their performances."""
    problems = _problems(import_career, _without(REGULAR), frozenset({REGULAR}))

    assert any("has match performances" in p for p in problems)


def test_allowing_a_player_who_is_still_in_the_export_is_an_error(
    import_career: ModuleType,
) -> None:
    """A flagged id that the export still contains contradicts the flag."""
    problems = _problems(import_career, PLAYERS, frozenset({DUPLICATE}))

    assert any(
        f"--allow-removed-ids {DUPLICATE}" in p and "still in the export" in p
        for p in problems
    )


@pytest.mark.parametrize("player_id", [DUPLICATE, 9999])
def test_an_id_already_gone_from_the_datasets_is_not_a_problem(
    import_career: ModuleType, player_id: int
) -> None:
    """After the removal was applied the same flag is harmless (repeat imports)."""
    already_removed = _without(DUPLICATE)

    assert (
        _problems(
            import_career,
            already_removed,
            frozenset({player_id}),
            old_players=already_removed,
        )
        == []
    )


def test_other_disappearances_still_fail_when_one_is_allowed(
    import_career: ModuleType,
) -> None:
    """Allowing one id does not excuse any other missing player."""
    new_players = [p for p in PLAYERS if p["id"] == 1]
    problems = _problems(import_career, new_players, frozenset({DUPLICATE}))

    assert any(f"player id={REGULAR}" in p and "disappeared" in p for p in problems)
    assert not any(f"player id={DUPLICATE}" in p for p in problems)


def _stage(careers_path: Path, tmp_path: Path) -> tuple[Path, Path, int]:
    """Stage an old dataset holding a typo duplicate, and the clean export.

    The destination dataset is Arsenal plus one extra player copied from an
    existing one (new id and name, no performances); the export is plain
    Arsenal, so updating drops that player.
    """
    datasets = tmp_path / "datasets"
    dest = datasets / "careers" / "arsenal_2"
    shutil.copytree(careers_path / "arsenal_2", dest)
    export = tmp_path / "export" / "arsenal_2"
    shutil.copytree(careers_path / "arsenal_2", export)

    players = json.loads((dest / "players.json").read_text(encoding="utf-8"))
    duplicate = copy.deepcopy(players[0])
    duplicate["id"] = max(p["id"] for p in players) + 1
    duplicate["name"] = "Typo Duplicate"
    (dest / "players.json").write_text(
        json.dumps([*players, duplicate]), encoding="utf-8"
    )
    return datasets, export, duplicate["id"]


def test_main_rejects_then_accepts_a_deliberate_removal(
    import_career: ModuleType, careers_path: Path, tmp_path: Path
) -> None:
    """End to end: without the flag nothing changes; with it the career updates."""
    datasets, export, duplicate_id = _stage(careers_path, tmp_path)
    dest = datasets / "careers" / "arsenal_2" / "players.json"
    before = dest.read_bytes()
    base = [str(export), "--update", "--datasets-dir", str(datasets)]

    assert import_career.main(base) == 1
    assert dest.read_bytes() == before

    flagged = [*base, "--allow-removed-ids", str(duplicate_id)]
    assert import_career.main(flagged) == 0
    written = json.loads(dest.read_text(encoding="utf-8"))
    assert all(p["id"] != duplicate_id for p in written)

    # Repeating the very same command (e.g. to add --promote later) still works.
    assert import_career.main(flagged) == 0


def test_allow_removed_ids_needs_update(
    import_career: ModuleType, careers_path: Path, tmp_path: Path
) -> None:
    """The flag is meaningless for a new career, so it is refused."""
    _, export, duplicate_id = _stage(careers_path, tmp_path)
    empty_datasets = tmp_path / "other_datasets"

    code = import_career.main(
        [
            str(export),
            "--datasets-dir",
            str(empty_datasets),
            "--allow-removed-ids",
            str(duplicate_id),
        ]
    )

    assert code == 1
    assert not (empty_datasets / "careers").exists()
