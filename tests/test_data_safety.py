"""Tests for safe career creation and writes, backups and unreadable-data reports."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.data_manager import DataManager
from src.views.base_view_frame import BaseViewFrame


def _create(dm: DataManager, club: str = "Valencia CF") -> None:
    dm.create_new_career(club, "Ruben Baraja", "24/25", 6, "Professional", "La Liga")


def _add_keeper(dm: DataManager, name: str = "David Raya") -> int:
    return dm.add_or_update_player(
        player_ui_data={
            "name": name,
            "age": 29,
            "height": "6'1\"",
            "weight": 183,
            "country": "Spain",
            "in_game_date": "01/08/24",
            "diving": 84,
            "handling": 78,
            "kicking": 74,
            "reflexes": 86,
            "positioning": 81,
        },
        position="GK",
        in_game_date="01/08/24",
        is_gk=True,
    )


def _fail_on(dm: DataManager, target: Path) -> None:
    """Make the data manager's atomic writes to one file raise OSError."""
    real = dm._json_service.save_json_atomic_or_raise

    def guarded(path: Path, *args: Any, **kwargs: Any) -> None:
        if path == target:
            raise OSError("disk full")
        real(path, *args, **kwargs)

    dm._json_service.save_json_atomic_or_raise = guarded  # type: ignore[method-assign]


# ---------------------------------------------------------------------------
# Creating a career never hides the others
# ---------------------------------------------------------------------------


def test_a_damaged_registry_stops_career_creation_and_is_left_alone(
    tmp_path: Path,
) -> None:
    """A corrupt careers_details.json must not read as empty and be overwritten."""
    dm = DataManager(project_root=tmp_path)
    _create(dm)
    registry = dm.careers_details_path
    registry.write_text("{ not valid json", encoding="utf-8")

    with pytest.raises(ValueError, match="Refusing to save"):
        _create(dm, "Arsenal")

    assert registry.read_text(encoding="utf-8") == "{ not valid json"
    assert not (tmp_path / "data" / "arsenal_2").exists()


def test_creating_the_first_career_works_without_a_registry(tmp_path: Path) -> None:
    """No registry yet is normal: it is created with the first career."""
    dm = DataManager(project_root=tmp_path)

    _create(dm)

    assert dm.get_all_career_names() == ["Valencia CF"]


def test_a_failed_registry_write_leaves_the_new_career_unlisted(
    tmp_path: Path,
) -> None:
    """The career is registered last, so a failure cannot list a broken career."""
    dm = DataManager(project_root=tmp_path)
    _create(dm)
    _fail_on(dm, dm.careers_details_path)

    with pytest.raises(OSError, match="disk full"):
        _create(dm, "Arsenal")

    assert dm.get_all_career_names() == ["Valencia CF"]
    registry = json.loads(dm.careers_details_path.read_text(encoding="utf-8"))
    assert [row["club_name"] for row in registry] == ["Valencia CF"]


def test_a_new_career_has_all_its_files_before_it_is_listed(tmp_path: Path) -> None:
    """Metadata, players and matches exist for every listed career."""
    dm = DataManager(project_root=tmp_path)

    _create(dm)

    folder = tmp_path / "data" / "valencia_cf_1"
    assert {p.name for p in folder.iterdir()} == {
        "metadata.json",
        "players.json",
        "matches.json",
    }


# ---------------------------------------------------------------------------
# Career settings are written atomically and failures are not swallowed
# ---------------------------------------------------------------------------


def test_a_failed_metadata_write_is_reported_not_swallowed(
    loaded_data_manager: DataManager,
) -> None:
    """Adding a competition raises if the write fails (it used to log and carry on)."""
    dm = loaded_data_manager
    _fail_on(dm, dm.data_folder / "valencia_cf_1" / "metadata.json")

    with pytest.raises(OSError, match="disk full"):
        dm.add_competition("Copa Del Rey Extra")

    meta = dm.get_current_career_metadata()
    assert meta is not None
    assert "Copa Del Rey Extra" not in meta.competitions


# ---------------------------------------------------------------------------
# Backups
# ---------------------------------------------------------------------------


def test_the_first_player_save_of_a_session_keeps_a_backup(
    loaded_data_manager: DataManager,
) -> None:
    """players.json.bak holds the file as it was before this session's changes."""
    dm = loaded_data_manager
    assert dm.players_path is not None
    before = dm.players_path.read_text(encoding="utf-8")

    _add_keeper(dm, "David Raya")
    _add_keeper(dm, "Second Keeper")

    backup = dm.players_path.with_suffix(".json.bak")
    assert backup.read_text(encoding="utf-8") == before
    assert len(json.loads(dm.players_path.read_text(encoding="utf-8"))) == 2


# ---------------------------------------------------------------------------
# Unreadable saved data is reported, not hidden
# ---------------------------------------------------------------------------


