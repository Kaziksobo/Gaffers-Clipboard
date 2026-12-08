"""Filesystem-backed persistence layer for career, player, and match data.

This module defines DataManager, the central gateway between application
services and JSON storage on disk. It coordinates career setup, data loading,
validation, and persistence workflows across players, matches, and metadata.

Primary responsibilities:
- Create and initialize career folders and seed default files.
- Load, cache, and refresh players/matches for the active career.
- Normalize and validate UI payloads into Pydantic schema models.
- Use atomic writes for strict player/match mutation workflows.
- Persist bootstrap and metadata updates through standard JSON writes.

Storage layout:
- data/careers_details.json:
    Global registry of known careers and folder names.
- data/<career_folder>/metadata.json:
    Career configuration, manager identity, and competitions.
- data/<career_folder>/players.json:
    Player profiles plus attribute, injury, and financial histories.
- data/<career_folder>/matches.json:
    Match records and linked player performance snapshots.

Validation and safety model:
- Tolerant loaders return safe fallbacks for non-destructive read flows.
- Strict loaders guard player/match mutation paths and raise on malformed data.
- Conversion and schema enforcement are delegated to Pydantic models.
- Atomic writes use temporary files plus replace semantics where fail-closed
    mutation guarantees are required.
- Standard writes remain in use for selected bootstrap/metadata operations.

Together, these rules keep persistence behavior deterministic, auditable, and
resilient across UI workflows and service-layer operations.
"""

