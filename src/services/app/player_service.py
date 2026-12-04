"""
PlayerService - controller-facing player workflow operations.

This module defines PlayerService, a thin service layer over DataManager for
creating and updating player records and handling related lifecycle actions
(financial updates, sales, loans, injuries, and read-only player lookups).

The service performs lightweight context validation before write operations,
delegates persistence and retrieval to DataManager, and wraps backend failures
in domain-specific exceptions so the application layer receives consistent
error semantics.

Responsibilities:
- Validate required player context before mutation operations.
- Delegate player mutations and queries to DataManager.
- Surface consistent error boundaries with IncompleteDataError and DataPersistenceError.
- Provide UI-friendly read models such as filtered name lists and
    lightweight player bio snapshots.

The service is UI-agnostic and focused on orchestration, validation gates,
and error-boundary behavior for player workflows.
"""

import logging
from collections.abc import Callable
from datetime import datetime

from src.contracts.backend import (
    FinancialDataPayload,
    InjuryDataPayload,
    PlayerAttributePayload,
    PlayerBioDict,
    PlayerClubStatus,
    PlayerSigningPayload,
    SuspensionDataPayload,
)
from src.data_manager import DataManager
from src.exceptions import DataPersistenceError, IncompleteDataError
from src.schemas import PositionType
from src.utils import parse_in_game_date_string

logger = logging.getLogger(__name__)


