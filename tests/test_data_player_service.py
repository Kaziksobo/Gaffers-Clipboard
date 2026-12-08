"""Unit tests for the PlayerService data layer.

This module contains unit tests for
``src.services.data.player_service.PlayerService``. The tests cover parsing
and validation of player core fields, building attribute snapshots for
outfield and goalkeeper players, player lookup utilities, and creating or
updating player records.
"""

from __future__ import annotations

import re
from datetime import datetime

import pytest

from src.schemas import GKAttributeSnapshot, Player, PlayerMovement
from src.services.data.player_service import PlayerService

_SIGNED = PlayerMovement(kind="signed", in_game_date="01/08/24")


def _player(
    *,
    player_id: int = 1,
    name: str = "John Doe",
    nationality: str = "England",
    age: int = 22,
    height: str = "5'8\"",
    weight: int = 145,
    positions: list[str] | None = None,
) -> Player:
    """Create a Player instance with default values, allowing overrides for testing."""
    if positions is None:
        positions = ["CM"]
    return Player(
        id=player_id,
        name=name,
        nationality=nationality,
        age=age,
        height=height,
        weight=weight,
        positions=positions,
        attribute_history=[],
        financial_history=[],
        injury_history=[],
        sold=False,
        date_sold=None,
        loaned=False,
    )


@pytest.mark.parametrize(
    ("field", "invalid_value", "expected_error"),
    [
        # Name failures
        ("name", None, "Player name is required as a non-empty string."),
        ("name", "", "Player name is required as a non-empty string."),
        ("name", "   ", "Player name is required as a non-empty string."),
        ("name", 123, "Player name is required as a non-empty string."),
        # Country failures
        ("country", None, "Player country is required as a non-empty string."),
        ("country", False, "Player country is required as a non-empty string."),
        # Height failures
        ("height", "", "Player height is required as a non-empty string."),
        ("height", ["6'0\""], "Player height is required as a non-empty string."),
    ],
)
def test_extract_player_core_fields_invalid_strings_raise_error(
    field: str,
    invalid_value: str | int | dict | bool | None,
    expected_error: str,
    data_player_service: PlayerService,
) -> None:
    """Test that invalid string inputs raise the correct ValueError."""
    payload = {
        "name": "John Doe",
        "country": "England",
        "age": 22,
        "height": """5'8\"""",
        "weight": 145,
        field: invalid_value,
    }

    with pytest.raises(ValueError, match=expected_error):
        data_player_service.extract_player_core_fields(payload)


@pytest.mark.parametrize(
    ("field", "invalid_value", "expected_error"),
    [
        # Age failures
        ("age", None, "Player age is required as an integer."),
        ("age", "twenty", "Player age is required as an integer."),
        ("age", False, "Player age is required as an integer."),  # Boolean trap
        # Weight failures
        ("weight", "   ", "Player weight is required as an integer."),
        ("weight", {"kg": 80}, "Player weight is required as an integer."),
    ],
)
def test_extract_player_core_fields_invalid_ints_raise_error(
    field: str,
    invalid_value: str | int | dict | bool | None,
    expected_error: str,
    data_player_service: PlayerService,
) -> None:
    """Test that invalid integer inputs raise the correct ValueError."""
    payload = {
        "name": "John Doe",
        "country": "England",
        "age": 22,
        "height": "5'8\"",
        "weight": 145,
        field: invalid_value,
    }

    with pytest.raises(ValueError, match=expected_error):
        data_player_service.extract_player_core_fields(payload)


@pytest.mark.parametrize(
    "empty_or_invalid_name",
    [
        "",
        "   ",
        "\n\t",
        None,  # Testing runtime edge case, even though type hint is str
    ],
)
def test_find_players_by_name_returns_nothing_for_empty_input(
    empty_or_invalid_name: str | None,
    data_player_service: PlayerService,
) -> None:
    """Test that providing an empty, whitespace, or None name matches nobody."""
    players = [_player(name="Bukayo Saka")]

    result = data_player_service.find_players_by_name(players, empty_or_invalid_name)

    assert result == []


