"""Tests for player movement history: legacy upgrade, re-signing and loans."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from src.contracts.backend import PlayerSigningPayload
from src.data_manager import DataManager
from src.schemas import LoanTerms, Player, PlayerMovement

GK_NAME = "Giorgi Mamardashvili"
HEIGHT = "5'8\""


def _legacy_player(**overrides: Any) -> dict[str, Any]:
    """Return a raw player payload as written before movement history existed."""
    payload: dict[str, Any] = {
        "id": 1,
        "name": "Legacy Lad",
        "nationality": "England",
        "age": 22,
        "height": HEIGHT,
        "weight": 145,
        "positions": ["CM"],
        "attribute_history": [],
        "sold": False,
        "date_sold": None,
        "loaned": False,
    }
    return payload | overrides


def _gk_payload(in_game_date: str) -> dict[str, Any]:
    return {
        "name": GK_NAME,
        "age": 23,
        "height": "6'6\"",
        "weight": 197,
        "country": "Georgia",
        "in_game_date": in_game_date,
        "diving": 80,
        "handling": 79,
        "kicking": 78,
        "reflexes": 82,
        "positioning": 77,
    }


def _add_gk(
    dm: DataManager,
    in_game_date: str = "01/08/24",
    signing: PlayerSigningPayload | None = None,
) -> int:
    """Save the goalkeeper: a new player the first time, the same record after."""
    existing = dm.find_players_by_name(GK_NAME)
    return dm.add_or_update_player(
        player_ui_data=_gk_payload(in_game_date),
        position="GK",
        in_game_date=in_game_date,
        is_gk=True,
        signing=signing,
        player_id=existing[0].id if existing else None,
    )


def _gk(dm: DataManager) -> Player:
    players = dm.find_players_by_name(GK_NAME)
    assert len(players) == 1
    return players[0]


def _kinds(player: Player) -> list[str]:
    return [m.kind for m in player.movement_history]


# ---------------------------------------------------------------------------
# Schema: legacy upgrade
# ---------------------------------------------------------------------------


def test_legacy_active_player_without_snapshots_has_empty_history() -> None:
    """With no attribute snapshots there is nothing to date a signing from."""
    player = Player.model_validate(_legacy_player())
    assert player.movement_history == []
    assert player.is_active_at_club


def test_legacy_sold_player_gets_sold_movement_at_date_sold() -> None:
    """A pre-history sold player's history ends with a sale on the old date."""
    player = Player.model_validate(_legacy_player(sold=True, date_sold="15/08/24"))

    assert _kinds(player) == ["sold"]
    assert player.movement_history[0].in_game_date == player.date_sold
    assert player.sold is True
    assert not player.is_active_at_club
    assert player.departure_kind == "sold"


def test_legacy_loaned_player_gets_undated_loan_out() -> None:
    """A pre-history loaned player keeps an honestly undated loan-out."""
    player = Player.model_validate(_legacy_player(loaned=True))

    assert _kinds(player) == ["loaned_out"]
    assert player.movement_history[0].in_game_date is None
    assert player.loaned is True
    assert player.is_active_at_club


def test_legacy_loan_can_be_returned_with_a_date() -> None:
    """The return of an undated legacy loan is recorded with a real date."""
    legacy = Player.model_validate(_legacy_player(loaned=True))
    payload = legacy.model_dump(mode="json")
    payload["movement_history"].append(
        {"kind": "loan_return", "in_game_date": "2024-09-01T00:00:00"}
    )

    assert Player.model_validate(payload).loaned is False


def test_history_wins_over_legacy_keys() -> None:
    """When a history is present the old sold/loaned keys are ignored."""
    payload = _legacy_player(
        sold=False,
        loaned=True,
        movement_history=[
            {"kind": "signed", "in_game_date": "01/08/24"},
            {"kind": "sold", "in_game_date": "15/08/24"},
        ],
    )
    player = Player.model_validate(payload)

    assert player.sold is True
    assert player.loaned is False
    assert player.date_sold is not None


def test_legacy_status_keys_are_never_written() -> None:
    """The sold / date_sold / loaned fields are derived, so dumps omit them."""
    player = Player.model_validate(_legacy_player(sold=True, date_sold="15/08/24"))
    dumped = player.model_dump(mode="json")

    assert not {"sold", "date_sold", "loaned"} & dumped.keys()
    assert [m["kind"] for m in dumped["movement_history"]] == ["sold"]
    assert dumped["movement_history"][0]["in_game_date"].startswith("2024-08-15")


