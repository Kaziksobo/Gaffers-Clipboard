"""Check that every real career's contracts are stored as valid expiry dates.

The careers in ``datasets/`` were converted from the old whole-years
``contract_length`` by ``scripts/migrate_contract_expiry.py``; the app itself only
reads ``contract_expiry``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.schemas import Player

if TYPE_CHECKING:
    from tests.data.conftest import CareerRecords, ProjectBuilder


def _players(career: CareerRecords) -> list[tuple[dict, Player]]:
    return [(raw, Player.model_validate(raw)) for raw in career.players]


def test_no_career_still_holds_the_old_contract_field(
    career_name: str, careers: dict[str, CareerRecords]
) -> None:
    """No snapshot carries `contract_length`: it is only for the migration script."""
    for raw in careers[career_name].players:
        for snapshot in raw["financial_history"]:
            assert "contract_length" not in snapshot, raw["name"]


def test_every_recorded_contract_has_an_expiry_on_a_contract_end_date(
    career_name: str, careers: dict[str, CareerRecords]
) -> None:
    """Each snapshot's expiry is 30 June or 31 December, and none was dropped."""
    for raw, player in _players(careers[career_name]):
        for raw_snapshot, snapshot in zip(
            raw["financial_history"], player.financial_history, strict=True
        ):
            if raw_snapshot.get("contract_expiry"):
                assert snapshot.contract_expiry is not None, player.name
                assert (
                    snapshot.contract_expiry.month,
                    snapshot.contract_expiry.day,
                ) in ((6, 30), (12, 31))


def test_contract_never_gets_shorter_between_snapshots(
    career_name: str, careers: dict[str, CareerRecords]
) -> None:
    """A player's expiry only moves later (a renewal), never earlier."""
    for _, player in _players(careers[career_name]):
        history = sorted(player.financial_history, key=lambda s: s.in_game_date)
        expiries = [s.contract_expiry for s in history if s.contract_expiry]
        assert expiries == sorted(expiries), player.name


def test_data_manager_loads_the_contracts(
    career_name: str,
    careers: dict[str, CareerRecords],
    build_career_project: ProjectBuilder,
) -> None:
    """DataManager reads every player and keeps each snapshot's expiry."""
    career = careers[career_name]
    manager = build_career_project(career_name)
    assert manager.load_career(career.club) is True

    expected = {player.id: player for _, player in _players(career)}
    assert len(manager.players) == len(expected)
    for loaded in manager.players:
        assert [s.contract_expiry for s in loaded.financial_history] == [
            s.contract_expiry for s in expected[loaded.id].financial_history
        ]