def test_find_players_by_name_success_case_insensitive(
    data_player_service: PlayerService,
) -> None:
    """Test that the method finds the player regardless of case or whitespace."""
    target_player = _player(player_id=1, name="Bukayo Saka")
    decoy_player = _player(player_id=2, name="Martin Ødegaard")

    players = [decoy_player, target_player]

    find = data_player_service.find_players_by_name
    assert find(players, "Bukayo Saka") == [target_player]
    assert find(players, "bukayo saka") == [target_player]
    assert find(players, "BUKAYO SAKA") == [target_player]
    assert find(players, "  bukayo SAKA  \n") == [target_player]


def test_find_players_by_name_returns_every_player_sharing_the_name(
    data_player_service: PlayerService,
) -> None:
    """Names are not unique, so every match comes back, in list order."""
    first = _player(player_id=4, name="Sam Smith")
    other = _player(player_id=5, name="Someone Else")
    second = _player(player_id=9, name="sam smith")

    result = data_player_service.find_players_by_name(
        [first, other, second], "Sam Smith"
    )

    assert result == [first, second]


def test_find_players_by_name_returns_empty_when_not_found(
    data_player_service: PlayerService,
) -> None:
    """Test that searching for a name not in the list returns an empty list."""
    players = [_player(name="Bukayo Saka")]

    assert data_player_service.find_players_by_name(players, "Declan Rice") == []


def test_find_player_by_id_picks_the_right_twin(
    data_player_service: PlayerService,
) -> None:
    """Looking up by id distinguishes players who share a name."""
    first = _player(player_id=4, name="Sam Smith")
    second = _player(player_id=9, name="Sam Smith")

    assert data_player_service.find_player_by_id([first, second], 9) is second
    assert data_player_service.find_player_by_id([first, second], 4) is first
    assert data_player_service.find_player_by_id([first, second], 5) is None