def test_a_sold_legacy_player_needs_a_sale_date() -> None:
    """Legacy data saying 'sold' with no date cannot be turned into a history."""
    with pytest.raises(ValidationError, match="date_sold must be provided"):
        Player.model_validate(_legacy_player(sold=True, date_sold=None))


def test_dump_and_reload_round_trips_upgraded_player() -> None:
    """An upgraded legacy player survives a JSON round trip unchanged."""
    original = Player.model_validate(_legacy_player(sold=True, date_sold="15/08/24"))
    reloaded = Player.model_validate(original.model_dump(mode="json"))
    assert reloaded == original


def test_every_career_dataset_player_loads_with_consistent_history(
    careers_path: Path,
) -> None:
    """All shipped career data loads with a history that agrees with its record.

    Files still in the old shape (``sold`` / ``loaned`` keys, no history) must
    upgrade to a history matching those keys; migrated files must simply carry a
    sensible history.
    """
    checked = 0
    for players_file in careers_path.glob("*/players.json"):
        for raw in json.loads(players_file.read_text(encoding="utf-8")):
            player = Player.model_validate(raw)
            checked += 1
            kinds = _kinds(player)

            if "sold" in raw and not raw.get("movement_history"):
                assert player.sold == raw["sold"]
                if raw["sold"]:
                    assert kinds[-1] == "sold"
                    assert player.loaned is False
                elif raw["loaned"]:
                    assert kinds[-1] == "loaned_out"
                else:
                    assert "sold" not in kinds
                    assert "loaned_out" not in kinds
            assert player.is_active_at_club is (player.departure_kind is None)
            if raw["attribute_history"]:
                assert kinds[0] in ("signed", "loaned_in")
    assert checked > 0


# ---------------------------------------------------------------------------
# Schema: movement and loan terms
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("length", [0.5, 1, 2])
def test_loan_terms_accept_game_lengths(length: float) -> None:
    """The three loan lengths the game offers are accepted."""
    assert LoanTerms(length_seasons=length, wage_percentage=50).wage_percentage == 50


@pytest.mark.parametrize(("length", "wage"), [(3, 50), (0.75, 50), (1, -1), (1, 101)])
def test_loan_terms_reject_invalid_values(length: float, wage: int) -> None:
    """Unsupported lengths and out-of-range wage shares are rejected."""
    with pytest.raises(ValidationError):
        LoanTerms(length_seasons=length, wage_percentage=wage)


def test_loaned_in_movement_requires_terms() -> None:
    """A loan-in without terms is invalid, and terms elsewhere are invalid too."""
    with pytest.raises(ValidationError):
        PlayerMovement(kind="loaned_in", in_game_date="01/08/24")
    with pytest.raises(ValidationError):
        PlayerMovement(
            kind="signed",
            in_game_date="01/08/24",
            loan_terms=LoanTerms(length_seasons=1, wage_percentage=50),
        )


def test_new_movements_require_a_date_except_legacy_loan_out() -> None:
    """Only a loan-out may be undated (legacy data)."""
    with pytest.raises(ValidationError):
        PlayerMovement(kind="sold")
    assert PlayerMovement(kind="loaned_out").in_game_date is None


# ---------------------------------------------------------------------------
# DataManager: re-signing
# ---------------------------------------------------------------------------


def test_new_player_starts_with_a_signed_movement(
    loaded_data_manager: DataManager,
) -> None:
    """A newly added player begins with a dated signing."""
    _add_gk(loaded_data_manager)
    player = _gk(loaded_data_manager)

    assert _kinds(player) == ["signed"]
    assert player.movement_history[0].in_game_date is not None


def test_sell_then_re_sign_keeps_the_same_player(
    loaded_data_manager: DataManager,
) -> None:
    """Re-signing a sold player reuses their record and reactivates them."""
    _add_gk(loaded_data_manager)
    original_id = _gk(loaded_data_manager).id
    loaded_data_manager.sell_player(_gk(loaded_data_manager).id, "15/08/24")

    _add_gk(loaded_data_manager, "01/08/26", signing={"kind": "signed"})
    player = _gk(loaded_data_manager)

    assert player.id == original_id
    assert len(loaded_data_manager.players) == 1
    assert _kinds(player) == ["signed", "sold", "signed"]
    assert player.is_active_at_club
    assert player.sold is False
    assert player.date_sold is None
    assert len(player.attribute_history) == 2


