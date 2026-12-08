"""Player-focused pure helpers for DataManager orchestration.

This module holds transformation and validation helpers used by DataManager's
player update flow. It intentionally performs no filesystem I/O.
"""

import logging
from datetime import datetime
from typing import cast, get_args

from pydantic import ValidationError

from src.contracts.backend import (
    AttributeSnapshot,
    FinancialDataPayload,
    InjuryDataPayload,
    JsonValue,
    PlayerAttributePayload,
    PlayerCoreFields,
    PlayerSigningPayload,
    SuspensionDataPayload,
)
from src.schemas import (
    FinancialSnapshot,
    GKAttributeSnapshot,
    InjuryRecord,
    MovementKind,
    OutfieldAttributeSnapshot,
    Player,
    PlayerMovement,
    PositionType,
    SuspensionRecord,
)

logger = logging.getLogger(__name__)

_VALID_POSITIONS: frozenset[str] = frozenset(get_args(PositionType))


class PlayerService:
    """Provide pure player-domain helpers for DataManager."""

    # ----------------- Primitive Coercion Helpers -----------------

    @staticmethod
    def normalize_position(position: str | None) -> PositionType | None:
        """Normalize a raw UI position string to its canonical uppercase form.

        Args:
            position (str | None): Raw position text captured from the UI or
                an existing player record.

        Raises:
            ValueError: If a non-empty position is provided but does not match
                any recognized `PositionType` value, case-insensitively.

        Returns:
            PositionType | None: The canonical uppercase position, or None if
                no position was provided.
        """
        cleaned = PlayerService._as_non_empty_str(position)
        if cleaned is None:
            return None

        normalized = cleaned.upper()
        if normalized not in _VALID_POSITIONS:
            valid = ", ".join(sorted(_VALID_POSITIONS))
            raise ValueError(
                f"'{cleaned}' is not a recognized position. Valid positions: {valid}."
            )
        return cast(PositionType, normalized)

    @staticmethod
    def _as_non_empty_str(value: JsonValue) -> str | None:
        """Normalize JSON value to a non-empty stripped string."""
        if not isinstance(value, str):
            return None
        cleaned = value.strip()
        return cleaned or None

    @staticmethod
    def _as_int(value: JsonValue) -> int | None:
        """Normalize JSON value to int when safely coercible."""
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned:
                return None
            try:
                return int(cleaned)
            except ValueError:
                return None
        return None

    # ----------------- Player Add/Update Flow -----------------

    def extract_player_core_fields(
        self,
        player_ui_data: PlayerAttributePayload,
    ) -> PlayerCoreFields:
        """Extract and normalize required top-level player identity/bio fields.

        Raises:
            ValueError: If any required field is missing or empty after normalization.
        """
        player_name = self._as_non_empty_str(player_ui_data.get("name"))
        if player_name is None:
            raise ValueError("Player name is required as a non-empty string.")

        country = self._as_non_empty_str(player_ui_data.get("country"))
        if country is None:
            raise ValueError("Player country is required as a non-empty string.")

        age = self._as_int(player_ui_data.get("age"))
        if age is None:
            raise ValueError("Player age is required as an integer.")

        height = self._as_non_empty_str(player_ui_data.get("height"))
        if height is None:
            raise ValueError("Player height is required as a non-empty string.")

        weight = self._as_int(player_ui_data.get("weight"))
        if weight is None:
            raise ValueError("Player weight is required as an integer.")

        return PlayerCoreFields(
            name=player_name,
            country=country,
            age=age,
            height=height,
            weight=weight,
        )

    @staticmethod
    def find_player_by_id(players: list[Player], player_id: int) -> Player | None:
        """Find a player by id within a provided players list.

        This helper is pure and performs no I/O.
        """
        return next((player for player in players if player.id == player_id), None)

    @staticmethod
    def find_identical_player(
        players: list[Player],
        *,
        name: str,
        position: str | None,
        age: int | None,
        nationality: str | None,
    ) -> Player | None:
        """Find a player who matches on name, position, age and nationality.

        Two players who agree on all four are indistinguishable to the user, so a
        new player may not duplicate one. Name and nationality ignore case and
        surrounding spaces; the position matches any position the existing player
        is listed with. A missing position, age or nationality matches nobody.
        Pure, no I/O.
        """
        if position is None or age is None or not nationality or not name.strip():
            return None
        name_norm = name.strip().casefold()
        nation_norm = nationality.strip().casefold()
        return next(
            (
                player
                for player in players
                if player.name.strip().casefold() == name_norm
                and player.age == age
                and player.nationality.strip().casefold() == nation_norm
                and position in player.positions
            ),
            None,
        )

    @staticmethod
    def find_players_by_name(players: list[Player], name: str) -> list[Player]:
        """Find every player whose name matches (case-insensitive, trimmed).

        Names are not unique, so this returns all matches, in list order. A blank
        name matches nobody. Pure, no I/O.
        """
        if not name or not name.strip():
            return []
        name_norm = name.strip().lower()
        return [
            player for player in players if player.name.strip().lower() == name_norm
        ]

    def build_attribute_snapshot(
        self,
        *,
        player_ui_data: PlayerAttributePayload,
        is_gk: bool,
        in_game_date: str,
        position: PositionType | None,
        player_name: str,
    ) -> AttributeSnapshot:
        """Create a validated attribute snapshot from raw UI payload data.

        This helper extracts attribute fields from the raw UI payload, constructs a
        timestamped snapshot payload, and validates it against the appropriate
        Pydantic model based on the player's position type. It raises detailed
        errors if validation fails, which can be used to inform the user about
        specific issues with the provided data.

        Args:
            player_ui_data (PlayerAttributePayload): Raw attribute data from the UI.
            is_gk (bool): Indicates if the player is a goalkeeper.
            in_game_date (str): The date of the in-game attribute update.
            position (PositionType | None): The player's position.
            player_name (str): The name of the player.

        Raises:
            ValueError: If the attribute payload is invalid.

        Returns:
            AttributeSnapshot: A validated attribute snapshot.
        """
        top_level_keys = {
            "name",
            "age",
            "height",
            "weight",
            "country",
            "in_game_date",
        }
        attributes = {
            k: v for k, v in player_ui_data.items() if k not in top_level_keys
        }

        snapshot_payload: dict[str, JsonValue | datetime] = {
            "datetime": datetime.now(),
            "in_game_date": in_game_date,
            "position_type": "GK" if is_gk else "Outfield",
            **attributes,
        }
        if position is not None:
            snapshot_payload["position"] = position

        try:
            if is_gk:
                return GKAttributeSnapshot.model_validate(snapshot_payload)
            return OutfieldAttributeSnapshot.model_validate(snapshot_payload)
        except ValidationError as e:
            logger.error(
                "Invalid attribute payload for player '%s': %s",
                player_name,
                e,
            )
            raise ValueError(f"Invalid player attributes for '{player_name}'.") from e

    @staticmethod
    def is_repeat_snapshot(
        existing_player: Player, snapshot: AttributeSnapshot
    ) -> bool:
        """Say whether a snapshot repeats the player's latest one exactly.

        True when it has the same in-game date and the same position and attribute
        values as the latest stored snapshot (the entry time is ignored): the same
        screen saved twice. Pure, no I/O.
        """
        latest = existing_player.current_attributes
        if latest is None or latest.in_game_date != snapshot.in_game_date:
            return False
        return latest.model_dump(exclude={"datetime"}) == snapshot.model_dump(
            exclude={"datetime"}
        )

    def update_existing_player(
        self,
        *,
        existing_player: Player,
        attributes_snapshot: AttributeSnapshot,
        core_fields: PlayerCoreFields,
        position: PositionType | None,
    ) -> None:
        """Apply snapshot and optional bio updates to an existing player."""
        logger.info("Updating player: %s", core_fields.name)
        existing_player.attribute_history.append(attributes_snapshot)

        if core_fields.age is not None:
            existing_player.age = core_fields.age
        if core_fields.height is not None:
            existing_player.height = core_fields.height
        if core_fields.weight is not None:
            existing_player.weight = core_fields.weight
        if core_fields.country is not None:
            existing_player.nationality = core_fields.country

        if position is not None and position not in existing_player.positions:
            existing_player.positions.append(position)

    def create_new_player(
        self,
        *,
        player_id: int,
        core_fields: PlayerCoreFields,
        position: PositionType | None,
        attributes_snapshot: AttributeSnapshot,
        initial_movement: PlayerMovement,
    ) -> Player:
        """Create a new Player instance from core fields, pos and an attribute snapshot.

        This helper constructs a new Player model instance using the provided core
        fields, position, and the initial attribute snapshot. It performs validation
        to ensure that all required fields for a new player are present and
        raises detailed errors if any critical information is missing or invalid.
        The new player is initialized with the provided attribute snapshot as the
        first entry in their attribute history, and empty
        financial, injury, and suspension histories.

        Args:
            player_id (int): The unique ID to assign to the new player.
            core_fields (PlayerCoreFields): The core fields for the new player.
            position (PositionType | None): The position of the new player.
            attributes_snapshot (AttributeSnapshot): The initial attribute snapshot
                                                     for the new player.
            initial_movement (PlayerMovement): The signing or loan-in that starts
                                               the player's movement history.

        Raises:
            ValueError: If any critical information for the new player is
                        missing or invalid.
            ValidationError: If the constructed Player model fails validation checks.

        Returns:
            Player: The newly created player instance.
        """
        name = self._as_non_empty_str(core_fields.name)
        country = self._as_non_empty_str(core_fields.country)
        age = self._as_int(core_fields.age)
        height = self._as_non_empty_str(core_fields.height)
        weight = self._as_int(core_fields.weight)
        normalized_position = self.normalize_position(position)

        if (
            name is None
            or country is None
            or age is None
            or height is None
            or weight is None
            or normalized_position is None
        ):
            raise ValueError(
                "New players require name, country, age, height, weight, and position."
            )

        normalised_name = name.strip().title()
        logger.info("Adding new player: %s", normalised_name)
        return Player(
            id=player_id,
            name=normalised_name,
            nationality=country,
            age=age,
            height=height,
            weight=weight,
            positions=[normalized_position],
            attribute_history=[attributes_snapshot],
            financial_history=[],
            injury_history=[],
            suspension_history=[],
            movement_history=[initial_movement],
        )

    # ----------------- Existing Player Guards -----------------

    def require_existing_player(
        self,
        *,
        players: list[Player],
        player_id: int,
        action_description: str,
    ) -> Player:
        """Return an existing player by id or raise a context-rich error.

        Raises:
            ValueError: If the player cannot be found in the provided list.
        """
        existing_player = self.find_player_by_id(players, player_id)
        if existing_player is None:
            message = f"Player {player_id} not found. Cannot {action_description}."
            logger.warning(message)
            raise ValueError(message)

        return existing_player

    # ----------------- Snapshot Builders -----------------

    def create_financial_snapshot(
        self,
        *,
        player_name: str,
        financial_data: FinancialDataPayload,
        in_game_date: str,
    ) -> FinancialSnapshot:
        """Create a validated financial snapshot from raw UI payload data.

        Raises:
            ValueError: If the financial data is invalid or
                        if the in-game date is missing/invalid.
        """
        snapshot_payload = {
            "datetime": datetime.now(),
            "in_game_date": in_game_date,
            **financial_data,
        }

        try:
            return FinancialSnapshot.model_validate(snapshot_payload)
        except ValidationError as e:
            logger.error("Validation failed for financial data: %s", e)
            raise ValueError(
                f"Invalid financial data for player '{player_name}': {e}"
            ) from e

    def create_injury_snapshot(
        self,
        *,
        player_name: str,
        injury_data: InjuryDataPayload,
    ) -> InjuryRecord:
        """Create a validated injury snapshot from raw UI payload data.

        Raises:
            ValueError: If the injury data is invalid.
        """
        snapshot_payload = {
            "datetime": datetime.now(),
            **injury_data,
        }

        try:
            return InjuryRecord.model_validate(snapshot_payload)
        except (ValidationError, ValueError) as e:
            logger.error("Failed to add injury record: %s", e)
            raise ValueError(
                f"Invalid injury data for player '{player_name}': {e}"
            ) from e

    def create_suspension_snapshot(
        self,
        *,
        player_name: str,
        suspension_data: SuspensionDataPayload,
    ) -> SuspensionRecord:
        """Create a validated suspension snapshot from raw UI payload data.

        Raises:
            ValueError: If the suspension data is invalid.
        """
        snapshot_payload = {
            "datetime": datetime.now(),
            **suspension_data,
        }

        try:
            return SuspensionRecord.model_validate(snapshot_payload)
        except (ValidationError, ValueError) as e:
            logger.error("Failed to add suspension record: %s", e)
            raise ValueError(
                f"Invalid suspension data for player '{player_name}': {e}"
            ) from e

    # ----------------- Status Transitions -----------------

    def build_movement(
        self,
        *,
        kind: MovementKind,
        in_game_date: str | None,
        signing: PlayerSigningPayload | None = None,
        loan_length_seasons: float | None = None,
        loan_wage_percentage: int | None = None,
    ) -> PlayerMovement:
        """Build a validated movement record.

        Args:
            kind (MovementKind): The kind of movement.
            in_game_date (str | None): UI-format or ISO in-game date; required.
            signing (PlayerSigningPayload | None): Loan terms input, only used
                for `loaned_in` movements.
            loan_length_seasons (float | None): Length of the loan, required
                for `loaned_out` movements.
            loan_wage_percentage (int | None): Share of the player's wage the
                other club pays, required for `loaned_out` movements.

        Raises:
            ValueError: If the date is missing/invalid or loan terms are invalid.
        """
        if not in_game_date or not in_game_date.strip():
            message = f"An in-game date is required for '{kind}'."
            logger.error(message)
            raise ValueError(message)

        payload: dict[str, object] = {
            "kind": kind,
            "in_game_date": in_game_date,
            "datetime": datetime.now(),
        }
        if kind == "loaned_in":
            if signing is None:
                raise ValueError("Loan length and wage percentage are required.")
            payload["loan_terms"] = {
                "length_seasons": signing.get("loan_length_seasons"),
                "wage_percentage": signing.get("loan_wage_percentage"),
            }
        elif kind == "loaned_out":
            if loan_length_seasons is None or loan_wage_percentage is None:
                raise ValueError(
                    "A loan length and wage percentage are required to loan a "
                    "player out."
                )
            payload["loan_terms"] = {
                "length_seasons": loan_length_seasons,
                "wage_percentage": loan_wage_percentage,
            }

        try:
            return PlayerMovement.model_validate(payload)
        except ValidationError as e:
            logger.error("Invalid '%s' movement: %s", kind, e)
            raise ValueError(f"Invalid {kind.replace('_', ' ')} details: {e}") from e

    def apply_movement(
        self,
        *,
        existing_player: Player,
        movement: PlayerMovement,
    ) -> None:
        """Append a movement to an existing player after checking it makes sense.

        `sold`, `date_sold` and `loaned` follow from the new history.

        Raises:
            ValueError: If the movement is not possible from the player's
                current status (e.g. selling a player who has already left).
        """
        self._require_valid_transition(existing_player, movement.kind)
        self._require_chronological(existing_player, movement)
        existing_player.movement_history = [
            *existing_player.movement_history,
            movement,
        ]

    def find_expired_loans(
        self,
        *,
        players: list[Player],
        as_of: datetime,
        exclude_ids: set[int],
    ) -> list[tuple[Player, PlayerMovement]]:
        """Pick players whose loan has run out, with the movement that ends it.

        A loan has run out when its scheduled end is on or before `as_of`. The
        ending movement is dated at the scheduled end, not at `as_of`, and is
        marked automatic: a loan out is returned, a loan in is ended. Loans with
        no recorded length (recorded before durations existed) are never picked.

        Args:
            players (list[Player]): Players to check.
            as_of (datetime): In-game date of the update that triggered the check.
            exclude_ids (set[int]): Ids of players to skip, e.g. the player the
                triggering update is about.

        Returns:
            list[tuple[Player, PlayerMovement]]: Each expired player and the
            movement to apply to them.
        """
        expired: list[tuple[Player, PlayerMovement]] = []
        for player in players:
            end = player.scheduled_loan_end
            if end is None or end > as_of or player.id in exclude_ids:
                continue
            kind: MovementKind = (
                "loan_in_ended" if player.is_loaned_in else "loan_return"
            )
            expired.append(
                (
                    player,
                    PlayerMovement(
                        kind=kind,
                        in_game_date=end,
                        automatic=True,
                        datetime=datetime.now(),
                    ),
                )
            )
        return expired

    @staticmethod
    def _require_chronological(player: Player, movement: PlayerMovement) -> None:
        """Raise ValueError if a movement is dated before the player's last one.

        Movements without a date (loan-outs recorded before dates existed) are
        ignored when finding the latest.
        """
        if movement.in_game_date is None:
            return
        latest = max(
            (m.in_game_date for m in player.movement_history if m.in_game_date),
            default=None,
        )
        if latest is not None and movement.in_game_date < latest:
            message = (
                f"Cannot record '{movement.kind}' for {player.name} on "
                f"{movement.in_game_date:%d/%m/%y}: it is before their last recorded "
                f"movement ({latest:%d/%m/%y})."
            )
            logger.warning(message)
            raise ValueError(message)

    @staticmethod
    def _require_valid_transition(player: Player, kind: MovementKind) -> None:
        """Raise ValueError if `kind` is not possible for the player's status."""
        at_club = player.is_active_at_club
        rules: dict[MovementKind, tuple[bool, str]] = {
            "sold": (
                at_club and not player.is_loaned_in,
                "only players currently owned by the club can be sold",
            ),
            "retired": (
                at_club and not player.is_loaned_in and not player.loaned,
                "only owned players who are not out on loan can retire",
            ),
            "loaned_out": (
                at_club and not player.is_loaned_in and not player.loaned,
                "only owned players who are not already out on loan can be loaned out",
            ),
            "loan_return": (
                at_club and player.loaned,
                "the player is not currently loaned out",
            ),
            "loan_in_ended": (
                player.is_loaned_in,
                "the player is not currently on loan to the club",
            ),
            "loan_bought": (
                player.is_loaned_in,
                "the player is not currently on loan to the club",
            ),
            "signed": (not at_club, "the player is already at the club"),
            "loaned_in": (not at_club, "the player is already at the club"),
        }
        allowed, reason = rules[kind]
        if not allowed:
            message = f"Cannot record '{kind}' for {player.name}: {reason}."
            logger.warning(message)
            raise ValueError(message)