def test_build_attribute_snapshot_outfield_success(
    data_player_service: PlayerService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that UI payload is correctly stripped, enriched, and routed to the model."""
    captured_payload: dict[str, object] = {}

    def stub_model_validate(payload: dict[str, object]) -> str:
        captured_payload.update(payload)
        return "dummy_outfield_snapshot"

    monkeypatch.setattr(
        "src.services.data.player_service.OutfieldAttributeSnapshot.model_validate",
        stub_model_validate,
    )

    raw_ui_payload = {
        "name": "Bukayo Saka",
        "age": 22,
        "height": "5'10\"",
        "country": "England",
        "sprint_speed": 89,
        "finishing": 82,
    }

    result = data_player_service.build_attribute_snapshot(
        player_ui_data=raw_ui_payload,
        is_gk=False,
        in_game_date="2024-01-01",
        position="RW",
        player_name="Bukayo Saka",
    )

    assert result == "dummy_outfield_snapshot"

    assert "name" not in captured_payload
    assert "age" not in captured_payload
    assert "height" not in captured_payload
    assert "country" not in captured_payload

    assert captured_payload["sprint_speed"] == 89
    assert captured_payload["finishing"] == 82
    assert captured_payload["in_game_date"] == "2024-01-01"
    assert captured_payload["position_type"] == "Outfield"
    assert captured_payload["position"] == "RW"
    assert isinstance(captured_payload["datetime"], datetime)


def test_build_attribute_snapshot_gk_success(
    data_player_service: PlayerService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that Goalkeeper payloads are routed correctly and handle None positions."""
    captured_payload: dict[str, object] = {}

    def stub_model_validate(payload: dict[str, object]) -> str:
        captured_payload.update(payload)
        return "dummy_gk_snapshot"

    monkeypatch.setattr(
        "src.services.data.player_service.GKAttributeSnapshot.model_validate",
        stub_model_validate,
    )

    result = data_player_service.build_attribute_snapshot(
        player_ui_data={"diving": 85, "handling": 80},
        is_gk=True,
        in_game_date="2024-01-01",
        position=None,
        player_name="David Raya",
    )

    assert result == "dummy_gk_snapshot"
    assert captured_payload["position_type"] == "GK"
    assert "position" not in captured_payload
    assert captured_payload["diving"] == 85


def test_build_attribute_snapshot_raises_value_error_on_pydantic_failure(
    data_player_service: PlayerService,
) -> None:
    """Test that a Pydantic ValidationError is caught and re-raised as a ValueError."""
    expected_error_msg = re.escape("Invalid player attributes for 'Martin Ødegaard'.")

    with pytest.raises(ValueError, match=expected_error_msg):
        data_player_service.build_attribute_snapshot(
            player_ui_data={"name": "Martin Ødegaard"},
            is_gk=False,
            in_game_date="2024-01-01",
            position="CM",
            player_name="Martin Ødegaard",
        )


def test_update_existing_player_history_and_bio(
    data_player_service: PlayerService,
) -> None:
    """Test that the player's history and bio are updated correctly."""
    player = _player(
        name="John Doe",
        nationality="England",
        age=20,
        height="5'9\"",
        weight=150,
        positions=["ST"],
    )

    mock_snapshot = "mock_attribute_snapshot_data"

    class MockCoreFields:
        name = "John Doe"
        age = 21
        height = "5'10\""
        weight = 155
        country = "Spain"

    data_player_service.update_existing_player(
        existing_player=player,
        attributes_snapshot=mock_snapshot,
        core_fields=MockCoreFields(),
        position="CAM",
    )

    assert len(player.attribute_history) == 1
    assert player.attribute_history[0] == mock_snapshot
    assert player.age == 21
    assert player.height == "5'10\""
    assert player.weight == 155
    assert player.nationality == "Spain"
    assert "CAM" in player.positions
    assert "ST" in player.positions


def test_create_new_player_missing_data(data_player_service: PlayerService) -> None:
    """Test that creating a new player with missing fields raises ValueError."""

    class MockCoreFields:
        name = "John Doe"
        age = 22
        height = None  # missing required field
        weight = 145
        country = "England"

    expected_error_msg = re.escape(
        "New players require name, country, age, height, weight, and position."
    )

    with pytest.raises(ValueError, match=expected_error_msg):
        data_player_service.create_new_player(
            player_id=1,
            core_fields=MockCoreFields(),
            attributes_snapshot="mock_attributes_snapshot",
            initial_movement=_SIGNED,
            position="LW",
        )


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        ("name", ""),
        ("name", "   "),
        ("country", ""),
        ("country", "   "),
        ("height", ""),
        ("height", "   "),
        ("position", ""),
        ("position", "   "),
    ],
)
def test_create_new_player_rejects_blank_strings(
    field: str,
    invalid_value: str,
    data_player_service: PlayerService,
) -> None:
    """Test that blank string inputs are rejected for new players."""

    class MockCoreFields:
        name = "John Doe"
        age = 22
        height = "5'8\""
        weight = 145
        country = "England"

    core_fields = MockCoreFields()

    position = "LW"
    if field == "position":
        position = invalid_value
    else:
        setattr(core_fields, field, invalid_value)

    expected_error_msg = re.escape(
        "New players require name, country, age, height, weight, and position."
    )

    with pytest.raises(ValueError, match=expected_error_msg):
        data_player_service.create_new_player(
            player_id=1,
            core_fields=core_fields,
            attributes_snapshot="mock_attributes_snapshot",
            initial_movement=_SIGNED,
            position=position,
        )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("CAM", "CAM"),
        ("cam", "CAM"),
        ("Cam", "CAM"),
        (" st ", "ST"),
        (None, None),
        ("", None),
        ("   ", None),
    ],
)
def test_normalize_position_canonicalizes_case(
    raw: str | None, expected: str | None
) -> None:
    """Test that normalize_position uppercases and trims valid positions."""
    assert PlayerService.normalize_position(raw) == expected


def test_normalize_position_rejects_unrecognized_value() -> None:
    """Test that normalize_position raises a clear error for unknown positions."""
    with pytest.raises(ValueError, match="'Striker' is not a recognized position"):
        PlayerService.normalize_position("Striker")


def test_create_new_player_rejects_unrecognized_position(
    data_player_service: PlayerService,
) -> None:
    """Test that create_new_player surfaces a friendly error for a bad position."""

    class MockCoreFields:
        name = "John Doe"
        age = 22
        height = "5'8\""
        weight = 145
        country = "England"

    with pytest.raises(ValueError, match="'Striker' is not a recognized position"):
        data_player_service.create_new_player(
            player_id=1,
            core_fields=MockCoreFields(),
            attributes_snapshot="mock_attributes_snapshot",
            initial_movement=_SIGNED,
            position="Striker",
        )


