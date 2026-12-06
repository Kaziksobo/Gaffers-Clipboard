"""Tests for ``scripts/import_career.py --allow-changed-ids``.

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

MISTYPED = 2  # a match whose possession was fixed in the live data


def _match(match_id: int, away_possession: int = 38) -> dict[str, Any]:
    return {
        "id": match_id,
        "data": {
            "in_game_date": "2026-08-16T00:00:00",
            "home_stats": {"possession": 62},
            "away_stats": {"possession": away_possession},
        },
        "player_performances": [{"player_id": 1, "match_rating": None}],
    }


OLD = [_match(1), _match(MISTYPED, away_possession=1)]
FIXED = [_match(1), _match(MISTYPED, away_possession=38)]
PLAYERS = [{"id": 1, "name": "Keeper"}]


def _problems(
    import_career: ModuleType,
    new: list[dict[str, Any]],
    allowed: frozenset[int] = frozenset(),
) -> list[str]:
    return import_career.update_problems(
        OLD, new, PLAYERS, PLAYERS, frozenset(), allowed
    )


def test_a_changed_match_is_rejected_and_the_message_names_the_flag(
    import_career: ModuleType,
) -> None:
    """An edited existing match fails unless the correction is allowed."""
    problems = _problems(import_career, FIXED)

    assert len(problems) == 1
    assert f"match id={MISTYPED}" in problems[0]
    assert "/data/away_stats/possession: 1 vs 38" in problems[0]
    assert f"--allow-changed-ids {MISTYPED}" in problems[0]


def test_an_allowed_correction_passes(import_career: ModuleType) -> None:
    """Naming the id makes the edit acceptable."""
    assert _problems(import_career, FIXED, frozenset({MISTYPED})) == []


def test_allowing_one_match_does_not_excuse_another(import_career: ModuleType) -> None:
    """Only the named match may differ."""
    new = [_match(1, away_possession=50), *FIXED[1:]]

    problems = _problems(import_career, new, frozenset({MISTYPED}))

    assert len(problems) == 1
    assert "match id=1 changed" in problems[0]


def test_an_allowed_id_that_did_not_change_is_not_a_problem(
    import_career: ModuleType,
) -> None:
    """After the correction was applied the same flag is harmless (repeat imports)."""
    problems = import_career.update_problems(
        FIXED, FIXED, PLAYERS, PLAYERS, frozenset(), frozenset({MISTYPED})
    )

    assert problems == []


def test_an_id_that_is_not_an_existing_match_is_an_error(
    import_career: ModuleType,
) -> None:
    """A typo in the id must not pass silently."""
    problems = _problems(import_career, OLD, frozenset({99}))

    assert problems == [
        "--allow-changed-ids 99: there is no existing match with that id"
    ]


def test_every_changed_value_in_an_allowed_match_is_listed(
    import_career: ModuleType,
) -> None:
    """The accepted edits are printed in full, not only the first."""
    new = copy.deepcopy(FIXED)
    new[1]["data"]["home_stats"]["possession"] = 60

    lines = import_career.accepted_corrections(OLD, new, frozenset({MISTYPED}))

    assert lines == [
        f"match id={MISTYPED} corrected: /data/away_stats/possession: 1 vs 38",
        f"match id={MISTYPED} corrected: /data/home_stats/possession: 62 vs 60",
    ]


def test_rating_differences_are_not_corrections(import_career: ModuleType) -> None:
    """Stored ratings are stripped, so they never count as an edit."""
    new = copy.deepcopy(OLD)
    new[0]["player_performances"][0]["match_rating"] = 7.5

    assert import_career.accepted_corrections(OLD, new, frozenset({1})) == []
    assert _problems(import_career, new) == []


def _stage(careers_path: Path, tmp_path: Path) -> tuple[Path, Path]:
    """Stage a dataset and an export of it where one match was corrected."""
    datasets = tmp_path / "datasets"
    dest = datasets / "careers" / "arsenal_2"
    shutil.copytree(careers_path / "arsenal_2", dest)
    export = tmp_path / "export" / "arsenal_2"
    shutil.copytree(careers_path / "arsenal_2", export)

    matches = json.loads((export / "matches.json").read_text(encoding="utf-8"))
    matches[0]["data"]["away_stats"]["possession"] += 1
    (export / "matches.json").write_text(json.dumps(matches), encoding="utf-8")
    return datasets, export


def test_main_rejects_then_accepts_a_deliberate_correction(
    import_career: ModuleType,
    careers_path: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """End to end: without the flag nothing changes; with it the match updates."""
    datasets, export = _stage(careers_path, tmp_path)
    dest = datasets / "careers" / "arsenal_2" / "matches.json"
    before = dest.read_bytes()
    base = [str(export), "--update", "--datasets-dir", str(datasets)]

    assert import_career.main(base) == 1
    assert dest.read_bytes() == before

    flagged = [*base, "--allow-changed-ids", "1"]
    assert import_career.main(flagged) == 0
    assert "Corrections accepted:" in capsys.readouterr().out
    assert dest.read_bytes() != before

    # Repeating the very same command still works.
    assert import_career.main(flagged) == 0


def test_allow_changed_ids_needs_update(
    import_career: ModuleType, careers_path: Path, tmp_path: Path
) -> None:
    """The flag is meaningless for a new career, so it is refused."""
    _, export = _stage(careers_path, tmp_path)
    empty_datasets = tmp_path / "other_datasets"

    code = import_career.main(
        [
            str(export),
            "--datasets-dir",
            str(empty_datasets),
            "--allow-changed-ids",
            "1",
        ]
    )

    assert code == 1
    assert not (empty_datasets / "careers").exists()