def test_saving_a_sold_player_without_confirming_a_re_sign_raises(
    loaded_data_manager: DataManager,
) -> None:
    """A sold player cannot be silently re-added without an explicit signing."""
    _add_gk(loaded_data_manager)
    loaded_data_manager.sell_player(_gk(loaded_data_manager).id, "15/08/24")

    with pytest.raises(ValueError, match="has left the club"):
        _add_gk(loaded_data_manager, "01/08/26")

    player = _gk(loaded_data_manager)
    assert player.sold is True
    assert len(player.attribute_history) == 1


def test_retiring_removes_the_player_without_selling_them(
    loaded_data_manager: DataManager,
) -> None:
    """A retired player has left the club, is not 'sold', and keeps their record."""
    _add_gk(loaded_data_manager)
    loaded_data_manager.retire_player(_gk(loaded_data_manager).id, "30/06/26")
    player = _gk(loaded_data_manager)

    assert _kinds(player) == ["signed", "retired"]
    assert player.club_status == "retired"
    assert player.departure_kind == "retired"
    assert player.sold is False
    assert player.date_sold is None
    assert player.date_left == datetime(2026, 6, 30)
    assert player.is_active_at_club is False
    assert len(player.attribute_history) == 1


def test_a_retired_player_can_only_return_through_a_confirmed_re_sign(
    loaded_data_manager: DataManager,
) -> None:
    """Retirement is final unless the user explicitly signs the player again."""
    _add_gk(loaded_data_manager)
    loaded_data_manager.retire_player(_gk(loaded_data_manager).id, "30/06/26")

    with pytest.raises(ValueError, match="has left the club"):
        _add_gk(loaded_data_manager, "01/08/26")

    _add_gk(loaded_data_manager, "01/08/26", signing={"kind": "signed"})
    assert _kinds(_gk(loaded_data_manager)) == ["signed", "retired", "signed"]


@pytest.mark.parametrize("setup", ["loaned_out", "loaned_in", "retired", "sold"])
def test_only_owned_players_can_retire(
    loaded_data_manager: DataManager, setup: str
) -> None:
    """Players on loan, or who have already left, cannot retire."""
    if setup == "loaned_in":
        _add_gk(loaded_data_manager, signing=_LOAN_IN)
    else:
        _add_gk(loaded_data_manager)
    if setup == "loaned_out":
        loaded_data_manager.loan_out_player(
            _gk(loaded_data_manager).id, "01/09/24", 1, 50
        )
    elif setup == "retired":
        loaded_data_manager.retire_player(_gk(loaded_data_manager).id, "15/08/24")
    elif setup == "sold":
        loaded_data_manager.sell_player(_gk(loaded_data_manager).id, "15/08/24")

    with pytest.raises(ValueError, match="retire"):
        loaded_data_manager.retire_player(_gk(loaded_data_manager).id, "01/06/26")


def test_signing_a_player_already_at_the_club_raises(
    loaded_data_manager: DataManager,
) -> None:
    """A signing is only valid for a player who has left."""
    _add_gk(loaded_data_manager)
    with pytest.raises(ValueError, match="already at the club"):
        _add_gk(loaded_data_manager, "02/08/24", signing={"kind": "signed"})


def test_re_sign_survives_reload(
    loaded_data_manager: DataManager, tmp_path: Path
) -> None:
    """The history persists to disk and reloads identically."""
    _add_gk(loaded_data_manager)
    loaded_data_manager.sell_player(_gk(loaded_data_manager).id, "15/08/24")
    _add_gk(loaded_data_manager, "01/08/26", signing={"kind": "signed"})

    reloaded = DataManager(project_root=tmp_path)
    assert reloaded.load_career("Valencia CF") is True
    player = reloaded.find_players_by_name(GK_NAME)[0]
    assert player is not None
    assert _kinds(player) == ["signed", "sold", "signed"]


# ---------------------------------------------------------------------------
# DataManager: loans out and in
# ---------------------------------------------------------------------------

_LOAN_IN: PlayerSigningPayload = {
    "kind": "loaned_in",
    "loan_length_seasons": 1.0,
    "loan_wage_percentage": 60,
}


def test_loan_out_and_return_are_dated(loaded_data_manager: DataManager) -> None:
    """Loan out and return append dated movements and toggle the flag."""
    _add_gk(loaded_data_manager)
    loaded_data_manager.loan_out_player(_gk(loaded_data_manager).id, "10/08/24", 1, 50)
    assert _gk(loaded_data_manager).loaned is True

    loaded_data_manager.return_loan_player(_gk(loaded_data_manager).id, "10/01/25")
    player = _gk(loaded_data_manager)

    assert player.loaned is False
    assert _kinds(player) == ["signed", "loaned_out", "loan_return"]
    assert player.movement_history[1].in_game_date is not None


