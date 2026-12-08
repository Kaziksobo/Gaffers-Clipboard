"""Tests for finding existing players whose names nearly match a typed name."""

from __future__ import annotations

import pytest

from src.data_manager import DataManager
from src.services.app.player_service import PlayerService


def _add(dm: DataManager, name: str, date: str = "01/08/24", age: int = 25) -> int:
    return dm.add_or_update_player(
        player_ui_data={
            "name": name,
            "age": age,
            "height": "6'1\"",
            "weight": 170,
            "country": "France",
            "in_game_date": date,
            "diving": 70,
            "handling": 70,
            "kicking": 70,
            "reflexes": 70,
            "positioning": 70,
        },
        position="GK",
        in_game_date=date,
        is_gk=True,
    )


@pytest.fixture
def service(loaded_data_manager: DataManager) -> PlayerService:
    """Return an app PlayerService over a career with a few players."""
    _add(loaded_data_manager, "Kylian Mbappé")
    _add(loaded_data_manager, "John Smith")
    return PlayerService(loaded_data_manager)


def test_an_accent_variant_is_found(service: PlayerService) -> None:
    """Typing Mbappe finds Kylian Mbappé's record after the accent is folded."""
    (match,) = service.find_similar_players("Kylian Mbappe")

    assert match["label"] == "Kylian Mbappé"
    assert match["status"] == "owned"


def test_a_typo_is_found(service: PlayerService) -> None:
    """Typing Jon Smith finds John Smith."""
    (match,) = service.find_similar_players("Jon Smith")

    assert match["label"] == "John Smith"


def test_an_exact_name_is_not_a_near_match(service: PlayerService) -> None:
    """A name someone already has is handled by the exact-name prompt instead."""
    assert service.find_similar_players("john smith") == []


def test_an_unrelated_name_finds_nothing(service: PlayerService) -> None:
    """Nobody close, nobody offered."""
    assert service.find_similar_players("Bukayo Saka") == []


def test_a_departed_player_is_still_offered(
    loaded_data_manager: DataManager, service: PlayerService
) -> None:
    """A sold player is a candidate for a re-signing, so they are included."""
    smith = loaded_data_manager.find_players_by_name("John Smith")[0]
    loaded_data_manager.sell_player(smith.id, "05/01/25")

    (match,) = service.find_similar_players("Jon Smith")

    assert match["status"] == "sold"
    assert match["left_on"] is not None


def test_two_players_with_the_near_name_get_distinct_labels(
    loaded_data_manager: DataManager, service: PlayerService
) -> None:
    """When several players share the near name their labels tell them apart."""
    _add(loaded_data_manager, "John Smith", age=31)

    matches = service.find_similar_players("Jon Smith")

    assert len(matches) == 2
    assert len({m["label"] for m in matches}) == 2
