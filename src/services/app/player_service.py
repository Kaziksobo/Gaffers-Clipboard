"""
PlayerService - controller-facing player workflow operations.

This module defines PlayerService, a thin service layer over DataManager for
creating and updating player records and handling related lifecycle actions
(sales, loans, injuries, and read-only player lookups).

The service performs lightweight context validation before write operations,
delegates persistence and retrieval to DataManager, and wraps backend failures
in domain-specific exceptions so the application layer receives consistent
error semantics.

Responsibilities:
- Validate required player context before mutation operations.
- Delegate player mutations and queries to DataManager.
- Surface consistent error boundaries with IncompleteDataError and DataPersistenceError.
- Provide UI-friendly read models such as filtered player choices (id plus
    display label) and lightweight player bio snapshots.

Players are identified by id throughout; names are display text and need not be
unique.

The service is UI-agnostic and focused on orchestration, validation gates,
and error-boundary behavior for player workflows.
"""

import logging
from collections.abc import Callable
from datetime import datetime

from src.contracts.backend import (
    InjuryDataPayload,
    PlayerAttributePayload,
    PlayerBioDict,
    PlayerChoice,
    PlayerClubStatus,
    PlayerNameMatch,
    PlayerSigningPayload,
    SuspensionDataPayload,
)
from src.data_manager import DataManager
from src.exceptions import DataPersistenceError, IncompleteDataError
from src.schemas import Player, PositionType
from src.utils import (
    find_near_names,
    injury_return_date,
    parse_in_game_date_string,
    played_during_injury,
    safe_int_conversion,
)

logger = logging.getLogger(__name__)