def test_return_without_a_loan_raises(loaded_data_manager: DataManager) -> None:
    """Returning a player who is not on loan is rejected."""
    _add_gk(loaded_data_manager)
    with pytest.raises(ValueError, match="not currently loaned out"):
        loaded_data_manager.return_loan_player(_gk(loaded_data_manager).id, "10/01/25")


def test_selling_a_loaned_out_player_clears_loan(
    loaded_data_manager: DataManager,
) -> None:
    """Selling during a loan leaves the player sold and not loaned."""
    _add_gk(loaded_data_manager)
    loaded_data_manager.loan_out_player(_gk(loaded_data_manager).id, "10/08/24", 1, 50)
    loaded_data_manager.sell_player(_gk(loaded_data_manager).id, "15/01/25")

    player = _gk(loaded_data_manager)
    assert player.sold is True
    assert player.loaned is False
    assert _kinds(player) == ["signed", "loaned_out", "sold"]


def test_loan_in_records_terms_and_stays_in_squad(
    loaded_data_manager: DataManager,
) -> None:
    """A loaned-in player is active, flagged, and carries their loan terms."""
    _add_gk(loaded_data_manager, signing=_LOAN_IN)
    player = _gk(loaded_data_manager)

    assert _kinds(player) == ["loaned_in"]
    assert player.is_loaned_in
    assert player.is_active_at_club
    assert player.loaned is False
    assert player.current_loan_terms == LoanTerms(length_seasons=1, wage_percentage=60)


def test_loan_in_requires_terms(loaded_data_manager: DataManager) -> None:
    """A loan-in without length and wage percentage is rejected."""
    with pytest.raises(ValueError, match="Invalid loaned in details"):
        _add_gk(loaded_data_manager, signing={"kind": "loaned_in"})


def test_end_loan_in_removes_player_from_squad(
    loaded_data_manager: DataManager,
) -> None:
    """Ending a loan-in means the player has left, but is not recorded as sold."""
    _add_gk(loaded_data_manager, signing=_LOAN_IN)
    loaded_data_manager.end_loan_in_player(_gk(loaded_data_manager).id, "01/06/25")

    player = _gk(loaded_data_manager)
    assert not player.is_active_at_club
    assert not player.is_loaned_in
    assert player.sold is False
    assert player.departure_kind == "loan_in_ended"
    assert player.date_left is not None


def test_buy_loaned_player_keeps_them_in_squad_and_clears_terms(
    loaded_data_manager: DataManager,
) -> None:
    """Buying a loanee makes them a normal squad player with the same record."""
    _add_gk(loaded_data_manager, signing=_LOAN_IN)
    original_id = _gk(loaded_data_manager).id
    loaded_data_manager.buy_loaned_player(_gk(loaded_data_manager).id, "01/01/25")

    player = _gk(loaded_data_manager)
    assert player.id == original_id
    assert player.is_active_at_club
    assert not player.is_loaned_in
    assert _kinds(player) == ["loaned_in", "loan_bought"]
    # The loan terms stay in the history.
    assert player.movement_history[0].loan_terms is not None


def test_bought_loanee_can_then_be_sold(loaded_data_manager: DataManager) -> None:
    """After a purchase the player is owned, so can be sold like any other."""
    _add_gk(loaded_data_manager, signing=_LOAN_IN)
    loaded_data_manager.buy_loaned_player(_gk(loaded_data_manager).id, "01/01/25")
    loaded_data_manager.sell_player(_gk(loaded_data_manager).id, "01/06/26")
    assert _gk(loaded_data_manager).sold is True


@pytest.mark.parametrize("action", ["sell_player", "loan_out_player"])
def test_loaned_in_player_cannot_be_sold_or_loaned_out(
    loaded_data_manager: DataManager, action: str
) -> None:
    """The club does not own a loanee, so it cannot sell or loan them out."""
    _add_gk(loaded_data_manager, signing=_LOAN_IN)
    player_id = _gk(loaded_data_manager).id
    args = (
        (player_id, "01/01/25", 1, 50)
        if action == "loan_out_player"
        else (player_id, "01/01/25")
    )
    with pytest.raises(ValueError, match="owned"):
        getattr(loaded_data_manager, action)(*args)