def _damage_players(dm: DataManager) -> list[dict[str, Any]]:
    """Add an unreadable row to players.json and return the file's rows."""
    assert dm.players_path is not None
    rows = json.loads(dm.players_path.read_text(encoding="utf-8"))
    rows.append({"id": 99, "name": 5})
    dm.players_path.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def test_a_clean_career_has_no_load_problems(loaded_data_manager: DataManager) -> None:
    """Nothing is reported when everything reads."""
    _add_keeper(loaded_data_manager)

    assert loaded_data_manager.load_career("Valencia CF")
    assert loaded_data_manager.load_problems == []


def test_unreadable_players_are_reported_with_the_consequence(
    loaded_data_manager: DataManager,
) -> None:
    """The report names the file, the id, and that saving players is refused."""
    dm = loaded_data_manager
    _add_keeper(dm)
    rows = _damage_players(dm)

    assert dm.load_career("Valencia CF")

    assert len(dm.players) == 1
    (problem,) = dm.load_problems
    assert "1 of 2 records in players.json could not be read (id 99)" in problem
    assert "Saving player changes is refused until this is fixed." in problem
    # Nothing was deleted.
    assert dm.players_path is not None
    assert json.loads(dm.players_path.read_text(encoding="utf-8")) == rows


def test_saving_a_player_is_refused_while_a_row_is_unreadable(
    loaded_data_manager: DataManager,
) -> None:
    """The existing fail-closed rule: a bad row blocks a write, so nothing is lost."""
    dm = loaded_data_manager
    _add_keeper(dm)
    rows = _damage_players(dm)
    dm.load_career("Valencia CF")

    with pytest.raises(ValueError, match="Refusing to save"):
        _add_keeper(dm, "Second Keeper")

    assert dm.players_path is not None
    assert json.loads(dm.players_path.read_text(encoding="utf-8")) == rows


def test_repairing_the_file_clears_the_report_on_refresh(
    loaded_data_manager: DataManager,
) -> None:
    """After the file is fixed, refreshing the cache drops the problem."""
    dm = loaded_data_manager
    _add_keeper(dm)
    rows = _damage_players(dm)
    dm.load_career("Valencia CF")
    assert dm.load_problems

    assert dm.players_path is not None
    dm.players_path.write_text(json.dumps(rows[:1]), encoding="utf-8")
    dm.refresh_players()

    assert dm.load_problems == []


def test_unreadable_matches_are_reported_as_still_saveable(
    loaded_data_manager: DataManager,
) -> None:
    """A damaged matches.json is reported, with the note that new matches still save."""
    dm = loaded_data_manager
    assert dm.matches_path is not None
    dm.matches_path.write_text(
        json.dumps([{"id": 4, "data": "broken"}]), encoding="utf-8"
    )

    dm.load_career("Valencia CF")

    (problem,) = dm.load_problems
    assert "records in matches.json could not be read (id 4)" in problem
    assert "New matches can still be saved" in problem


def test_switching_careers_does_not_carry_problems_over(tmp_path: Path) -> None:
    """Problems belong to the career just loaded."""
    dm = DataManager(project_root=tmp_path)
    _create(dm, "Valencia CF")
    _create(dm, "Arsenal")
    dm.load_career("Valencia CF")
    assert dm.players_path is not None
    dm.players_path.write_text("{broken", encoding="utf-8")
    dm.load_career("Valencia CF")
    assert dm.load_problems

    dm.load_career("Arsenal")

    assert dm.load_problems == []


# ---------------------------------------------------------------------------
# The notice shown after choosing a career
# ---------------------------------------------------------------------------


def _frame(problems: list[str] | None) -> SimpleNamespace:
    warnings: list[dict[str, Any]] = []
    controller = (
        SimpleNamespace(get_load_problems=lambda: problems)
        if problems is not None
        else SimpleNamespace()
    )
    return SimpleNamespace(
        warnings=warnings,
        controller=controller,
        show_warning=lambda **kwargs: warnings.append(kwargs),
    )


def test_the_notice_lists_every_problem_once() -> None:
    """One warning names each problem and says nothing was deleted."""
    host = _frame(["players.json: 1 of 2 records could not be read.", "Second."])

    BaseViewFrame.report_load_problems(host)

    (warning,) = host.warnings
    assert warning["title"] == "Some Saved Data Could Not Be Read"
    assert "- players.json: 1 of 2 records could not be read." in warning["message"]
    assert "- Second." in warning["message"]
    assert "Nothing has been changed or deleted" in warning["message"]


@pytest.mark.parametrize("problems", [[], None])
def test_no_notice_when_nothing_is_wrong_or_the_controller_cannot_say(
    problems: list[str] | None,
) -> None:
    """Silence when there is nothing to report."""
    host = _frame(problems)

    BaseViewFrame.report_load_problems(host)

    assert host.warnings == []