class PlayerService:
    """High-level coordinator for player-related actions and data persistence.

    Provides validation, error handling, and routing between the UI layer and
    the underlying data manager for player records and status changes.

    """

    def __init__(self, data_manager: DataManager) -> None:
        """Initialize the player service with a shared DataManager instance.

        Args:
            data_manager (DataManager): Persistence layer used for player reads
                and writes.
        """
        self._data_manager = data_manager

    def save_player(
        self,
        player_name: str,
        attributes: PlayerAttributePayload,
        position: PositionType | None,
        in_game_date: str,
        is_gk: bool = False,
        signing: PlayerSigningPayload | None = None,
        player_id: int | None = None,
    ) -> int:
        """Persist core player data and attributes for the active career.

        Routes validated UI input to the DataManager to create or update a player
        record, surfacing incomplete data and persistence failures as domain errors.

        Args:
            player_name (str): Display name of the player being created or updated.
            attributes (PlayerAttributePayload): Raw attribute values captured
                from the UI for the player.
            position (PositionType | None): Primary on-pitch position associated
                with the player, if known.
            in_game_date (str): In-game date used to contextualize the saved
                attributes (e.g., season or match date).
            is_gk (bool, optional): Whether the player should be treated as a
                goalkeeper for attribute grouping and filters. Defaults to False.
            signing (PlayerSigningPayload | None, optional): Confirmed re-signing or
                loan-in details. Required to save a player who has left the club.
            player_id (int | None, optional): The existing player to update or
                re-sign. None creates a new player, even if the name is taken.

        Returns:
            int: The id of the saved player.

        Raises:
            IncompleteDataError: If the DataManager detects missing or invalid
                required fields for the player.
            DataPersistenceError: If a lower-level validation or storage error
                occurs while saving the player record.
        """
        try:
            return self._data_manager.add_or_update_player(
                player_ui_data=attributes,
                position=position,
                in_game_date=in_game_date,
                is_gk=is_gk,
                signing=signing,
                player_id=player_id,
            )
        except IncompleteDataError:
            logger.error("Incomplete data provided for player '%s'", player_name)
            raise
        except Exception as e:
            # We catch the generic exception (like a Pydantic ValidationError)
            # and wrap it in our custom DataPersistenceError for the UI to handle.
            logger.error(
                "DataManager failed to save player '%s': %s",
                player_name,
                e,
                exc_info=True,
            )
            raise DataPersistenceError(
                f"Failed to save player data to the database: {e}"
            ) from e

    def describe_repeated_snapshot(
        self,
        player_id: int,
        attributes: PlayerAttributePayload,
        position: PositionType | None,
        in_game_date: str,
        is_gk: bool = False,
    ) -> str | None:
        """Describe the update if saving it would repeat the player's latest one.

        Args:
            player_id (int): Id of the existing player the attributes are for.
            attributes (PlayerAttributePayload): The buffered attribute payload.
            position (PositionType | None): The snapshot's position.
            in_game_date (str): The in-game date of the snapshot.
            is_gk (bool, optional): Whether it is a goalkeeper snapshot.

        Returns:
            str | None: Text such as `Jon Smith on 01/07/31` when the attributes and
            date are identical to the player's latest update; None otherwise.
        """
        if not self._data_manager.is_repeat_attribute_snapshot(
            player_id, attributes, position, in_game_date, is_gk
        ):
            return None
        player = self._data_manager.find_player_by_id(player_id)
        name = player.name.title() if player is not None else "This player"
        try:
            date_text = f"{parse_in_game_date_string(in_game_date):%d/%m/%y}"
        except ValueError:
            date_text = in_game_date
        return f"{name} on {date_text}"

    def injury_return_preview(self, in_game_date: str, time_out: str, unit: str) -> str:
        """Describe when a typed injury is stated to end, for the form's preview.

        Args:
            in_game_date (str): The injury date as typed.
            time_out (str): The time out as typed.
            unit (str): `Days`, `Weeks` or `Months`.

        Returns:
            str: `Back around dd/mm/yy`, or an empty string while any of the three
            is blank or unreadable.
        """
        amount = safe_int_conversion(time_out)
        if not in_game_date.strip() or amount is None or amount <= 0:
            return ""
        try:
            start = parse_in_game_date_string(in_game_date.strip())
        except ValueError:
            return ""
        end = injury_return_date(start, amount, unit)
        return "" if end is None else f"Back around {end:%d/%m/%y}"

    def injury_played_through_warning(
        self, player_id: int, in_game_date: str, time_out: str, unit: str
    ) -> str | None:
        """Say whether a typed injury contradicts matches the player has played.

        A player who appears in a match well inside the stated time out (before 60%
        of it) means the date or the length was probably typed wrongly, for example
        the wrong year.

        Args:
            player_id (int): The injured player's id.
            in_game_date (str): The injury date as typed.
            time_out (str): The time out as typed.
            unit (str): `Days`, `Weeks` or `Months`.

        Returns:
            str | None: A sentence naming the first such match, or None.
        """
        amount = safe_int_conversion(time_out)
        if amount is None or amount <= 0:
            return None
        try:
            start = parse_in_game_date_string(in_game_date.strip())
        except ValueError:
            return None
        for played_on in self._data_manager.get_player_appearance_dates(player_id):
            if played_during_injury(start, amount, unit, played_on):
                days = (played_on.date() - start.date()).days
                return (
                    f"This player played a match on {played_on:%d/%m/%y}, only "
                    f"{days} day{'s' if days != 1 else ''} after an injury of "
                    f"{amount} {unit.lower()} from {start:%d/%m/%y}. Check the "
                    "date and the length."
                )
        return None

    def get_last_appearance_date(self, player_id: int) -> datetime | None:
        """Return the in-game date of the player's latest saved match, or None.

        Args:
            player_id (int): The player's id.

        Returns:
            datetime | None: The date of the last match they appeared in.
        """
        dates = self._data_manager.get_player_appearance_dates(player_id)
        return dates[-1] if dates else None

    def add_injury_record(
        self,
        player_id: int,
        injury_data: InjuryDataPayload,
    ) -> None:
        """Create and persist an injury record for a specific player.

        Validates required context, forwards the injury payload to the DataManager,
        and wraps common backend validation failures into a persistence error.

        Args:
            player_id (int): Id of the player for whom the injury is being recorded.
            injury_data (InjuryDataPayload): Dictionary of injury details captured from
                the UI, including type, dates, and expected return.

        Raises:
            IncompleteDataError: If injury_data is empty.
            DataPersistenceError: If the backend fails to validate or save the
                injury record, including incorrect date formatting.
        """
        # Validate critical context before hitting the DataManager
        if not injury_data:
            logger.error(
                "Injury save aborted: No data provided for player %s.", player_id
            )
            raise IncompleteDataError(
                "Cannot save injury: Injury data fields are empty."
            )

        logger.info("Initiating injury record save for player %s", player_id)

        # Cross the Pydantic Boundary
        try:
            self._data_manager.add_injury_record(player_id, injury_data)
        except Exception as e:
            logger.error(
                "Failed to persist injury data for player %s: %s",
                player_id,
                e,
                exc_info=True,
            )
            raise DataPersistenceError(f"Failed to save injury data: {e}") from e

    def add_suspension_record(
        self,
        player_id: int,
        suspension_data: SuspensionDataPayload,
    ) -> None:
        """Create and persist a suspension record for a specific player.

        Validates required context, forwards the suspension payload to the
        DataManager, and wraps common backend validation failures into a
        persistence error.

        Args:
            player_id (int): Id of the player for whom the suspension is
                being recorded.
            suspension_data (SuspensionDataPayload): Dictionary of suspension
                details captured from the UI, including reason and matches out.

        Raises:
            IncompleteDataError: If suspension_data is empty.
            DataPersistenceError: If the backend fails to validate or save the
                suspension record, including incorrect date formatting.
        """
        # Validate critical context before hitting the DataManager
        if not suspension_data:
            logger.error(
                "Suspension save aborted: No data provided for player %s.", player_id
            )
            raise IncompleteDataError(
                "Cannot save suspension: Suspension data fields are empty."
            )

        logger.info("Initiating suspension record save for player %s", player_id)

        # Cross the Pydantic Boundary
        try:
            self._data_manager.add_suspension_record(player_id, suspension_data)
        except Exception as e:
            logger.error(
                "Failed to persist suspension data for player %s: %s",
                player_id,
                e,
                exc_info=True,
            )
            raise DataPersistenceError(f"Failed to save suspension data: {e}") from e

    def sell_player(self, player_id: int, in_game_date: str) -> None:
        """Record the sale of a player on a specific in-game date.

        Args:
            player_id (int): Id of the player concerned.
            in_game_date (str): In-game date when the sale occurs.

        Raises:
            IncompleteDataError: If the in-game date is missing/blank.
            DataPersistenceError: If DataManager fails to record the sale.
        """
        self._route_movement(
            "sell player", self._data_manager.sell_player, player_id, in_game_date
        )

    def retire_player(self, player_id: int, in_game_date: str) -> None:
        """Record a player retiring on a specific in-game date.

        Args:
            player_id (int): Id of the player concerned.
            in_game_date (str): In-game date of the retirement.

        Raises:
            IncompleteDataError: If the in-game date is missing/blank.
            DataPersistenceError: If DataManager fails to record the retirement.
        """
        self._route_movement(
            "retire player",
            self._data_manager.retire_player,
            player_id,
            in_game_date,
        )

    def loan_out_player(
        self,
        player_id: int,
        in_game_date: str,
        length_seasons: float,
        wage_percentage: int,
    ) -> None:
        """Record a player being loaned out on a specific in-game date.

        Args:
            player_id (int): Id of the player concerned.
            in_game_date (str): In-game date when the loan begins.
            length_seasons (float): Agreed loan length: 0.5, 1 or 2 seasons.
            wage_percentage (int): Share (0-100) of the wage the other club pays.

        Raises:
            IncompleteDataError: If the in-game date is missing/blank.
            DataPersistenceError: If the DataManager cannot record the loan.
        """
        self._route_movement(
            "loan out player",
            lambda pid, date: self._data_manager.loan_out_player(
                pid, date, length_seasons, wage_percentage
            ),
            player_id,
            in_game_date,
        )

    def return_loan_player(self, player_id: int, in_game_date: str) -> None:
        """Record a loaned-out player returning on a specific in-game date.

        Args:
            player_id (int): Id of the player concerned.
            in_game_date (str): In-game date when the player returns.

        Raises:
            IncompleteDataError: If the in-game date is missing/blank.
            DataPersistenceError: If the DataManager cannot record the return.
        """
        self._route_movement(
            "return player from loan",
            self._data_manager.return_loan_player,
            player_id,
            in_game_date,
        )

    def end_loan_in_player(self, player_id: int, in_game_date: str) -> None:
        """Record a loan-in ending, with the player going back to their club.

        Args:
            player_id (int): Id of the player concerned.
            in_game_date (str): In-game date when the loan ends.

        Raises:
            IncompleteDataError: If the in-game date is missing/blank.
            DataPersistenceError: If the DataManager cannot record the end of loan.
        """
        self._route_movement(
            "end player's loan",
            self._data_manager.end_loan_in_player,
            player_id,
            in_game_date,
        )

    def buy_loaned_player(self, player_id: int, in_game_date: str) -> None:
        """Record the permanent purchase of a player currently on loan to the club.

        Args:
            player_id (int): Id of the loaned-in player being bought.
            in_game_date (str): In-game date of the purchase.

        Raises:
            IncompleteDataError: If the in-game date is missing/blank.
            DataPersistenceError: If the DataManager cannot record the purchase.
        """
        self._route_movement(
            "buy loaned player",
            self._data_manager.buy_loaned_player,
            player_id,
            in_game_date,
        )

    def _route_movement(
        self,
        action: str,
        record: Callable[[int, str], None],
        player_id: int,
        in_game_date: str,
    ) -> None:
        """Validate context, run a DataManager movement call and wrap failures."""
        if not in_game_date or not in_game_date.strip():
            logger.error("%s action aborted: No in-game date provided.", action)
            raise IncompleteDataError(f"Cannot {action}: In-game date is required.")

        logger.info("Routing request to %s: player %s", action, player_id)
        try:
            record(player_id, in_game_date)
        except Exception as e:
            logger.error(
                "Failed to %s player %s: %s", action, player_id, e, exc_info=True
            )
            raise DataPersistenceError(f"Failed to {action}: {e}") from e

    def get_club_status(self, player_id: int) -> PlayerClubStatus | None:
        """Describe where a player stands with the club.

        Used to choose which transfer actions to offer for the selected player,
        and to prompt before re-signing a player who has left. Unknown ids
        return None.

        Args:
            player_id (int): Id of the player to look up.

        Returns:
            PlayerClubStatus | None: Status, scheduled loan end and departure date.
        """
        self._data_manager.refresh_players()
        player = self._data_manager.find_player_by_id(player_id)
        if player is None:
            return None
        return {
            "status": player.club_status,
            "loan_end_date": player.scheduled_loan_end,
            "left_on": self._left_on(player),
        }

    @staticmethod
    def _left_on(player: Player) -> datetime | None:
        """Return the in-game date a departed player left, or None if still here."""
        status = player.club_status
        if status == "sold":
            return player.date_sold
        return player.date_left if status in ("loan_in_ended", "retired") else None

    def check_early_loan_end(
        self, player_id: int, in_game_date: str
    ) -> datetime | None:
        """Return the scheduled loan end when ending the loan on a date is early.

        Args:
            player_id (int): Id of the player whose loan would end.
            in_game_date (str): In-game date the loan would end, UI or ISO format.

        Returns:
            datetime | None: The scheduled end if `in_game_date` is before it;
            None if it is on or after it, the end is unknown, or the player or
            date cannot be resolved.
        """
        player = self._data_manager.find_player_by_id(player_id)
        if player is None:
            return None
        scheduled_end = player.scheduled_loan_end
        if scheduled_end is None:
            return None
        try:
            end_date = parse_in_game_date_string(in_game_date)
        except ValueError:
            return None
        return scheduled_end if end_date < scheduled_end else None

    def get_all_player_choices(
        self,
        only_outfield: bool = False,
        only_gk: bool = False,
        remove_on_loan: bool = False,
    ) -> list[PlayerChoice]:
        """Return a filtered, surname-sorted list of active players to choose from.

        Syncs in-memory players with storage, applies loan and positional filters,
        and produces a UI-ready list of ids and display labels. A label is the
        title-cased name, with position and age added only when several listed
        players share that name (and the id as a last resort).

        Args:
            only_outfield (bool, optional): If True, include only non-goalkeepers
                in the returned list. Defaults to False.
            only_gk (bool, optional): If True, include only goalkeepers in the
                returned list. Defaults to False.
            remove_on_loan (bool, optional): If True, exclude players who are
                currently on loan. Defaults to False.

        Returns:
            list[PlayerChoice]: Choices sorted by surname. Returns an empty list
                when no players match the filters. Blank names are handled safely
                by sorting them with an empty surname key.
        """
        # Ensure memory is synced with disk before building the list
        self._data_manager.refresh_players()

        if not self._data_manager.players:
            return []

        # Filter out players who have left the club (sold, retired, loan ended)
        active_players = [
            player
            for player in self._data_manager.players
            if player.is_active_at_club and not (remove_on_loan and player.loaned)
        ]

        # Make sure only_outfield and only_gk can't both be true
        if only_outfield and only_gk:
            logger.warning(
                "Both only_outfield and only_gk are True. Defaulting to no filter."
            )
            only_outfield = False
            only_gk = False

        # Apply positional filters using the Player model's `is_goalkeeper` property
        if only_outfield:
            active_players = [
                player for player in active_players if not player.is_goalkeeper
            ]
        elif only_gk:
            active_players = [
                player for player in active_players if player.is_goalkeeper
            ]

        labels = self._player_labels(active_players)

        def _surname_sort_key(player: Player) -> tuple[str, str, int]:
            parts = player.name.split()
            surname = parts[-1] if parts else ""
            return surname.casefold(), player.name.casefold(), player.id

        return [
            {"id": player.id, "label": labels[player.id]}
            for player in sorted(active_players, key=_surname_sort_key)
        ]

    @staticmethod
    def _player_labels(players: list[Player]) -> dict[int, str]:
        """Return a display label per player id.

        A name held by one player is shown as the title-cased name. Players who
        share a name are told apart by position: `Name (POS)`. Among those who
        also share a position, by age: `Name (age)`. Among those who also share an
        age, by nationality: `Name (Nationality)`. Players who match on all of
        that keep the plain name: the id is never shown.
        """
        by_name: dict[str, list[Player]] = {}
        for player in players:
            by_name.setdefault(player.name.strip().casefold(), []).append(player)

        labels: dict[int, str] = {}
        for group in by_name.values():
            for player in group:
                name = player.name.title()
                detail = PlayerService._discriminator(player, group)
                labels[player.id] = f"{name} ({detail})" if detail else name
        return labels

    @staticmethod
    def _discriminator(player: Player, same_name: list[Player]) -> str | None:
        """Return the first detail that sets a player apart from others of a name.

        Tries position, then age (among those sharing a position), then
        nationality (among those sharing position and age). Returns None for a
        player who is alone with their name, or who matches every other detail.
        """
        if len(same_name) == 1:
            return None
        first_position = player.positions[0] if player.positions else "?"
        rivals = same_name
        for value, of in (
            (first_position, lambda p: p.positions[0] if p.positions else "?"),
            (player.age, lambda p: p.age),
            (player.nationality, lambda p: p.nationality),
        ):
            rivals = [p for p in rivals if of(p) == value]
            if len(rivals) == 1:
                return str(value)
        return None

    def find_identical_player(
        self, name: str, position: str | None, age: int | None, nationality: str | None
    ) -> PlayerNameMatch | None:
        """Return the existing player who duplicates the given details, if any.

        Used before adding a different player with a name that already exists:
        a player who matches on name, position, age and nationality could not be
        told apart from the new one, so adding them is refused.

        Args:
            name (str): The typed player name.
            position (str | None): The player's position.
            age (int | None): The player's age.
            nationality (str | None): The player's nationality.

        Returns:
            PlayerNameMatch | None: The duplicated player (with status), or None.
        """
        self._data_manager.refresh_players()
        twin = self._data_manager.find_identical_player(
            name, position, age, nationality
        )
        if twin is None:
            return None
        return {
            "id": twin.id,
            "label": twin.name.title(),
            "status": twin.club_status,
            "left_on": self._left_on(twin),
        }

    def find_players_named(self, name: str) -> list[PlayerNameMatch]:
        """Return the existing players, current or departed, who have this name.

        Used by the add-player flow: a typed name that matches someone already in
        the career needs the user to say whether this is an update, a re-signing
        or a different player. Matching ignores case and surrounding spaces.

        Args:
            name (str): The typed player name.

        Returns:
            list[PlayerNameMatch]: Each match with a disambiguating label, its
            current status and (for departed players) the date they left. Empty
            when nobody has this name.
        """
        self._data_manager.refresh_players()
        return self._name_matches(self._data_manager.find_players_by_name(name))

    def find_similar_players(self, name: str) -> list[PlayerNameMatch]:
        """Return existing players whose names nearly match a typed name.

        Used by the add-player flow when nobody has exactly the typed name: a
        spelling variant ("Mbappe" for "Mbappé") or a typo ("Jon Smith" for "John
        Smith") may be the same player, and saving it would create a second record
        with an empty history. Departed players are included.

        Args:
            name (str): The typed player name.

        Returns:
            list[PlayerNameMatch]: The near matches, most similar first, each with a
            disambiguating label and current status. Empty when nothing is close.
        """
        self._data_manager.refresh_players()
        players = self._data_manager.players
        near = find_near_names(name, {player.name for player in players})
        rank = {near_name: index for index, near_name in enumerate(near)}
        matches = sorted(
            (player for player in players if player.name in rank),
            key=lambda player: (rank[player.name], player.id),
        )
        return self._name_matches(matches)

    def _name_matches(self, matches: list[Player]) -> list[PlayerNameMatch]:
        """Describe players for a "this name already exists" prompt."""
        labels = self._player_labels(matches)
        return [
            {
                "id": player.id,
                "label": labels[player.id],
                "status": player.club_status,
                "left_on": self._left_on(player),
            }
            for player in matches
        ]

    def get_player_bio(self, player_id: int) -> PlayerBioDict | None:
        """Return a lightweight bio snapshot for a single player by id.

        Looks up the player in the DataManager and, if found, exposes key bio
        fields in a UI-friendly dictionary shape.

        Args:
            player_id (int): Id of the player whose bio information is requested.

        Returns:
            PlayerBioDict | None: Dictionary containing id, age, height, weight,
            country, and positions for the player, or None if not found.
        """
        player = self._data_manager.find_player_by_id(player_id)
        if player is None:
            return None
        return {
            "id": player.id,
            "name": player.name,
            "age": player.age,
            "height": player.height,
            "weight": player.weight,
            "country": player.nationality,
            "positions": player.positions,
        }

    def get_last_attribute_update_date(self, player_id: int) -> datetime | None:
        # sourcery skip: class-extract-method
        """Return the in-game date of the player's most recent attribute snapshot.

        Used to sense-check a newly entered in-game date for an attribute
        update against the player's own history.

        Args:
            player_id (int): Id of the player to look up.

        Returns:
            datetime | None: The in-game date of the player's most recent
            attribute snapshot, or None if the player doesn't exist or has no
            attribute history yet.
        """
        player = self._data_manager.find_player_by_id(player_id)
        if player is None or player.current_attributes is None:
            return None
        return player.current_attributes.in_game_date

    def get_injury_date_floor(self, player_id: int) -> datetime | None:
        """Return the earliest plausible in-game date for a new injury record.

        Prefers the player's most recent previous injury date, since they
        can't be injured again before their last injury. Falls back to their
        earliest attribute snapshot date if they have no injury history yet,
        since a player can't be injured before they existed in the save.

        Args:
            player_id (int): Id of the player to look up.

        Returns:
            datetime | None: The floor in-game date, or None if the player
            doesn't exist or has neither injury nor attribute history yet.
        """
        player = self._data_manager.find_player_by_id(player_id)
        if player is None:
            return None
        if player.most_recent_injury is not None:
            return player.most_recent_injury.in_game_date
        if player.first_attribute_snapshot is not None:
            return player.first_attribute_snapshot.in_game_date
        return None

    def get_suspension_date_floor(self, player_id: int) -> datetime | None:
        """Return the earliest plausible in-game date for a new suspension record.

        Prefers the player's most recent previous suspension date, since they
        can't be suspended again before their last suspension. Falls back to
        their earliest attribute snapshot date if they have no suspension
        history yet, since a player can't be suspended before they existed in
        the save.

        Args:
            player_id (int): Id of the player to look up.

        Returns:
            datetime | None: The floor in-game date, or None if the player
            doesn't exist or has neither suspension nor attribute history yet.
        """
        player = self._data_manager.find_player_by_id(player_id)
        if player is None:
            return None
        if player.most_recent_suspension is not None:
            return player.most_recent_suspension.in_game_date
        if player.first_attribute_snapshot is not None:
            return player.first_attribute_snapshot.in_game_date
        return None