class PlayerService:
    """High-level coordinator for player-related actions and data persistence.

    Provides validation, error handling, and routing between the UI layer and
    the underlying data manager for player records, contracts, and status changes.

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
    ) -> None:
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

        Raises:
            IncompleteDataError: If the DataManager detects missing or invalid
                required fields for the player.
            DataPersistenceError: If a lower-level validation or storage error
                occurs while saving the player record.
        """
        try:
            self._data_manager.add_or_update_player(
                player_ui_data=attributes,
                position=position,
                in_game_date=in_game_date,
                is_gk=is_gk,
                signing=signing,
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

    def save_financial_data(
        self,
        player_name: str,
        financial_data: FinancialDataPayload,
        in_game_date: str,
    ) -> None:
        """Validate and persist financial details for a specific player.

        Ensures core context fields are present, then delegates financial data
        storage to the DataManager while wrapping backend failures for the UI.

        Args:
            player_name (str): Name of the player whose financial data is being saved.
            financial_data (FinancialDataPayload): Dictionary of financial
                fields captured from the UI (e.g., wage, value, contract
                length).
            in_game_date (str): In-game date associated with this financial snapshot.

        Raises:
            IncompleteDataError: If the player name, financial data, or in-game date
                is missing, blank, or empty.
            DataPersistenceError: If the backend fails to validate or persist the
                financial data payload.
        """
        # Validate critical context before hitting the DataManager
        if not player_name or not player_name.strip():
            logger.error("Financial save aborted: Player name is missing.")
            raise IncompleteDataError("Cannot save: No player selected.")

        if not financial_data:
            logger.error(
                "Financial save aborted: No data provided for %s.",
                player_name,
            )
            raise IncompleteDataError("Cannot save: Financial data fields are empty.")

        if not in_game_date or not in_game_date.strip():
            logger.error("Financial save aborted: In-game date is missing.")
            raise IncompleteDataError("Cannot save: In-game date is required.")

        logger.info("Initiating financial save for player '%s'", player_name)
        try:
            self._data_manager.add_financial_data(
                player_name,
                financial_data,
                in_game_date,
            )
        except Exception as e:
            logger.error(
                "Failed to persist financial data for %s: %s",
                player_name,
                e,
                exc_info=True,
            )
            raise DataPersistenceError(
                f"Backend failed to save financial data: {e}"
            ) from e

    def add_injury_record(
        self,
        player_name: str,
        injury_data: InjuryDataPayload,
    ) -> None:
        """Create and persist an injury record for a specific player.

        Validates required context, forwards the injury payload to the DataManager,
        and wraps common backend validation failures into a persistence error.

        Args:
            player_name (str): Name of the player for whom the injury is being recorded.
            injury_data (InjuryDataPayload): Dictionary of injury details captured from
                the UI, including type, dates, and expected return.

        Raises:
            IncompleteDataError: If player_name is blank or injury_data is empty.
            DataPersistenceError: If the backend fails to validate or save the
                injury record, including incorrect date formatting.
        """
        # Validate critical context before hitting the DataManager
        if not player_name or not player_name.strip():
            logger.error("Injury save aborted: Player name is missing.")
            raise IncompleteDataError("Cannot save injury: No player selected.")

        if not injury_data:
            logger.error("Injury save aborted: No data provided for %s.", player_name)
            raise IncompleteDataError(
                "Cannot save injury: Injury data fields are empty."
            )

        logger.info("Initiating injury record save for player '%s'", player_name)

        # Cross the Pydantic Boundary
        try:
            self._data_manager.add_injury_record(player_name, injury_data)
        except Exception as e:
            logger.error(
                "Failed to persist injury data for %s: %s",
                player_name,
                e,
                exc_info=True,
            )
            raise DataPersistenceError(f"Failed to save injury data: {e}") from e

    def add_suspension_record(
        self,
        player_name: str,
        suspension_data: SuspensionDataPayload,
    ) -> None:
        """Create and persist a suspension record for a specific player.

        Validates required context, forwards the suspension payload to the
        DataManager, and wraps common backend validation failures into a
        persistence error.

        Args:
            player_name (str): Name of the player for whom the suspension is
                being recorded.
            suspension_data (SuspensionDataPayload): Dictionary of suspension
                details captured from the UI, including reason and matches out.

        Raises:
            IncompleteDataError: If player_name is blank or suspension_data is
                empty.
            DataPersistenceError: If the backend fails to validate or save the
                suspension record, including incorrect date formatting.
        """
        # Validate critical context before hitting the DataManager
        if not player_name or not player_name.strip():
            logger.error("Suspension save aborted: Player name is missing.")
            raise IncompleteDataError("Cannot save suspension: No player selected.")

        if not suspension_data:
            logger.error(
                "Suspension save aborted: No data provided for %s.", player_name
            )
            raise IncompleteDataError(
                "Cannot save suspension: Suspension data fields are empty."
            )

        logger.info("Initiating suspension record save for player '%s'", player_name)

        # Cross the Pydantic Boundary
        try:
            self._data_manager.add_suspension_record(player_name, suspension_data)
        except Exception as e:
            logger.error(
                "Failed to persist suspension data for %s: %s",
                player_name,
                e,
                exc_info=True,
            )
            raise DataPersistenceError(f"Failed to save suspension data: {e}") from e

    def sell_player(self, player_name: str, in_game_date: str) -> None:
        """Record the sale of a player on a specific in-game date.

        Args:
            player_name (str): Name of the player being marked as sold.
            in_game_date (str): In-game date when the sale occurs.

        Raises:
            IncompleteDataError: If player name or in-game date is missing/blank.
            DataPersistenceError: If DataManager fails to record the sale.
        """
        self._route_movement(
            "sell player", self._data_manager.sell_player, player_name, in_game_date
        )

    def retire_player(self, player_name: str, in_game_date: str) -> None:
        """Record a player retiring on a specific in-game date.

        Args:
            player_name (str): Name of the player who is retiring.
            in_game_date (str): In-game date of the retirement.

        Raises:
            IncompleteDataError: If player name or in-game date is missing/blank.
            DataPersistenceError: If DataManager fails to record the retirement.
        """
        self._route_movement(
            "retire player",
            self._data_manager.retire_player,
            player_name,
            in_game_date,
        )

    def loan_out_player(
        self,
        player_name: str,
        in_game_date: str,
        length_seasons: float,
        wage_percentage: int,
    ) -> None:
        """Record a player being loaned out on a specific in-game date.

        Args:
            player_name (str): Name of the player being sent out on loan.
            in_game_date (str): In-game date when the loan begins.
            length_seasons (float): Agreed loan length: 0.5, 1 or 2 seasons.
            wage_percentage (int): Share (0-100) of the wage the other club pays.

        Raises:
            IncompleteDataError: If player name or in-game date is missing/blank.
            DataPersistenceError: If the DataManager cannot record the loan.
        """
        self._route_movement(
            "loan out player",
            lambda name, date: self._data_manager.loan_out_player(
                name, date, length_seasons, wage_percentage
            ),
            player_name,
            in_game_date,
        )

    def return_loan_player(self, player_name: str, in_game_date: str) -> None:
        """Record a loaned-out player returning on a specific in-game date.

        Args:
            player_name (str): Name of the player being returned from loan.
            in_game_date (str): In-game date when the player returns.

        Raises:
            IncompleteDataError: If player name or in-game date is missing/blank.
            DataPersistenceError: If the DataManager cannot record the return.
        """
        self._route_movement(
            "return player from loan",
            self._data_manager.return_loan_player,
            player_name,
            in_game_date,
        )

    def end_loan_in_player(self, player_name: str, in_game_date: str) -> None:
        """Record a loan-in ending, with the player going back to their club.

        Args:
            player_name (str): Name of the player whose loan is ending.
            in_game_date (str): In-game date when the loan ends.

        Raises:
            IncompleteDataError: If player name or in-game date is missing/blank.
            DataPersistenceError: If the DataManager cannot record the end of loan.
        """
        self._route_movement(
            "end player's loan",
            self._data_manager.end_loan_in_player,
            player_name,
            in_game_date,
        )

    def buy_loaned_player(self, player_name: str, in_game_date: str) -> None:
        """Record the permanent purchase of a player currently on loan to the club.

        Args:
            player_name (str): Name of the loaned-in player being bought.
            in_game_date (str): In-game date of the purchase.

        Raises:
            IncompleteDataError: If player name or in-game date is missing/blank.
            DataPersistenceError: If the DataManager cannot record the purchase.
        """
        self._route_movement(
            "buy loaned player",
            self._data_manager.buy_loaned_player,
            player_name,
            in_game_date,
        )

    def _route_movement(
        self,
        action: str,
        record: Callable[[str, str], None],
        player_name: str,
        in_game_date: str,
    ) -> None:
        """Validate context, run a DataManager movement call and wrap failures."""
        if not player_name or not player_name.strip():
            logger.error("%s action aborted: No player name provided.", action)
            raise IncompleteDataError(f"Cannot {action}: No player selected.")

        if not in_game_date or not in_game_date.strip():
            logger.error("%s action aborted: No in-game date provided.", action)
            raise IncompleteDataError(f"Cannot {action}: In-game date is required.")

        logger.info("Routing request to %s: %s", action, player_name)
        try:
            record(player_name, in_game_date)
        except Exception as e:
            logger.error("Failed to %s '%s': %s", action, player_name, e, exc_info=True)
            raise DataPersistenceError(f"Failed to {action}: {e}") from e

    def get_club_status(self, name: str) -> PlayerClubStatus | None:
        """Describe where a player stands with the club.

        Used to choose which transfer actions to offer for the selected player,
        and to prompt before re-signing a player who has left. Unknown names
        return None.

        Args:
            name (str): Name of the player to look up.

        Returns:
            PlayerClubStatus | None: Status, scheduled loan end and departure date.
        """
        self._data_manager.refresh_players()
        player = self._data_manager.find_player_by_name(name)
        if player is None:
            return None
        status = player.club_status
        left_on = (
            player.date_sold
            if status == "sold"
            else player.date_left
            if status in ("loan_in_ended", "retired")
            else None
        )
        return {
            "status": status,
            "loan_end_date": player.scheduled_loan_end,
            "left_on": left_on,
        }

    def check_early_loan_end(
        self, player_name: str, in_game_date: str
    ) -> datetime | None:
        """Return the scheduled loan end when ending the loan on a date is early.

        Args:
            player_name (str): Name of the player whose loan would end.
            in_game_date (str): In-game date the loan would end, UI or ISO format.

        Returns:
            datetime | None: The scheduled end if `in_game_date` is before it;
            None if it is on or after it, the end is unknown, or the player or
            date cannot be resolved.
        """
        player = self._data_manager.find_player_by_name(player_name)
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

    def get_all_player_names(
        self,
        only_outfield: bool = False,
        only_gk: bool = False,
        remove_on_loan: bool = False,
    ) -> list[str]:
        """Return a filtered, surname-sorted list of active player names.

        Syncs in-memory players with storage, applies loan and positional filters,
        and produces a UI-ready list of display names.

        Args:
            only_outfield (bool, optional): If True, include only non-goalkeepers
                in the returned list. Defaults to False.
            only_gk (bool, optional): If True, include only goalkeepers in the
                returned list. Defaults to False.
            remove_on_loan (bool, optional): If True, exclude players who are
                currently on loan. Defaults to False.

        Returns:
            list[str]: A list of title-cased player names sorted by surname.
                Returns an empty list when no players match the filters.
                Blank names are handled safely by sorting them with an empty
                surname key.
        """
        # Ensure memory is synced with disk before building the list
        self._data_manager.refresh_players()

        if not self._data_manager.players:
            return []

        # Filter out players who have left the club (sold, or loan ended)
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

        # Extract and sort player names by surname
        if active_players:

            def _surname_sort_key(name: str) -> tuple[str, str]:
                parts = name.split()
                surname = parts[-1] if parts else ""
                return surname.casefold(), name.casefold()

            return sorted(
                [player.name.title() for player in active_players],
                key=_surname_sort_key,
            )
        return []

    def get_player_bio(self, name: str) -> PlayerBioDict | None:
        """Return a lightweight bio snapshot for a single player by name.

        Looks up the player in the DataManager and, if found, exposes key bio
        fields in a UI-friendly dictionary shape.

        Args:
            name (str): Name of the player whose bio information is requested.

        Returns:
            PlayerBioDict | None: Dictionary containing age, height, weight,
            country, and positions for the player, or None if not found.
        """
        player = self._data_manager.find_player_by_name(name)
        if player is None:
            return None
        return {
            "age": player.age,
            "height": player.height,
            "weight": player.weight,
            "country": player.nationality,
            "positions": player.positions,
        }

    def get_last_attribute_update_date(self, name: str) -> datetime | None:
        # sourcery skip: class-extract-method
        """Return the in-game date of the player's most recent attribute snapshot.

        Used to sense-check a newly entered in-game date for an attribute
        update against the player's own history.

        Args:
            name (str): Name of the player to look up.

        Returns:
            datetime | None: The in-game date of the player's most recent
            attribute snapshot, or None if the player doesn't exist or has no
            attribute history yet.
        """
        player = self._data_manager.find_player_by_name(name)
        if player is None or player.current_attributes is None:
            return None
        return player.current_attributes.in_game_date

    def has_financial_data(self, name: str) -> bool:
        """Return whether a player has at least one financial snapshot.

        Args:
            name (str): Name of the player to look up.

        Returns:
            bool: True if the player has financial history; False if they have
            none or do not exist.
        """
        player = self._data_manager.find_player_by_name(name)
        return player is not None and player.current_financials is not None

    def get_last_financial_reference_date(self, name: str) -> datetime | None:
        """Return the best available reference date for a new financial snapshot.

        Prefers the player's most recent financial snapshot date. Falls back to
        their most recent attribute snapshot date if no financial history
        exists yet, since a player can't have financial data before they
        existed in the save.

        Args:
            name (str): Name of the player to look up.

        Returns:
            datetime | None: The reference in-game date, or None if the player
            doesn't exist or has neither financial nor attribute history yet.
        """
        player = self._data_manager.find_player_by_name(name)
        if player is None:
            return None
        if player.current_financials is not None:
            return player.current_financials.in_game_date
        if player.current_attributes is not None:
            return player.current_attributes.in_game_date
        return None

    def get_injury_date_floor(self, name: str) -> datetime | None:
        """Return the earliest plausible in-game date for a new injury record.

        Prefers the player's most recent previous injury date, since they
        can't be injured again before their last injury. Falls back to their
        earliest attribute snapshot date if they have no injury history yet,
        since a player can't be injured before they existed in the save.

        Args:
            name (str): Name of the player to look up.

        Returns:
            datetime | None: The floor in-game date, or None if the player
            doesn't exist or has neither injury nor attribute history yet.
        """
        player = self._data_manager.find_player_by_name(name)
        if player is None:
            return None
        if player.most_recent_injury is not None:
            return player.most_recent_injury.in_game_date
        if player.first_attribute_snapshot is not None:
            return player.first_attribute_snapshot.in_game_date
        return None

    def get_suspension_date_floor(self, name: str) -> datetime | None:
        """Return the earliest plausible in-game date for a new suspension record.

        Prefers the player's most recent previous suspension date, since they
        can't be suspended again before their last suspension. Falls back to
        their earliest attribute snapshot date if they have no suspension
        history yet, since a player can't be suspended before they existed in
        the save.

        Args:
            name (str): Name of the player to look up.

        Returns:
            datetime | None: The floor in-game date, or None if the player
            doesn't exist or has neither suspension nor attribute history yet.
        """
        player = self._data_manager.find_player_by_name(name)
        if player is None:
            return None
        if player.most_recent_suspension is not None:
            return player.most_recent_suspension.in_game_date
        if player.first_attribute_snapshot is not None:
            return player.first_attribute_snapshot.in_game_date
        return None
