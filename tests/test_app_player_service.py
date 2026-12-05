"""Tests for the app-layer PlayerService."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from src.exceptions import DataPersistenceError, IncompleteDataError
from src.services.app.player_service import PlayerService


@pytest.fixture
def mock_dm() -> MagicMock:
    """Return a MagicMock DataManager."""
    return MagicMock()


@pytest.fixture
def player_service(mock_dm: MagicMock) -> PlayerService:
    """Return a PlayerService wired to a mock DataManager."""
    return PlayerService(mock_dm)


def _mock_player(
    name: str,
    player_id: int = 1,
    sold: bool = False,
    loaned: bool = False,
    is_gk: bool = False,
    age: int = 24,
    position: str = "CM",
) -> MagicMock:
    """Return a mock Player with configurable status, id, age and position."""
    p = MagicMock()
    p.id = player_id
    p.name = name
    p.age = age
    p.nationality = "England"
    p.positions = ["GK"] if is_gk else [position]
    p.sold = sold
    p.is_active_at_club = not sold
    p.loaned = loaned
    p.is_goalkeeper = is_gk
    return p


def _labels(choices: list[dict[str, object]]) -> list[str]:
    """Return the labels of a list of player choices."""
    return [str(choice["label"]) for choice in choices]


# ---------------------------------------------------------------------------
# save_player
# ---------------------------------------------------------------------------


def test_save_player_delegates_to_data_manager(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """save_player calls DataManager.add_or_update_player and returns the saved id."""
    mock_dm.add_or_update_player.return_value = 12

    saved_id = player_service.save_player(
        "Saka", {"sprint_speed": 90}, "RW", "01/08/24"
    )

    assert saved_id == 12
    mock_dm.add_or_update_player.assert_called_once_with(
        player_ui_data={"sprint_speed": 90},
        position="RW",
        in_game_date="01/08/24",
        is_gk=False,
        signing=None,
        player_id=None,
    )


def test_save_player_passes_the_existing_player_id(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """An update or re-signing names the existing player by id."""
    player_service.save_player("Saka", {}, "RW", "01/08/24", player_id=7)

    assert mock_dm.add_or_update_player.call_args.kwargs["player_id"] == 7


def test_save_player_reraises_incomplete_data_error(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """save_player re-raises IncompleteDataError from DataManager unchanged."""
    mock_dm.add_or_update_player.side_effect = IncompleteDataError("Missing name")

    with pytest.raises(IncompleteDataError, match="Missing name"):
        player_service.save_player("Saka", {}, "RW", "01/08/24")


def test_save_player_wraps_unexpected_error_as_persistence_error(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """save_player wraps any unexpected exception in DataPersistenceError."""
    mock_dm.add_or_update_player.side_effect = RuntimeError("disk full")

    with pytest.raises(DataPersistenceError, match="Failed to save player data"):
        player_service.save_player("Saka", {}, "RW", "01/08/24")


# ---------------------------------------------------------------------------
# save_financial_data
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("financial_data", "in_game_date", "expected_msg"),
    [
        ({}, "01/08/24", "Financial data fields are empty"),
        ({"wage": 50000}, "", "In-game date is required"),
        ({"wage": 50000}, "   ", "In-game date is required"),
    ],
)
def test_save_financial_data_rejects_incomplete_input(
    financial_data: dict[str, int],
    in_game_date: str,
    expected_msg: str,
    player_service: PlayerService,
) -> None:
    """save_financial_data raises IncompleteDataError for any missing required field."""
    with pytest.raises(IncompleteDataError, match=expected_msg):
        player_service.save_financial_data(
            7,
            financial_data,
            in_game_date,  # type: ignore[arg-type]
        )


def test_save_financial_data_delegates_on_valid_input(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """save_financial_data delegates to DataManager when all fields are present."""
    payload = {"wage": 50000, "market_value": 5000000}

    player_service.save_financial_data(
        7,
        payload,
        "01/08/24",  # type: ignore[arg-type]
    )

    mock_dm.add_financial_data.assert_called_once_with(7, payload, "01/08/24")


def test_save_financial_data_wraps_backend_error(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """save_financial_data wraps a DataManager failure in DataPersistenceError."""
    mock_dm.add_financial_data.side_effect = RuntimeError("oops")

    with pytest.raises(DataPersistenceError, match="Backend failed to save financial"):
        player_service.save_financial_data(
            7,
            {"wage": 1},
            "01/08/24",  # type: ignore[arg-type]
        )


# ---------------------------------------------------------------------------
# add_injury_record
# ---------------------------------------------------------------------------


def test_add_injury_record_rejects_empty_injury_data(
    player_service: PlayerService,
) -> None:
    """add_injury_record raises IncompleteDataError when injury data is empty."""
    with pytest.raises(IncompleteDataError, match="Injury data fields are empty"):
        player_service.add_injury_record(7, {})  # type: ignore[arg-type]


def test_add_injury_record_delegates_on_valid_input(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """add_injury_record delegates to DataManager when inputs are valid."""
    payload = {"type": "hamstring", "date": "01/08/24"}

    player_service.add_injury_record(7, payload)  # type: ignore[arg-type]

    mock_dm.add_injury_record.assert_called_once_with(7, payload)


def test_add_injury_record_wraps_backend_error(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """add_injury_record wraps a DataManager failure in DataPersistenceError."""
    mock_dm.add_injury_record.side_effect = RuntimeError("db error")

    with pytest.raises(DataPersistenceError, match="Failed to save injury data"):
        player_service.add_injury_record(7, {"type": "knee"})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# add_suspension_record
# ---------------------------------------------------------------------------


def test_add_suspension_record_rejects_empty_suspension_data(
    player_service: PlayerService,
) -> None:
    """add_suspension_record raises IncompleteDataError when data is empty."""
    with pytest.raises(IncompleteDataError, match="Suspension data fields are empty"):
        player_service.add_suspension_record(7, {})  # type: ignore[arg-type]


def test_add_suspension_record_delegates_on_valid_input(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """add_suspension_record delegates to DataManager when inputs are valid."""
    payload = {"reason": "Red Card", "matches_out": 3}

    player_service.add_suspension_record(7, payload)  # type: ignore[arg-type]

    mock_dm.add_suspension_record.assert_called_once_with(7, payload)


def test_add_suspension_record_wraps_backend_error(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """add_suspension_record wraps a DataManager failure in DataPersistenceError."""
    mock_dm.add_suspension_record.side_effect = RuntimeError("db error")

    with pytest.raises(DataPersistenceError, match="Failed to save suspension data"):
        player_service.add_suspension_record(7, {"reason": "Red Card"})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# sell / retire / loan out / return / end loan / buy
# ---------------------------------------------------------------------------

_SIMPLE_MOVES = [
    ("sell_player", "sell_player", "Failed to sell player"),
    ("retire_player", "retire_player", "Failed to retire player"),
    ("return_loan_player", "return_loan_player", "Failed to return player from loan"),
    ("end_loan_in_player", "end_loan_in_player", "Failed to end player's loan"),
    ("buy_loaned_player", "buy_loaned_player", "Failed to buy loaned player"),
]


@pytest.mark.parametrize(("method", "dm_method", "failure"), _SIMPLE_MOVES)
def test_dated_moves_delegate_by_player_id_and_wrap_errors(
    player_service: PlayerService,
    mock_dm: MagicMock,
    method: str,
    dm_method: str,
    failure: str,
) -> None:
    """Each transfer action passes the player id and date on, and wraps failures."""
    getattr(player_service, method)(7, "01/08/24")
    getattr(mock_dm, dm_method).assert_called_once_with(7, "01/08/24")

    getattr(mock_dm, dm_method).side_effect = RuntimeError("write failed")
    with pytest.raises(DataPersistenceError, match=failure):
        getattr(player_service, method)(7, "01/08/24")


@pytest.mark.parametrize("blank_date", ["", "   "])
@pytest.mark.parametrize(
    "method",
    [
        "sell_player",
        "retire_player",
        "loan_out_player",
        "return_loan_player",
        "end_loan_in_player",
        "buy_loaned_player",
    ],
)
def test_movement_actions_reject_blank_date(
    player_service: PlayerService, method: str, blank_date: str
) -> None:
    """Every dated transfer action raises IncompleteDataError without a date."""
    args = (7, blank_date, 1, 50) if method == "loan_out_player" else (7, blank_date)
    with pytest.raises(IncompleteDataError, match="In-game date is required"):
        getattr(player_service, method)(*args)


def test_loan_out_player_delegates(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """loan_out_player delegates to DataManager with the player id and terms."""
    player_service.loan_out_player(7, "01/08/24", 1, 50)

    mock_dm.loan_out_player.assert_called_once_with(7, "01/08/24", 1, 50)


def test_loan_out_player_wraps_backend_error(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """loan_out_player wraps a DataManager failure in DataPersistenceError."""
    mock_dm.loan_out_player.side_effect = RuntimeError("network error")

    with pytest.raises(DataPersistenceError, match="Failed to loan out player"):
        player_service.loan_out_player(7, "01/08/24", 1, 50)


# ---------------------------------------------------------------------------
# get_all_player_choices
# ---------------------------------------------------------------------------


def test_get_all_player_choices_returns_empty_when_no_players(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """get_all_player_choices returns [] when DataManager has no players."""
    mock_dm.players = []

    assert player_service.get_all_player_choices() == []


def test_get_all_player_choices_carries_the_player_id(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """Each choice pairs the player's id with a display label."""
    mock_dm.players = [_mock_player("Bukayo Saka", player_id=7)]

    assert player_service.get_all_player_choices() == [
        {"id": 7, "label": "Bukayo Saka"}
    ]