@pytest.mark.parametrize("action", ["end_loan_in_player", "buy_loaned_player"])
def test_owned_player_cannot_end_or_buy_a_loan(
    loaded_data_manager: DataManager, action: str
) -> None:
    """End-loan and buy only apply to players currently on loan to the club."""
    _add_gk(loaded_data_manager)
    with pytest.raises(ValueError, match="not currently on loan"):
        getattr(loaded_data_manager, action)(_gk(loaded_data_manager).id, "01/01/25")


def test_departed_loanee_can_come_back_on_a_new_loan(
    loaded_data_manager: DataManager,
) -> None:
    """A departed loanee can return on a new loan under the same record."""
    _add_gk(loaded_data_manager, signing=_LOAN_IN)
    loaded_data_manager.end_loan_in_player(_gk(loaded_data_manager).id, "01/06/25")
    _add_gk(loaded_data_manager, "01/08/25", signing=_LOAN_IN)

    player = _gk(loaded_data_manager)
    assert len(loaded_data_manager.players) == 1
    assert _kinds(player) == ["loaned_in", "loan_in_ended", "loaned_in"]
    assert player.is_loaned_in


# ---------------------------------------------------------------------------
# Identity: players are told apart by id, not by name
# ---------------------------------------------------------------------------


def _add_twin(dm: DataManager, in_game_date: str = "01/08/24") -> int:
    """Add a second, different player who shares the goalkeeper's name (older)."""
    return dm.add_or_update_player(
        player_ui_data={**_gk_payload(in_game_date), "age": 31},
        position="GK",
        in_game_date=in_game_date,
        is_gk=True,
        player_id=None,
    )


def test_a_new_player_may_share_an_existing_players_name(
    loaded_data_manager: DataManager,
) -> None:
    """Saving without an id creates a second record, even when the name is taken."""
    first = _add_gk(loaded_data_manager)
    second = _add_twin(loaded_data_manager)

    assert first != second
    assert len(loaded_data_manager.players) == 2
    assert [p.id for p in loaded_data_manager.find_players_by_name(GK_NAME)] == [
        first,
        second,
    ]


def test_updating_by_id_changes_only_that_twin(
    loaded_data_manager: DataManager,
) -> None:
    """An attribute update names its player by id, so the other twin is untouched."""
    first = _add_gk(loaded_data_manager)
    second = _add_twin(loaded_data_manager)

    loaded_data_manager.add_or_update_player(
        player_ui_data=_gk_payload("01/09/24"),
        position="GK",
        in_game_date="01/09/24",
        is_gk=True,
        player_id=second,
    )

    assert len(loaded_data_manager.find_player_by_id(first).attribute_history) == 1  # type: ignore[union-attr]
    assert len(loaded_data_manager.find_player_by_id(second).attribute_history) == 2  # type: ignore[union-attr]


def test_updating_an_unknown_player_id_raises(
    loaded_data_manager: DataManager,
) -> None:
    """An id that names nobody is an error, not a silent new player."""
    with pytest.raises(ValueError, match="not found"):
        loaded_data_manager.add_or_update_player(
            player_ui_data=_gk_payload("01/08/24"),
            position="GK",
            in_game_date="01/08/24",
            is_gk=True,
            player_id=999,
        )
    assert loaded_data_manager.players == []


def test_transfers_and_records_hit_only_the_chosen_twin(
    loaded_data_manager: DataManager,
) -> None:
    """Selling, loaning and logging records for one twin leave the other alone."""
    first = _add_gk(loaded_data_manager)
    second = _add_twin(loaded_data_manager)

    loaded_data_manager.sell_player(first, "15/08/24")
    loaded_data_manager.loan_out_player(second, "16/08/24", 1, 50)
    loaded_data_manager.add_injury_record(
        second,
        {
            "in_game_date": "17/08/24",
            "injury_detail": "Hamstring",
            "time_out": 2,
            "time_out_unit": "Weeks",
        },
    )

    sold_twin = loaded_data_manager.find_player_by_id(first)
    loaned_twin = loaded_data_manager.find_player_by_id(second)
    assert sold_twin is not None
    assert loaned_twin is not None
    assert sold_twin.sold is True
    assert sold_twin.injury_history == []
    assert loaned_twin.loaned is True
    assert loaned_twin.is_active_at_club is True
    assert len(loaned_twin.injury_history) == 1