import logging
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from src.contracts.analytics import PlayerRatingHistory
from src.contracts.backend import (
    CareerCreationArtifacts,
    CareerMetadataUpdate,
    FinancialDataPayload,
    InjuryDataPayload,
    JsonValue,
    MatchOverviewPayload,
    PlayerAttributePayload,
    PlayerCoreFields,
    PlayerPerformanceBuffer,
    PlayerSigningPayload,
    SupportsId,
    SuspensionDataPayload,
)
from src.schemas import (
    CareerDetail,
    CareerMetadata,
    DifficultyLevel,
    FinancialSnapshot,
    GKAttributeSnapshot,
    InjuryRecord,
    Match,
    MovementKind,
    OutfieldAttributeSnapshot,
    Player,
    PlayerMovement,
    PositionType,
    SuspensionRecord,
)
from src.services import data as data_services
from src.utils import parse_in_game_date_string, same_team_name

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class DataManager:
    """Manage persistent storage for careers, players, matches, and metadata.

    This class provides high-level operations for creating, loading, and updating
    career-related data on disk using JSON files and Pydantic models.
    """

    # --- Lifecycle and Environment ---

    def __init__(self, project_root: Path) -> None:
        """Initialize a new DataManager instance with the project root.

        Derives the data folder from the project root and prepares internal
        paths and caches used to manage careers, players, and matches in JSON
        form.

        Args:
            project_root (Path): Root directory of the project.

        Raises:
            OSError: If the root data directory cannot be created.
        """
        self.project_root: Path = project_root
        self.data_folder: Path = self.project_root / "data"
        self.data_folder.mkdir(parents=True, exist_ok=True)
        self._career_service = data_services.CareerService()
        self._match_service = data_services.MatchService()
        self._player_service = data_services.PlayerService()
        self._json_service = data_services.JsonService()

        self.current_career: str | None = None
        self.careers_details_path: Path = self.data_folder / "careers_details.json"

        # Paths are initialized as None; they are set when a career is selected
        self.players_path: Path | None = None
        self.matches_path: Path | None = None

        # In-memory data caches, initially empty
        self.players: list[Player] = []
        self.matches: list[Match] = []

        # What could not be read when the caches were last loaded from disk
        self._player_problems: list[str] = []
        self._match_problems: list[str] = []

    @property
    def load_problems(self) -> list[str]:
        """Sentences describing saved data that could not be read, if any.

        Filled whenever the player and match caches are loaded or refreshed from
        disk. Rows that cannot be read are left out of the caches (never deleted
        from disk), so without this the user would see a smaller list in silence.
        """
        return [*self._player_problems, *self._match_problems]

    # --- Career Selection and Metadata Workflow ---

    def create_new_career(
        self,
        club_name: str,
        manager_name: str,
        starting_season: str,
        half_length: int,
        difficulty: DifficultyLevel,
        league: str,
    ) -> None:
        """Execute the disk provisioning and state initialization for a new career.

        Creates a dedicated subdirectory within the root data folder and writes
        the foundational JSON structures (`metadata.json`, `players.json`,
        `matches.json`). Appends the new career record to the global
        `careers_details.json` registry.

        Delegates payload mapping and artifact generation to `CareerDataService`,
        and strictly enforces that disk I/O occurs *before* internal pointer state
        (`self.current_career`, paths, cached lists) is mutated.

        Args:
            club_name (str): The chosen club name for directory generation.
            manager_name (str): The chosen manager name.
            starting_season (str): The season string (e.g., "24/25").
            half_length (int): Match half duration in minutes.
            difficulty (DifficultyLevel): Validated difficulty enum.
            league (str): League string used by the service to map default competitions.

        Raises:
            OSError: If permission is denied or the directory
                     structure cannot be created.
            ValidationError: If generated career metadata fails schema validation.
        """
        logger.info("Creating new career: %s (Manager: %s)", club_name, manager_name)

        # Generate ID first to use in folder name. The registry is read strictly: a
        # damaged file must stop the creation, not read as empty and be overwritten
        # (which would hide every other career).
        careers_details: list[CareerDetail] = (
            self._json_service.load_list_strict_or_raise(
                self.careers_details_path, CareerDetail
            )
        )
        career_id: int = self._generate_id(careers_details)

        artifacts: CareerCreationArtifacts = self._career_service.prepare_new_career(
            data_folder=self.data_folder,
            project_root=self.project_root,
            club_name=club_name,
            manager_name=manager_name,
            starting_season=starting_season,
            half_length=half_length,
            difficulty=difficulty,
            league=league,
            career_id=career_id,
            created_at=datetime.now(),
        )

        # Write the career's own files first and register it last: a failure part
        # way leaves an unlisted folder rather than a listed career that is broken.
        # Every write is atomic and raises, so the user is told if one fails.
        artifacts.career_path.mkdir(exist_ok=True)
        self._json_service.save_json_atomic_or_raise(
            artifacts.career_path / "metadata.json", artifacts.metadata
        )
        self._json_service.save_json_atomic_or_raise(artifacts.players_path)
        self._json_service.save_json_atomic_or_raise(artifacts.matches_path)
        careers_details.append(artifacts.new_detail)
        self._json_service.save_json_atomic_or_raise(
            self.careers_details_path, careers_details
        )

        self.current_career: str = artifacts.career_folder_name
        self.players_path: Path = artifacts.players_path
        self.matches_path: Path = artifacts.matches_path
        self.players: list[Player] = []
        self.matches: list[Match] = []

    def get_all_career_names(self) -> list[str]:
        """Retrieve and format all career display names from the central registry.

        Reads the global `careers_details.json` to get the base list of generated
        careers. Delegates collision detection to the `CareerDataService` and performs
        targeted disk reads of specific `metadata.json` files for any directories
        that share a club name. Finally, delegates the string formatting logic back
        to the service to guarantee uniqueness.

        Returns:
            list[str]: A list of unique, formatted career display strings.
        """
        careers_details: list[CareerDetail] = self._json_service.load_json(
            self.careers_details_path, CareerDetail
        )

        duplicate_club_names: set[str] = self._career_service.get_duplicate_club_names(
            careers_details
        )

        # Loading stays in DataManager.
        metadata_by_folder: dict[str, CareerMetadata | None] = (
            self._load_duplicate_career_metadata(
                careers_details,
                duplicate_club_names,
            )
        )

        return self._career_service.build_display_names(
            careers_details=careers_details,
            duplicate_club_names=duplicate_club_names,
            metadata_by_folder=metadata_by_folder,
        )

    def find_matching_career(
        self, club_name: str, starting_season: str
    ) -> CareerMetadata | None:
        """Find an existing career with the same club and starting season.

        Used to warn before a second career is created with the same club and
        season as one the user already has. Club names are compared ignoring case,
        accents and FC/CF. Reads the registry and each career's metadata; never
        writes.

        Args:
            club_name (str): The new career's club.
            starting_season (str): The new career's season, `YY/YY`.

        Returns:
            CareerMetadata | None: The first existing career that matches, or None.
        """
        registry: list[CareerDetail] = self._json_service.load_json(
            self.careers_details_path, CareerDetail
        )
        for detail in registry:
            metadata = self._json_service.load_json(
                self.data_folder / detail.folder_name / "metadata.json",
                CareerMetadata,
                is_list=False,
            )
            if (
                metadata is not None
                and metadata.starting_season == starting_season
                and same_team_name(metadata.club_name, club_name)
            ):
                return metadata
        return None

    def get_career_details(self, career_name: str) -> CareerMetadata | None:
        """Load the metadata model for a specific career using its display string.

        Reads `careers_details.json` and performs selective `metadata.json` disk reads
        to map the provided display string back to its specific physical directory.
        Delegates this resolution logic to the `CareerDataService`. Once the target
        folder is identified, reads and validates the final `metadata.json` file.

        Args:
            career_name (str): The unique formatted string
                               representing the target career.

        Returns:
            CareerMetadata | None: The parsed Pydantic metadata model, or None if the
                mapping fails or the underlying file is missing.
        """
        careers_details: list[CareerDetail] = self._json_service.load_json(
            self.careers_details_path, CareerDetail
        )

        duplicate_club_names: set[str] = self._career_service.get_duplicate_club_names(
            careers_details
        )

        # Loading stays in DataManager.
        metadata_by_folder: dict[str, CareerMetadata | None] = (
            self._load_duplicate_career_metadata(
                careers_details,
                duplicate_club_names,
            )
        )

        selected_career: CareerDetail | None = (
            self._career_service.find_career_by_display_name(
                careers_details=careers_details,
                duplicate_club_names=duplicate_club_names,
                metadata_by_folder=metadata_by_folder,
                selected_name=career_name,
            )
        )
        if selected_career is None:
            logger.warning("Career details not found for name: %s", career_name)
            return None

        if selected_career.club_name in duplicate_club_names:
            # Reuse preloaded metadata for duplicate-name careers.
            metadata: CareerMetadata | None = metadata_by_folder.get(
                selected_career.folder_name
            )
            if metadata is not None:
                return metadata

        # Found match, return full metadata loaded by DataManager.
        meta_path: Path = (
            self.data_folder / selected_career.folder_name / "metadata.json"
        )
        return self._json_service.load_json(meta_path, CareerMetadata, is_list=False)

    def load_career(self, career_name: str) -> bool:
        """Update internal instance state to target a specific career directory.

        Resolves the provided display string to a physical directory structure
        using `get_career_details`. Upon success, it rebinds the internal path
        pointers (`self.current_career`, `self.players_path`, `self.matches_path`)
        and populates the in-memory `Player` and `Match` caches by delegating
        bulk file reads to the `JsonService`. Anything that cannot be read is left
        out of the caches and reported in `load_problems`.

        Args:
            career_name (str): The unique formatted string
                               representing the target career.

        Returns:
            bool: True if the directory was resolved and internal state was successfully
                  mutated. False if the directory mapping failed.
        """
        logger.info("Loading career context: %s", career_name)

        career_metadata: CareerMetadata | None = self.get_career_details(career_name)
        if not career_metadata:
            logger.warning("Career '%s' not found.", career_name)
            return False

        # Set context
        career_folder_name: str = career_metadata.folder_name
        self.current_career: str = career_folder_name
        self.players_path: Path = self.data_folder / career_folder_name / "players.json"
        self.matches_path: Path = self.data_folder / career_folder_name / "matches.json"

        self.refresh_players()
        self.refresh_matches()

        logger.info(
            "Career '%s' loaded successfully. Players: %s, Matches: %s",
            career_name,
            len(self.players),
            len(self.matches),
        )
        return True

    def get_current_career_metadata(self) -> CareerMetadata | None:
        """Read and parse the metadata.json file for the currently active directory.

        Relies on the internal `self.current_career` pointer to construct the
        absolute file path. Delegates the raw disk I/O and strict Pydantic model
        mapping to `JsonService.load_json`.

        Returns:
            CareerMetadata | None: The parsed Pydantic model. Returns None if the
                                   internal state pointer is unset, or if the underlying
                                   JSON file is missing or corrupted on disk.
        """
        if not self.current_career:
            return None

        meta_path: Path = self.data_folder / self.current_career / "metadata.json"
        metadata: CareerMetadata | None = self._json_service.load_json(
            meta_path, CareerMetadata, is_list=False
        )
        if metadata is None:
            logger.warning(
                "Active career metadata missing or invalid for folder: %s",
                self.current_career,
            )
        return metadata

    def add_competition(self, competition: str) -> None:
        """Execute a disk write to append a competition to the active metadata.json.

        Enforces that a career context is active, then reads the current `metadata.json`
        file. Delegates the actual array manipulation and deduplication logic to
        `CareerDataService`. Writes the updated metadata model back to disk if changes
        were applied by the service.

        Args:
            competition (str): The raw competition string to append.

        Raises:
            RuntimeError: If called without an initialized career context, or if the
                          target `metadata.json` file is missing/corrupted.
        """
        if not self.current_career:
            raise RuntimeError("No career loaded")

        meta_path: Path = self.data_folder / self.current_career / "metadata.json"
        metadata: CareerMetadata | None = self._json_service.load_json(
            meta_path, CareerMetadata, is_list=False
        )
        if metadata is None:
            raise RuntimeError("Career metadata missing")

        if self._career_service.add_competition_to_metadata(
            metadata=metadata,
            competition=competition,
        ):
            self._json_service.save_json_atomic_or_raise(meta_path, metadata)

    def remove_competition(self, competition: str) -> None:
        """Execute a disk write to remove a competition from the active metadata.json.

        Forces a cache synchronization via `refresh_matches` to ensure the disk state
        is accurate. Delegates referential integrity checks (ensuring no saved matches
        actively use the competition) and array mutation to `CareerDataService`. Upon
        successful validation, reads and updates the target
        `metadata.json` file on disk.

        Args:
            competition (str): The exact competition string to remove.

        Raises:
            RuntimeError: If called without an initialized career context, or if the
                          target `metadata.json` file is missing/corrupted.
            ValueError: If `CareerDataService` detects that the competition is actively
                        referenced by a saved match, aborting the disk write.
        """
        if not self.current_career:
            raise RuntimeError("No career loaded")

        # Ensure we have latest matches
        self.refresh_matches()
        self._career_service.ensure_competition_not_referenced(
            matches=self.matches,
            competition=competition,
        )

        meta_path: Path = self.data_folder / self.current_career / "metadata.json"
        metadata: CareerMetadata | None = self._json_service.load_json(
            meta_path, CareerMetadata, is_list=False
        )
        if metadata is None:
            raise RuntimeError("Career metadata missing")

        self._career_service.remove_competition_from_metadata(
            metadata=metadata,
            competition=competition,
        )
        self._json_service.save_json_atomic_or_raise(meta_path, metadata)

    def update_career_metadata(self, updates: CareerMetadataUpdate) -> None:
        """Run a targeted disk write to modify fields within the active metadata.json.

        Validates the presence of an active career context and reads the current
        metadata from disk. Delegates the Pydantic field merging and validation to
        `CareerDataService`. Persists the resulting merged model back to the target
        `metadata.json` file.

        Args:
            updates (CareerMetadataUpdate): A validated partial Pydantic model
                                            containing the explicit fields to modify.

        Raises:
            RuntimeError: If called without an initialized career context, or if the
                          target `metadata.json` file is missing/corrupted.
            ValidationError: If the newly merged data fails strict Pydantic
                             schema validation.
        """
        if not self.current_career:
            raise RuntimeError("No career loaded")

        meta_path: Path = self.data_folder / self.current_career / "metadata.json"
        metadata: CareerMetadata | None = self._json_service.load_json(
            meta_path, CareerMetadata, is_list=False
        )
        if metadata is None:
            raise RuntimeError("Career metadata missing")

        new_meta: CareerMetadata = self._career_service.build_updated_metadata(
            metadata=metadata,
            updates=updates,
        )

        self._json_service.save_json_atomic_or_raise(meta_path, new_meta)

    # --- Cache Sync and Read Helpers ---

    def refresh_players(self) -> None:
        """Read players.json from disk to synchronize the internal instance cache.

        Relies on the internal `self.players_path` pointer. Delegates raw disk I/O
        and Pydantic model mapping to `JsonService.load_json`. Rebinds the
        `self.players` attribute with the newly parsed list of models.
        """
        if not self.players_path:
            logger.warning("Attempted to refresh players before loading a career.")
            return

        self.players, problems = self._json_service.load_json_checked(
            self.players_path, Player
        )
        self._player_problems = [
            f"{problem} Saving player changes is refused until this is fixed."
            for problem in problems
        ]

    def refresh_matches(self) -> None:
        """Read matches.json from disk to synchronize the internal instance cache.

        Relies on the internal `self.matches_path` pointer. Delegates raw disk I/O
        and Pydantic model mapping to `JsonService.load_json`. Rebinds the
        `self.matches` attribute with the newly parsed list of models.
        """
        if not self.matches_path:
            logger.warning("Attempted to refresh matches before loading a career.")
            return

        self.matches, problems = self._json_service.load_json_checked(
            self.matches_path, Match
        )
        self._match_problems = [
            f"{problem} New matches can still be saved; the unreadable ones are kept "
            "exactly as they are."
            for problem in problems
        ]

    def get_latest_match_in_game_date(self) -> datetime | None:
        """Trigger a disk sync of matches.json and extract the most recent match date.

        Forces an internal state mutation via `refresh_matches` to guarantee the
        cache perfectly reflects the current disk state. Once synchronized, delegates
        the chronological sorting and parsing logic to
        `MatchDataService.get_latest_in_game_date`.

        Returns:
            datetime | None: The parsed maximum date from the cached match models.
                             Returns None if the career context is unset or if the
                             synchronized JSON file contains no match records.
        """
        if not self.matches_path:
            logger.debug("No matches_path set; cannot determine latest match date.")
            return None

        # Ensure we have the latest view of matches on disk
        self.refresh_matches()
        return self._match_service.get_latest_in_game_date(self.matches)

    def get_player_rating_histories(
        self, player_ids: set[int] | None = None
    ) -> list[PlayerRatingHistory]:
        """Return rated appearance histories for form scoring.

        Args:
            player_ids (set[int] | None): Restrict the output to these player
                                          IDs. Defaults to None (all players).

        Returns:
            list[PlayerRatingHistory]: One history per player, built from the
                                       cached matches and players.
        """
        return self._match_service.build_rated_histories(
            self.matches, self.players, player_ids
        )

    def normalize_team_name(self, name: str) -> str:
        """Canonicalize a team name against the current career's known team names.

        Matches names that differ only by case, whitespace, or an "FC"/"CF"
        affix (e.g. "manchester united fc" -> "Manchester United") against the
        career's own club name and every team name already seen in its match
        history. Names with no close match are returned unchanged.

        Args:
            name (str): The raw, user-entered team name to normalize.

        Returns:
            str: The canonical previously-seen spelling, or `name` unchanged
                 if no match was found.
        """
        career_metadata = self.get_current_career_metadata()
        career_team_name = career_metadata.club_name if career_metadata else None
        return self._match_service.normalize_team_names(
            match_names=[name],
            full_matches_list=self.matches,
            career_team_name=career_team_name,
        )[0]

    def get_known_team_names(self) -> list[str]:
        """Return every team name known to the current career, sorted alphabetically.

        Combines the career's own club name with every distinct
        `home_team_name`/`away_team_name` recorded across its match history.
        Intended as the suggestion source for team-name autocomplete UI.

        Returns:
            list[str]: Sorted, deduplicated team names known to this career.
        """
        career_metadata = self.get_current_career_metadata()
        career_team_name = career_metadata.club_name if career_metadata else None
        return self._match_service.get_known_team_names(
            full_matches_list=self.matches,
            career_team_name=career_team_name,
        )

    def find_player_by_id(self, player_id: int) -> Player | None:
        """Query the synchronized internal instance cache to resolve a player record.

        Acts as a fast in-memory read operation rather than a direct disk access. Relies
        on the `self.players` array being accurately synchronized via prior
        `refresh_players` or mutation calls. Delegates the lookup to
        `PlayerDataService`.

        Args:
            player_id (int): The id of the player to look up in the active cache.

        Returns:
            Player | None: The Pydantic model reference from memory, or None if
                           no such player exists in the current career context.
        """
        return self._player_service.find_player_by_id(self.players, player_id)

    def find_identical_player(
        self, name: str, position: str | None, age: int | None, nationality: str | None
    ) -> Player | None:
        """Return a cached player matching name, position, age and nationality.

        Used to refuse a new player who duplicates an existing one. Reads the
        in-memory cache, not the disk.

        Args:
            name (str): The player name.
            position (str | None): The player's position.
            age (int | None): The player's age.
            nationality (str | None): The player's nationality.

        Returns:
            Player | None: The matching player, or None when there is none (or a
            detail is missing).
        """
        return self._player_service.find_identical_player(
            self.players,
            name=name,
            position=position,
            age=age,
            nationality=nationality,
        )

    def find_players_by_name(self, name: str) -> list[Player]:
        """Return every cached player whose name matches (case-insensitive).

        Names are not unique, so this can return several players, or none. Like
        `find_player_by_id` it reads the in-memory cache, not the disk.

        Args:
            name (str): The name to search for.

        Returns:
            list[Player]: The matching players, in storage order.
        """
        return self._player_service.find_players_by_name(self.players, name)

    def is_repeat_attribute_snapshot(
        self,
        player_id: int,
        player_ui_data: PlayerAttributePayload,
        position: PositionType | None,
        in_game_date: str,
        is_gk: bool = False,
    ) -> bool:
        """Say whether saving these attributes would repeat the player's latest.

        Builds the snapshot the save would create (without saving) and compares it
        with the player's latest stored one, ignoring the entry time. Reads the
        in-memory cache after a refresh; never writes.

        Args:
            player_id (int): The existing player the attributes are for.
            player_ui_data (PlayerAttributePayload): Raw attribute payload.
            position (PositionType | None): The snapshot's position.
            in_game_date (str): The in-game date of the snapshot.
            is_gk (bool, optional): Whether it is a goalkeeper snapshot.

        Returns:
            bool: True when it is identical to the latest snapshot; False when it
            differs, the player is unknown, or the payload cannot be built.
        """
        self.refresh_players()
        player = self.find_player_by_id(player_id)
        if player is None:
            return False
        try:
            snapshot = self._player_service.build_attribute_snapshot(
                player_ui_data=player_ui_data,
                is_gk=is_gk,
                in_game_date=in_game_date,
                position=self._player_service.normalize_position(position),
                player_name=player.name,
            )
        except ValueError:
            return False
        return self._player_service.is_repeat_snapshot(player, snapshot)

    # --- Player Mutation Workflow ---

    def add_or_update_player(
        self,
        player_ui_data: PlayerAttributePayload,
        position: PositionType | None,
        in_game_date: str,
        is_gk: bool = False,
        signing: PlayerSigningPayload | None = None,
        player_id: int | None = None,
    ) -> int:
        """Execute an atomic upsert of a player record to the active players.json file.

        Enforces a strict fail-closed state validation before and after mutation.
        Delegates the Pydantic model construction—either appending a new temporal
        snapshot to an existing player or initializing a new player record—to the
        `PlayerDataService`.

        Writes the mutated list back to disk using a safe atomic operation to prevent
        file corruption, then immediately forces an internal cache re-sync to guarantee
        perfect alignment between disk and memory.

        Args:
            player_ui_data (PlayerAttributePayload): Validated dictionary payload
                                                     containing the raw biographical
                                                     and statistical data.
            position (PositionType | None): The specific position enum
                                            for this snapshot.
            in_game_date (str): The EA FC chronological date of the snapshot.
            is_gk (bool, optional): Boolean flag dictating which Pydantic snapshot
                                    subclass (Outfield vs. Goalkeeper) should be
                                    constructed. Defaults to False.
            signing (PlayerSigningPayload | None, optional): How the player joins
                the club. A new player defaults to a permanent signing. A player
                who has left the club (sold, or loan ended) can only be saved
                again with an explicit signing, which re-signs them under the
                same record. Defaults to None.
            player_id (int | None, optional): The existing player to update or
                re-sign. None always creates a new player, even when another
                player already has the same name. Defaults to None.

        Returns:
            int: The id of the saved (new or updated) player.

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If the current disk state or the resulting mutation fails strict
                        schema validation, if `player_id` names no player, or if a
                        departed player is saved without an explicit signing.
            OSError: If the atomic file replacement fails due to filesystem permissions.
            ValidationError: If new player model construction fails validation.
        """
        # Fail closed: abort if on-disk players cannot be fully validated.
        players_path: Path = self._require_players_path()
        self.players: list[Player] = self._load_players_strict_or_raise()

        position = self._player_service.normalize_position(position)
        core_fields: PlayerCoreFields = self._player_service.extract_player_core_fields(
            player_ui_data
        )
        existing_player: Player | None = (
            None
            if player_id is None
            else self._player_service.require_existing_player(
                players=self.players,
                player_id=player_id,
                action_description="update player",
            )
        )
        if player_id is None:
            twin = self.find_identical_player(
                core_fields.name, position, core_fields.age, core_fields.country
            )
            if twin is not None:
                raise ValueError(
                    f"A player named {twin.name} with the same position, age and "
                    "nationality already exists. Change at least one of those "
                    "details to add a different player."
                )
        self._settle_expired_loans(
            in_game_date, set() if player_id is None else {player_id}
        )
        attributes_snapshot: GKAttributeSnapshot | OutfieldAttributeSnapshot = (
            self._player_service.build_attribute_snapshot(
                player_ui_data=player_ui_data,
                is_gk=is_gk,
                in_game_date=in_game_date,
                position=position,
                player_name=core_fields.name,
            )
        )

        # Validate the signing before touching anything, so a failure leaves the
        # in-memory players untouched.
        signing_kind: MovementKind = signing["kind"] if signing else "signed"
        movement: PlayerMovement = self._player_service.build_movement(
            kind=signing_kind, in_game_date=in_game_date, signing=signing
        )

        if existing_player:
            if existing_player.is_active_at_club:
                if signing is not None:
                    raise ValueError(
                        f"{existing_player.name} is already at the club; "
                        "a signing can only be recorded for a player who has left."
                    )
            elif signing is None:
                raise ValueError(
                    f"{existing_player.name} has left the club. "
                    "Confirm re-signing to add them back."
                )
            else:
                self._player_service.apply_movement(
                    existing_player=existing_player, movement=movement
                )
            self._player_service.update_existing_player(
                existing_player=existing_player,
                attributes_snapshot=attributes_snapshot,
                core_fields=core_fields,
                position=position,
            )
            saved_id: int = existing_player.id
        else:
            saved_id = self._generate_id(self.players)
            self.players.append(
                self._player_service.create_new_player(
                    player_id=saved_id,
                    core_fields=core_fields,
                    position=position,
                    attributes_snapshot=attributes_snapshot,
                    initial_movement=movement,
                )
            )

        self._json_service.save_json_atomic_or_raise(players_path, self.players)
        # Reload players strictly to ensure consistency
        self.players: list[Player] = self._load_players_strict_or_raise()
        return saved_id

    def add_financial_data(
        self, player_id: int, financial_data: FinancialDataPayload, in_game_date: str
    ) -> None:
        """Execute an atomic append of a financial snapshot to a player's record.

        Enforces strict fail-closed state validation before mutation. Validates the
        existence of the target player in the active registry and delegates Pydantic
        snapshot construction to `PlayerDataService`. Appends the resulting model to
        the player's internal financial history array.

        Writes the mutated list to the active `players.json` file using a safe atomic
        operation, then immediately forces an internal cache re-sync to guarantee
        alignment between disk and memory.

        Args:
            player_id (int): The id of the target player.
            financial_data (FinancialDataPayload): Validated dictionary payload
                                                   containing raw wage, value,
                                                   and contract details.
            in_game_date (str): The in-game chronological date of the snapshot.

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If the target player is not found, or if the snapshot data
                        fails strict Pydantic schema validation.
            OSError: If the atomic file replacement fails due to filesystem permissions.
        """
        players_path: Path = self._require_players_path()
        self.players: list[Player] = self._load_players_strict_or_raise()
        existing_player: Player = self._player_service.require_existing_player(
            players=self.players,
            player_id=player_id,
            action_description="add financial data",
        )
        self._settle_expired_loans(in_game_date, {player_id})

        logger.info("Saving financial snapshot for %s", existing_player.name)
        snapshot: FinancialSnapshot = self._player_service.create_financial_snapshot(
            player_name=existing_player.name,
            financial_data=financial_data,
            in_game_date=in_game_date,
        )
        existing_player.financial_history.append(snapshot)

        self._json_service.save_json_atomic_or_raise(players_path, self.players)
        self.players: list[Player] = self._load_players_strict_or_raise()

    def add_injury_record(self, player_id: int, injury_data: InjuryDataPayload) -> None:
        """Execute an atomic append of an injury event to a player's medical history.

        Enforces strict fail-closed state validation prior to mutation. Verifies the
        target player exists in the current registry and delegates Pydantic model
        construction to `PlayerDataService`. Appends the resulting injury model to
        the player's internal injury history array.

        Writes the mutated list to the active `players.json` file using a safe atomic
        operation, followed by an immediate internal cache re-sync to ensure stability.

        Args:
            player_id (int): The id of the target player.
            injury_data (InjuryDataPayload): Validated dictionary payload containing
                                             the injury specifics
                                             (e.g., type, duration).

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If the target player does not exist, or if the injury data
                        fails strict Pydantic schema validation.
            OSError: If the atomic file replacement fails due to filesystem permissions.
        """
        players_path: Path = self._require_players_path()
        self.players: list[Player] = self._load_players_strict_or_raise()
        existing_player: Player = self._player_service.require_existing_player(
            players=self.players,
            player_id=player_id,
            action_description="add injury record",
        )
        self._settle_expired_loans(injury_data.get("in_game_date"), {player_id})

        logger.info("Saving injury record for %s", existing_player.name)
        snapshot: InjuryRecord = self._player_service.create_injury_snapshot(
            player_name=existing_player.name,
            injury_data=injury_data,
        )

        existing_player.injury_history.append(snapshot)

        self._json_service.save_json_atomic_or_raise(players_path, self.players)
        self.players: list[Player] = self._load_players_strict_or_raise()

    def add_suspension_record(
        self, player_id: int, suspension_data: SuspensionDataPayload
    ) -> None:
        """Execute an atomic append of a suspension event to a player's history.

        Enforces strict fail-closed state validation prior to mutation. Verifies the
        target player exists in the current registry and delegates Pydantic model
        construction to `PlayerDataService`. Appends the resulting suspension model to
        the player's internal suspension history array.

        Writes the mutated list to the active `players.json` file using a safe atomic
        operation, followed by an immediate internal cache re-sync to ensure stability.

        Args:
            player_id (int): The id of the target player.
            suspension_data (SuspensionDataPayload): Validated dictionary payload
                                                      containing the suspension
                                                      specifics (e.g., reason,
                                                      matches out).

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If the target player does not exist, or if the suspension
                        data fails strict Pydantic schema validation.
            OSError: If the atomic file replacement fails due to filesystem permissions.
        """
        players_path: Path = self._require_players_path()
        self.players: list[Player] = self._load_players_strict_or_raise()
        existing_player: Player = self._player_service.require_existing_player(
            players=self.players,
            player_id=player_id,
            action_description="add suspension record",
        )
        self._settle_expired_loans(suspension_data.get("in_game_date"), {player_id})

        logger.info("Saving suspension record for %s", existing_player.name)
        snapshot: SuspensionRecord = self._player_service.create_suspension_snapshot(
            player_name=existing_player.name,
            suspension_data=suspension_data,
        )

        existing_player.suspension_history.append(snapshot)

        self._json_service.save_json_atomic_or_raise(players_path, self.players)
        self.players: list[Player] = self._load_players_strict_or_raise()

    def sell_player(self, player_id: int, in_game_date: str) -> None:
        """Record the sale of a player and remove them from the active squad.

        Appends a dated `sold` movement to the player's history. The player's
        record, and all their match data, is kept.

        Args:
            player_id (int): The id of the target player.
            in_game_date (str): The in-game date of the sale.

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If the player does not exist, cannot be sold from their
                        current status, or the date is invalid.
            OSError: If the atomic file replacement fails due to filesystem permissions.
        """
        logger.info("Action: Selling player %s", player_id)
        self._record_movement(player_id, kind="sold", in_game_date=in_game_date)

    def retire_player(self, player_id: int, in_game_date: str) -> None:
        """Record a player retiring and remove them from the active squad.

        Appends a dated `retired` movement to the player's history. The player's
        record, and all their match data, is kept.

        Args:
            player_id (int): The id of the target player.
            in_game_date (str): The in-game date of the retirement.

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If the player does not exist, cannot retire from their
                        current status (e.g. on loan), or the date is invalid.
            OSError: If the atomic file replacement fails due to filesystem permissions.
        """
        logger.info("Action: Retiring player %s", player_id)
        self._record_movement(player_id, kind="retired", in_game_date=in_game_date)

    def loan_out_player(
        self,
        player_id: int,
        in_game_date: str,
        length_seasons: float,
        wage_percentage: int,
    ) -> None:
        """Record a player being loaned out to another club.

        Args:
            player_id (int): The id of the target player.
            in_game_date (str): The in-game date the loan began.
            length_seasons (float): Agreed length of the loan: 0.5, 1 or 2 seasons.
            wage_percentage (int): Share (0-100) of the player's wage the other
                club pays while he is on loan there.

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If the player does not exist, cannot be loaned out from
                        their current status, or the date is invalid.
            OSError: If the atomic file replacement fails due to filesystem permissions.
        """
        logger.info("Action: Loaning out player %s", player_id)
        self._record_movement(
            player_id,
            kind="loaned_out",
            in_game_date=in_game_date,
            loan_length_seasons=length_seasons,
            loan_wage_percentage=wage_percentage,
        )

    def return_loan_player(self, player_id: int, in_game_date: str) -> None:
        """Record a loaned-out player returning to the club.

        Args:
            player_id (int): The id of the target player.
            in_game_date (str): The in-game date the player returned.

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If the player does not exist, is not on loan, or the
                        date is invalid.
            OSError: If the atomic file replacement fails due to filesystem permissions.
        """
        logger.info("Action: Returning player %s from loan", player_id)
        self._record_movement(player_id, kind="loan_return", in_game_date=in_game_date)

    def end_loan_in_player(self, player_id: int, in_game_date: str) -> None:
        """Record a loan-in ending, with the player returning to their parent club.

        Args:
            player_id (int): The id of the target player.
            in_game_date (str): The in-game date the loan ended.

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If the player does not exist, is not on loan to the club,
                        or the date is invalid.
            OSError: If the atomic file replacement fails due to filesystem permissions.
        """
        logger.info("Action: Ending loan-in of player %s", player_id)
        self._record_movement(
            player_id, kind="loan_in_ended", in_game_date=in_game_date
        )

    def buy_loaned_player(self, player_id: int, in_game_date: str) -> None:
        """Record the club permanently buying a player currently on loan to it.

        The player keeps the same record and stays in the squad.

        Args:
            player_id (int): The id of the target player.
            in_game_date (str): The in-game date of the purchase.

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If the player does not exist, is not on loan to the club,
                        or the date is invalid.
            OSError: If the atomic file replacement fails due to filesystem permissions.
        """
        logger.info("Action: Buying loaned player %s", player_id)
        self._record_movement(player_id, kind="loan_bought", in_game_date=in_game_date)

    # --- Match Mutation Workflow ---

    def find_matching_match(
        self,
        in_game_date: str | datetime | None,
        home_team_name: str,
        away_team_name: str,
        home_score: int,
        away_score: int,
    ) -> Match | None:
        """Find an already-saved match with the same date, teams and scoreline.

        Used to warn about a re-scanned or double-entered match. Team names are
        normalized against the career's known names first, as they are when a
        match is saved, so a small spelling difference still matches. Reads the
        in-memory cache after a refresh; never writes.

        Args:
            in_game_date (str | datetime | None): The match date as entered.
            home_team_name (str): The home team as entered.
            away_team_name (str): The away team as entered.
            home_score (int): The home score.
            away_score (int): The away score.

        Returns:
            Match | None: The first saved match that matches, or None.
        """
        if in_game_date is None:
            return None
        try:
            when = (
                in_game_date
                if isinstance(in_game_date, datetime)
                else parse_in_game_date_string(in_game_date)
            )
        except ValueError:
            return None

        self.refresh_matches()
        career = self.get_current_career_metadata()
        home, away = self._match_service.normalize_team_names(
            match_names=[home_team_name, away_team_name],
            full_matches_list=self.matches,
            career_team_name=career.club_name if career else None,
        )
        for match in self.matches:
            data = match.data
            if (
                data.in_game_date.date() == when.date()
                and data.home_team_name.strip().casefold() == home.strip().casefold()
                and data.away_team_name.strip().casefold() == away.strip().casefold()
                and data.home_score == home_score
                and data.away_score == away_score
            ):
                return match
        return None

    def get_player_appearance_dates(self, player_id: int) -> list[datetime]:
        """Return the in-game dates of every saved match a player appeared in.

        Reads the in-memory cache after a refresh; never writes. Used to check a
        transfer or an injury against the matches the player actually played.

        Args:
            player_id (int): The player's id.

        Returns:
            list[datetime]: One date per match with a performance by the player,
            oldest first.
        """
        self.refresh_matches()
        return sorted(
            match.data.in_game_date
            for match in self.matches
            if any(
                performance.player_id == player_id
                for performance in match.player_performances
            )
        )

    def add_match(
        self,
        match_data: MatchOverviewPayload,
        player_performances: PlayerPerformanceBuffer,
    ):
        """Execute an atomic append of a fully constructed match record to matches.json.

        Uses a raw-list append strategy to preserve any historical invalid rows
        already present on disk, while still validating the newly built match model.
        Delegates complex relational mapping—including linking raw performance
        payloads to cached `Player` IDs and resolving polymorphic schemas—to
        `MatchDataService`.

        Args:
            match_data (MatchOverviewPayload): Validated dictionary containing global
                                               match statistics (e.g., score, opponent).
            player_performances (PlayerPerformanceBuffer): List of raw performance
                                                           dictionaries extracted
                                                           from the UI.

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If matches.json cannot be loaded as a raw JSON list.
            ValidationError: If the newly constructed match model fails
                             schema validation.
            KeyError: If expected keys are missing from player performance payloads.
            OSError: If the atomic file replacement fails due to filesystem permissions.
        """
        matches_path: Path = self._require_matches_path()
        raw_matches: list[JsonValue] = self._json_service.load_raw_list_or_raise(
            matches_path
        )
        match_id: int = self._generate_match_id_from_raw_rows(raw_matches)
        timestamp: datetime = datetime.now()

        # Refuse an unknown player before anything is written: settling loans
        # (below) rewrites players.json, which a failed save must not do.
        self.players = self._load_players_strict_or_raise()
        self._match_service.require_known_players(
            player_performances=player_performances,
            players=self.players,
            match_id=match_id,
        )
        self._settle_loans_for_match(match_data, player_performances)

        logger.info(
            "Adding match %s vs %s with %s player performances.",
            match_id,
            match_data.get("away_team_name", "Unknown"),
            len(player_performances),
        )

        # Get team names from match_data
        home_raw = match_data.get("home_team_name")
        away_raw = match_data.get("away_team_name")
        home_team_name = (
            home_raw.strip()
            if isinstance(home_raw, str) and home_raw.strip()
            else "Unknown"
        )
        away_team_name = (
            away_raw.strip()
            if isinstance(away_raw, str) and away_raw.strip()
            else "Unknown"
        )

        # Get career team name from metadata
        career_metadata = self.get_current_career_metadata()
        career_team_name = career_metadata.club_name if career_metadata else None

        if not career_team_name:
            logger.warning(
                "Career team name is unknown; normalization may be inaccurate."
            )
        normalized_team_names = self._match_service.normalize_team_names(
            match_names=[home_team_name, away_team_name],
            full_matches_list=self.matches,
            career_team_name=career_team_name,
        )

        # Update match_data with normalized team names
        match_data["home_team_name"], match_data["away_team_name"] = (
            normalized_team_names
        )

        # Get half length from metadata and add to match_data
        half_length = career_metadata.half_length if career_metadata else None
        if half_length is not None:
            match_data["half_length"] = half_length
        else:
            logger.warning(
                "Career half length is unknown; "
                "defaulting to 8 minutes in match record."
            )
            match_data["half_length"] = 8

        new_match: Match = self._match_service.build_match(
            match_id=match_id,
            match_data=match_data,
            player_performances=player_performances,
            players=self.players,
            timestamp=timestamp,
        )

        self._json_service.append_item_to_json_list_atomic_or_raise(
            matches_path,
            new_match,
        )
        self.refresh_matches()
        logger.info(
            "Match %s persisted successfully. Total cached matches: %s",
            match_id,
            len(self.matches),
        )

    # --- Internal Career Resolution Helpers ---

    def _load_duplicate_career_metadata(
        self,
        careers_details: list[CareerDetail],
        duplicate_club_names: set[str],
    ) -> dict[str, CareerMetadata | None]:
        """Load metadata only for careers whose club names are duplicated.

        Performs targeted disk I/O by constructing absolute paths to career
        subdirectories only if their associated club name appears in the duplicates set.
        Delegates the raw file reading and Pydantic model mapping to
        `JsonService.load_json`.

        Args:
            careers_details (list[CareerDetail]): The global registry of known
                                                  career profiles.
            duplicate_club_names (set[str]): The subset of club names requiring deeper
                                             metadata inspection (e.g.
                                             fetching manager names).

        Returns:
            dict[str, CareerMetadata | None]: A mapping of the career's folder name to
                                              its parsed metadata model. Values may be
                                              None if the underlying file is missing
                                              or corrupted.
        """
        metadata_by_folder: dict[str, CareerMetadata | None] = {}
        for career in careers_details:
            if career.club_name not in duplicate_club_names:
                continue

            meta_path: Path = self.data_folder / career.folder_name / "metadata.json"
            metadata_by_folder[career.folder_name] = self._json_service.load_json(
                meta_path,
                CareerMetadata,
                is_list=False,
            )

        return metadata_by_folder

    # --- Internal Path and Strict-Load Guards ---

    def _require_players_path(self) -> Path:
        """Validate and retrieve the internal pointer for the active players.json file.

        Acts as a strict pre-flight safety check for disk write operations. Enforces
        that the global career context has been successfully initialized (via
        `load_career`) before allowing mutation methods to proceed.

        Returns:
            Path: The absolute file path to the target players.json file.

        Raises:
            RuntimeError: If the internal state pointer is unset, indicating that
                          disk I/O was attempted without an active career context.
        """
        players_path: Path | None = self.players_path
        if players_path is None:
            raise RuntimeError(
                "Cannot save players: no active career/players path is set."
            )
        return players_path

    def _require_matches_path(self) -> Path:
        """Validate and retrieve the internal pointer for the active matches.json file.

        Acts as a strict pre-flight safety check for disk write operations. Enforces
        that the global career context has been successfully initialized (via
        `load_career`) before allowing mutation methods to proceed.

        Returns:
            Path: The absolute file path to the target matches.json file.

        Raises:
            RuntimeError: If the internal state pointer is unset, indicating that
                          disk I/O was attempted without an active career context.
        """
        matches_path: Path | None = self.matches_path
        if matches_path is None:
            raise RuntimeError(
                "Cannot save matches: no active career/matches path is set."
            )
        return matches_path

    def _load_players_strict_or_raise(self) -> list[Player]:
        """Read and validate the active career's players.json file from disk.

        Enforces a strict fail-closed data contract. If the file is missing,
        malformed, or contains data that violates the Pydantic schema, it refuses
        to proceed. Delegates the raw disk I/O and parsing to
        `JsonService.load_list_strict_or_raise`.

        Returns:
            list[Player]: A fully validated list of Pydantic Player models.

        Raises:
            RuntimeError: If called before a career context path is initialized.
            ValueError: If the JSON cannot be decoded or fails schema validation.
        """
        if not (players_path := self.players_path):
            raise RuntimeError(
                "Cannot load players: no active career/players path is set."
            )

        return self._json_service.load_list_strict_or_raise(players_path, Player)

    def _load_matches_strict_or_raise(self) -> list[Match]:
        """Read and validate the active career's matches.json file from disk.

        Enforces a strict fail-closed data contract. If the file is missing,
        malformed, or contains data that violates the Pydantic schema, it refuses
        to proceed. Delegates the raw disk I/O and parsing to
        `JsonService.load_list_strict_or_raise`.

        Returns:
            list[Match]: A fully validated list of Pydantic Match models.

        Raises:
            RuntimeError: If called before a career context path is initialized.
            ValueError: If the JSON cannot be decoded or fails schema validation.
        """
        if not (matches_path := self.matches_path):
            raise RuntimeError(
                "Cannot load matches: no active career/matches path is set."
            )

        return self._json_service.load_list_strict_or_raise(matches_path, Match)

    # --- Internal Mutation Utilities ---

    def _settle_expired_loans(
        self, as_of: str | datetime | None, exclude_ids: set[int]
    ) -> bool:
        """End, in memory, every loan whose scheduled end is on or before `as_of`.

        Called by each dated write on the freshly loaded `self.players`, so the
        automatic endings are persisted by that write's own atomic save. A loan
        out is returned and a loan in is ended, each dated at the loan's
        scheduled end. The players the triggering update is about are skipped, so
        their own save never fails because they were just ended. A bad date, or a
        player whose loan cannot be ended, is logged and skipped: settlement
        never blocks the write it rides on.

        Args:
            as_of (str | datetime | None): In-game date of the triggering update.
            exclude_ids (set[int]): Ids of players the update is about.

        Returns:
            bool: True when at least one loan was ended.
        """
        if isinstance(as_of, str):
            try:
                as_of = parse_in_game_date_string(as_of)
            except ValueError:
                return False
        if as_of is None:
            return False

        ended = False
        for player, movement in self._player_service.find_expired_loans(
            players=self.players, as_of=as_of, exclude_ids=exclude_ids
        ):
            try:
                self._player_service.apply_movement(
                    existing_player=player, movement=movement
                )
            except ValueError:
                logger.warning(
                    "Could not automatically end the loan of %s.", player.name
                )
                continue
            logger.info(
                "Automatically ended loan for %s (%s on %s)",
                player.name,
                movement.kind,
                movement.in_game_date,
            )
            ended = True
        return ended

    def _settle_loans_for_match(
        self,
        match_data: MatchOverviewPayload,
        player_performances: PlayerPerformanceBuffer,
    ) -> None:
        """End expired loans as of a match being saved, and persist the change.

        Players with a performance in the match are skipped. Unlike other writes,
        saving a match does not itself write `players.json`, so this persists the
        players when any loan was ended.
        """
        players_path: Path = self._require_players_path()
        self.players = self._load_players_strict_or_raise()
        playing = {
            player_id
            for performance in player_performances
            if isinstance(player_id := performance.get("player_id"), int)
        }
        as_of = match_data.get("in_game_date")
        if self._settle_expired_loans(
            as_of if isinstance(as_of, (str, datetime)) else None, playing
        ):
            self._json_service.save_json_atomic_or_raise(players_path, self.players)
            self.players = self._load_players_strict_or_raise()

    def _record_movement(
        self,
        player_id: int,
        kind: MovementKind,
        in_game_date: str,
        loan_length_seasons: float | None = None,
        loan_wage_percentage: int | None = None,
    ) -> None:
        """Append a dated movement to an existing player and persist it.

        Enforces strict fail-closed state validation prior to mutation. Verifies the
        target player exists and that the movement is possible from their current
        status, then writes the mutated list to the active `players.json` file using
        a safe atomic operation, followed by an immediate internal cache re-sync.

        Args:
            player_id (int): The id of the target player.
            kind (MovementKind): The kind of movement to record.
            in_game_date (str): The in-game date of the movement.
            loan_length_seasons (float | None, optional): Loan length, required
                when `kind` is "loaned_out". Defaults to None.
            loan_wage_percentage (int | None, optional): Share of the wage the
                other club pays, required when `kind` is "loaned_out".
                Defaults to None.

        Raises:
            RuntimeError: If called without an initialized career context.
            ValueError: If the target player does not exist, the movement is not
                        possible from their current status, or the date is invalid.
            OSError: If the atomic file replacement fails due to filesystem permissions.
        """
        self.players: list[Player] = self._load_players_strict_or_raise()
        players_path: Path = self._require_players_path()
        existing_player: Player = self._player_service.require_existing_player(
            players=self.players,
            player_id=player_id,
            action_description=f"record '{kind}'",
        )
        self._settle_expired_loans(in_game_date, {player_id})

        movement: PlayerMovement = self._player_service.build_movement(
            kind=kind,
            in_game_date=in_game_date,
            loan_length_seasons=loan_length_seasons,
            loan_wage_percentage=loan_wage_percentage,
        )
        self._player_service.apply_movement(
            existing_player=existing_player, movement=movement
        )

        self._json_service.save_json_atomic_or_raise(players_path, self.players)
        self.players: list[Player] = self._load_players_strict_or_raise()

    def _generate_id(self, collection: Sequence[SupportsId]) -> int:
        """Calculate the next sequential integer ID for a data collection.

        Scans the provided sequence of objects (which must expose an `.id` attribute)
        to determine the current maximum ID, returning the next available integer.
        Used internally to guarantee unique primary keys
        before appending models to disk.

        Args:
            collection (Sequence[SupportsId]): The loaded sequence of data objects.

        Returns:
            int: The next available ID, defaulting to 1 if the collection is empty.
        """
        return max((item.id for item in collection), default=0) + 1

    @staticmethod
    def _generate_match_id_from_raw_rows(raw_rows: list[JsonValue]) -> int:
        """Calculate the next match ID from raw JSON list entries.

        Only dictionary rows with an integer `id` are considered. Malformed IDs
        and non-dict rows are ignored.

        Args:
            raw_rows (list[JsonValue]): Raw decoded entries from matches.json.

        Returns:
            int: The next available match ID, defaulting to 1 when none exist.
        """
        max_id = 0
        for row in raw_rows:
            if not isinstance(row, dict):
                continue

            row_id = row.get("id")
            if type(row_id) is int:
                max_id = max(max_id, row_id)

        return max_id + 1