def test_get_all_player_choices_excludes_sold_players(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """get_all_player_choices omits players who have left the club."""
    mock_dm.players = [
        _mock_player("Active Player", 1),
        _mock_player("Sold Player", 2, sold=True),
    ]

    labels = _labels(player_service.get_all_player_choices())

    assert "Active Player" in labels
    assert "Sold Player" not in labels


def test_get_all_player_choices_excludes_loaned_when_flagged(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """get_all_player_choices omits loaned players when remove_on_loan=True."""
    mock_dm.players = [
        _mock_player("Active Player", 1),
        _mock_player("Loaned Player", 2, loaned=True),
    ]

    labels = _labels(player_service.get_all_player_choices(remove_on_loan=True))

    assert labels == ["Active Player"]


def test_get_all_player_choices_includes_loaned_by_default(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """get_all_player_choices includes loaned players when remove_on_loan is False."""
    mock_dm.players = [_mock_player("Loaned Player", loaned=True)]

    assert _labels(player_service.get_all_player_choices()) == ["Loaned Player"]


def test_get_all_player_choices_only_outfield_excludes_gk(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """only_outfield=True returns only non-goalkeeper players."""
    mock_dm.players = [
        _mock_player("Raya", 1, is_gk=True),
        _mock_player("Saka", 2),
    ]

    labels = _labels(player_service.get_all_player_choices(only_outfield=True))

    assert labels == ["Saka"]


def test_get_all_player_choices_only_gk_excludes_outfield(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """only_gk=True returns only goalkeeper players."""
    mock_dm.players = [
        _mock_player("Raya", 1, is_gk=True),
        _mock_player("Saka", 2),
    ]

    labels = _labels(player_service.get_all_player_choices(only_gk=True))

    assert labels == ["Raya"]


def test_get_all_player_choices_conflicting_flags_returns_all(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """Both only_outfield and only_gk True cancels the filter, returning all players."""
    mock_dm.players = [
        _mock_player("Raya", 1, is_gk=True),
        _mock_player("Saka", 2),
    ]

    labels = _labels(
        player_service.get_all_player_choices(only_outfield=True, only_gk=True)
    )

    assert sorted(labels) == ["Raya", "Saka"]


def test_get_all_player_choices_sorts_by_surname(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """get_all_player_choices returns players sorted alphabetically by surname."""
    mock_dm.players = [
        _mock_player("Bukayo Saka", 1),
        _mock_player("Martin Odegaard", 2),
        _mock_player("David Raya", 3),
    ]

    labels = _labels(player_service.get_all_player_choices())

    assert labels == ["Martin Odegaard", "David Raya", "Bukayo Saka"]


def test_get_all_player_choices_excludes_players_who_left_for_any_reason(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """Players whose loan ended (not sold) are also hidden from the squad list."""
    gone = _mock_player("Ended Loan", 2)
    gone.is_active_at_club = False
    mock_dm.players = [_mock_player("Active Player", 1), gone]

    assert _labels(player_service.get_all_player_choices()) == ["Active Player"]


def test_labels_add_position_and_age_only_when_names_clash(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """Same-name players get '(POS)'; a unique name stays plain."""
    mock_dm.players = [
        _mock_player("Sam Smith", 1, position="CB", age=30),
        _mock_player("Sam Smith", 2, position="ST", age=19),
        _mock_player("Bukayo Saka", 3),
    ]

    choices = player_service.get_all_player_choices()

    by_id = {choice["id"]: choice["label"] for choice in choices}
    assert by_id == {
        1: "Sam Smith (CB)",
        2: "Sam Smith (ST)",
        3: "Bukayo Saka",
    }


def test_labels_use_age_for_players_who_share_a_position(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """Same name and same position: shown by age; a different position stays."""
    mock_dm.players = [
        _mock_player("Sam Smith", 4, position="CB", age=30),
        _mock_player("Sam Smith", 9, position="CB", age=19),
        _mock_player("Sam Smith", 6, position="ST", age=30),
    ]

    by_id = {c["id"]: c["label"] for c in player_service.get_all_player_choices()}

    assert by_id == {
        4: "Sam Smith (30)",
        9: "Sam Smith (19)",
        6: "Sam Smith (ST)",
    }


def test_labels_use_nationality_when_position_and_age_also_match(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """Same name, position and age: told apart by nationality."""
    england = _mock_player("Sam Smith", 41, position="CB", age=30)
    england.nationality = "England"
    spain = _mock_player("Sam Smith", 97, position="CB", age=30)
    spain.nationality = "Spain"
    mock_dm.players = [england, spain]

    by_id = {c["id"]: c["label"] for c in player_service.get_all_player_choices()}

    assert by_id == {41: "Sam Smith (England)", 97: "Sam Smith (Spain)"}


def test_labels_keep_the_plain_name_when_everything_matches(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """Identical in every detail: just the name, and the id is never shown."""
    first = _mock_player("Sam Smith", 41, position="CB", age=30)
    first.nationality = "England"
    second = _mock_player("Sam Smith", 97, position="CB", age=30)
    second.nationality = "England"
    mock_dm.players = [first, second]

    labels = _labels(player_service.get_all_player_choices())

    assert labels == ["Sam Smith", "Sam Smith"]


def test_a_name_clash_with_a_departed_twin_keeps_the_plain_label(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """Labels only disambiguate among the players actually listed."""
    mock_dm.players = [
        _mock_player("Sam Smith", 1),
        _mock_player("Sam Smith", 2, sold=True),
    ]

    assert player_service.get_all_player_choices() == [{"id": 1, "label": "Sam Smith"}]


# ---------------------------------------------------------------------------
# find_players_named
# ---------------------------------------------------------------------------


def test_find_players_named_returns_nothing_for_a_new_name(
    player_service: PlayerService, mock_dm: MagicMock
) -> None:
    """A name nobody has matches nobody."""
    mock_dm.find_players_by_name.return_value = []

    assert player_service.find_players_named("Nobody") == []


def test_find_players_named_reports_status_and_departure(
    player_service: PlayerService, mock_dm: MagicMock
) -> None:
    """Each match carries its status and, for a departed player, when they left."""
    active = _mock_player("Sam Smith", 1, position="CB", age=30)
    active.club_status = "owned"
    active.date_sold = None
    active.date_left = None
    gone = _mock_player("Sam Smith", 2, sold=True, position="ST", age=19)
    gone.club_status = "sold"
    gone.date_sold = "SOLD-DATE"
    gone.date_left = None
    mock_dm.find_players_by_name.return_value = [active, gone]

    matches = player_service.find_players_named("sam smith")

    assert matches == [
        {
            "id": 1,
            "label": "Sam Smith (CB)",
            "status": "owned",
            "left_on": None,
        },
        {
            "id": 2,
            "label": "Sam Smith (ST)",
            "status": "sold",
            "left_on": "SOLD-DATE",
        },
    ]


def test_find_players_named_uses_the_retirement_date(
    player_service: PlayerService, mock_dm: MagicMock
) -> None:
    """A retired player's departure date is the date they retired."""
    retired = _mock_player("Old Timer", 3, sold=True)
    retired.club_status = "retired"
    retired.date_left = "RETIRED-DATE"
    mock_dm.find_players_by_name.return_value = [retired]

    assert player_service.find_players_named("Old Timer")[0]["left_on"] == (
        "RETIRED-DATE"
    )


# ---------------------------------------------------------------------------
# get_player_bio
# ---------------------------------------------------------------------------


def test_get_player_bio_returns_none_when_not_found(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """get_player_bio returns None when the player is not in DataManager."""
    mock_dm.find_player_by_id.return_value = None

    assert player_service.get_player_bio(99) is None


def test_get_player_bio_returns_populated_bio_dict(
    player_service: PlayerService,
    mock_dm: MagicMock,
) -> None:
    """get_player_bio returns id, age, height, weight, country and positions."""
    mock_player = MagicMock()
    mock_player.id = 7
    mock_player.name = "Bukayo Saka"
    mock_player.age = 22
    mock_player.height = "5'10\""
    mock_player.weight = 145
    mock_player.nationality = "England"
    mock_player.positions = ["RW", "LW"]
    mock_dm.find_player_by_id.return_value = mock_player

    result = player_service.get_player_bio(7)

    mock_dm.find_player_by_id.assert_called_once_with(7)
    assert result == {
        "id": 7,
        "name": "Bukayo Saka",
        "age": 22,
        "height": "5'10\"",
        "weight": 145,
        "country": "England",
        "positions": ["RW", "LW"],
    }


# ---------------------------------------------------------------------------
# has_financial_data
# ---------------------------------------------------------------------------


def test_has_financial_data_true_when_snapshot_exists(
    player_service: PlayerService, mock_dm: MagicMock
) -> None:
    """A player with a current financial snapshot reports True."""
    player = _mock_player("A")
    player.current_financials = MagicMock()
    mock_dm.find_player_by_id.return_value = player
    assert player_service.has_financial_data(1) is True


def test_has_financial_data_false_without_snapshot(
    player_service: PlayerService, mock_dm: MagicMock
) -> None:
    """A player with no financial history reports False."""
    player = _mock_player("A")
    player.current_financials = None
    mock_dm.find_player_by_id.return_value = player
    assert player_service.has_financial_data(1) is False


def test_has_financial_data_false_for_unknown_player(
    player_service: PlayerService, mock_dm: MagicMock
) -> None:
    """An unknown player reports False."""
    mock_dm.find_player_by_id.return_value = None
    assert player_service.has_financial_data(99) is False


# ---------------------------------------------------------------------------
# find_identical_player
# ---------------------------------------------------------------------------


def test_find_identical_player_returns_the_duplicated_player_with_status(
    player_service: PlayerService, mock_dm: MagicMock
) -> None:
    """A duplicate comes back as a name match carrying its status."""
    twin = _mock_player("sam smith", 5)
    twin.club_status = "owned"
    mock_dm.find_identical_player.return_value = twin

    result = player_service.find_identical_player("Sam Smith", "CM", 24, "England")

    mock_dm.find_identical_player.assert_called_once_with(
        "Sam Smith", "CM", 24, "England"
    )
    assert result == {
        "id": 5,
        "label": "Sam Smith",
        "status": "owned",
        "left_on": None,
    }


def test_find_identical_player_returns_none_when_there_is_no_duplicate(
    player_service: PlayerService, mock_dm: MagicMock
) -> None:
    """No identical player means nothing to refuse."""
    mock_dm.find_identical_player.return_value = None

    assert player_service.find_identical_player("A", "CM", 24, "England") is None