def test_re_signing_a_departed_twin_leaves_the_active_twin_alone(
    loaded_data_manager: DataManager,
) -> None:
    """Re-signing by id reactivates that record and does not touch the other."""
    first = _add_gk(loaded_data_manager)
    second = _add_twin(loaded_data_manager)
    loaded_data_manager.sell_player(first, "15/08/24")

    loaded_data_manager.add_or_update_player(
        player_ui_data=_gk_payload("01/08/26"),
        position="GK",
        in_game_date="01/08/26",
        is_gk=True,
        signing={"kind": "signed"},
        player_id=first,
    )

    assert _kinds(loaded_data_manager.find_player_by_id(first)) == [  # type: ignore[arg-type]
        "signed",
        "sold",
        "signed",
    ]
    assert _kinds(loaded_data_manager.find_player_by_id(second)) == ["signed"]  # type: ignore[arg-type]


def test_an_expired_loan_is_not_settled_for_the_player_the_update_is_about(
    loaded_data_manager: DataManager,
) -> None:
    """Loan settling skips by id: the twin being updated is spared, the other ends."""
    first = _add_gk(loaded_data_manager)
    second = _add_twin(loaded_data_manager)
    loaded_data_manager.loan_out_player(first, "10/08/24", 0.5, 50)
    loaded_data_manager.loan_out_player(second, "10/08/24", 0.5, 50)

    # A late update for `second` ends the expired loan of `first` only.
    loaded_data_manager.add_or_update_player(
        player_ui_data=_gk_payload("01/03/25"),
        position="GK",
        in_game_date="01/03/25",
        is_gk=True,
        player_id=second,
    )

    assert loaded_data_manager.find_player_by_id(first).loaned is False  # type: ignore[union-attr]
    assert loaded_data_manager.find_player_by_id(second).loaned is True  # type: ignore[union-attr]


def test_a_new_player_identical_in_every_detail_is_refused(
    loaded_data_manager: DataManager,
) -> None:
    """Same name, position, age and nationality cannot be added as a new player."""
    _add_gk(loaded_data_manager)

    with pytest.raises(ValueError, match="Change at least one of those details"):
        _add_twin_with(loaded_data_manager, age=23)

    assert len(loaded_data_manager.players) == 1


def _add_twin_with(dm: DataManager, **changes: Any) -> int:
    """Try to add a new goalkeeper named like the first, with some details changed."""
    payload = {**_gk_payload("01/08/24"), **changes}
    return dm.add_or_update_player(
        player_ui_data=payload,
        position=changes.get("position", "GK"),
        in_game_date="01/08/24",
        is_gk=True,
        player_id=None,
    )


def test_the_duplicate_check_ignores_case_and_spacing(
    loaded_data_manager: DataManager,
) -> None:
    """A re-typed name or nationality in different case is still a duplicate."""
    _add_gk(loaded_data_manager)

    with pytest.raises(ValueError, match="already exists"):
        _add_twin_with(
            loaded_data_manager, name="  giorgi MAMARDASHVILI ", country="georgia "
        )


@pytest.mark.parametrize(
    "changes",
    [{"age": 24}, {"country": "Spain"}, {"name": "Giorgi Mamardashvili Jr"}],
)
def test_changing_any_one_detail_allows_a_different_player(
    loaded_data_manager: DataManager, changes: dict[str, Any]
) -> None:
    """Differing in age, nationality or name makes it a different player."""
    first = _add_gk(loaded_data_manager)

    second = _add_twin_with(loaded_data_manager, **changes)

    assert second != first
    assert len(loaded_data_manager.players) == 2


def test_a_departed_player_still_blocks_an_identical_new_one(
    loaded_data_manager: DataManager,
) -> None:
    """Someone who has left still counts: re-sign them instead of duplicating."""
    first = _add_gk(loaded_data_manager)
    loaded_data_manager.sell_player(first, "15/08/24")

    with pytest.raises(ValueError, match="already exists"):
        _add_twin_with(loaded_data_manager, age=23)


def test_updating_an_existing_player_is_not_treated_as_a_duplicate(
    loaded_data_manager: DataManager,
) -> None:
    """The rule only applies to new players, never to updates by id."""
    first = _add_gk(loaded_data_manager)

    loaded_data_manager.add_or_update_player(
        player_ui_data=_gk_payload("01/09/24"),
        position="GK",
        in_game_date="01/09/24",
        is_gk=True,
        player_id=first,
    )

    assert len(loaded_data_manager.players) == 1