def test_require_existing_player_invalid_player(
    data_player_service: PlayerService,
) -> None:
    """Test that requiring an unknown player id raises ValueError."""
    players = [
        _player(player_id=1, name="John Doe"),
        _player(player_id=2, name="Jane Smith"),
    ]

    action_description = "update"
    expected_error_msg = re.escape(f"Player 99 not found. Cannot {action_description}.")

    with pytest.raises(ValueError, match=expected_error_msg):
        data_player_service.require_existing_player(
            players=players,
            player_id=99,
            action_description=action_description,
        )


def test_find_identical_player_needs_all_four_details_to_match(
    data_player_service: PlayerService,
) -> None:
    """Name, position, age and nationality must all agree (case-insensitively)."""
    twin = _player(player_id=3, name="Sam Smith", age=30)
    players = [twin, _player(player_id=4, name="Other Person")]
    find = data_player_service.find_identical_player

    assert (
        find(
            players,
            name=" sam SMITH ",
            position=twin.positions[0],
            age=30,
            nationality=twin.nationality.upper(),
        )
        is twin
    )
    assert (
        find(players, name="Sam Smith", position="ZZ", age=30, nationality="England")
        is None
    )
    assert (
        find(
            players,
            name="Sam Smith",
            position=twin.positions[0],
            age=31,
            nationality=twin.nationality,
        )
        is None
    )
    assert (
        find(
            players,
            name="Sam Smith",
            position=twin.positions[0],
            age=30,
            nationality="Nowhere",
        )
        is None
    )


@pytest.mark.parametrize(
    "missing", [{"position": None}, {"age": None}, {"nationality": None}]
)
def test_find_identical_player_matches_nobody_when_a_detail_is_missing(
    data_player_service: PlayerService, missing: dict[str, object]
) -> None:
    """With no position, age or nationality to compare, nothing is a duplicate."""
    player = _player(player_id=3, name="Sam Smith", age=30)
    details: dict[str, object] = {
        "name": "Sam Smith",
        "position": player.positions[0],
        "age": 30,
        "nationality": player.nationality,
    } | missing

    assert data_player_service.find_identical_player([player], **details) is None  # type: ignore[arg-type]


def _gk_snapshot(
    entered: datetime,
    in_game_date: str,
    *,
    diving: int = 78,
    position: str = "GK",
) -> GKAttributeSnapshot:
    return GKAttributeSnapshot.model_validate(
        {
            "datetime": entered,
            "in_game_date": in_game_date,
            "position": position,
            "diving": diving,
            "handling": 78,
            "kicking": 82,
            "reflexes": 81,
            "positioning": 76,
        }
    )


def test_is_repeat_snapshot_ignores_the_entry_time() -> None:
    """Same date and values entered later is a repeat."""
    player = _player(positions=["GK"])
    player.attribute_history.append(_gk_snapshot(datetime(2026, 1, 1), "01/07/30"))

    repeat = _gk_snapshot(datetime(2026, 2, 2), "01/07/30")

    assert PlayerService.is_repeat_snapshot(player, repeat)


@pytest.mark.parametrize(
    ("in_game_date", "diving"),
    [("02/07/30", 78), ("01/07/30", 79)],
    ids=["different date", "different value"],
)
def test_is_repeat_snapshot_needs_the_same_date_and_values(
    in_game_date: str, diving: int
) -> None:
    """A different date or any different attribute is a genuine new update."""
    player = _player(positions=["GK"])
    player.attribute_history.append(_gk_snapshot(datetime(2026, 1, 1), "01/07/30"))

    update = _gk_snapshot(datetime(2026, 2, 2), in_game_date, diving=diving)

    assert not PlayerService.is_repeat_snapshot(player, update)


def test_is_repeat_snapshot_is_false_for_a_player_with_no_snapshots() -> None:
    """With no earlier snapshot there is nothing to repeat."""
    assert not PlayerService.is_repeat_snapshot(
        _player(positions=["GK"]), _gk_snapshot(datetime(2026, 1, 1), "01/07/30")
    )
