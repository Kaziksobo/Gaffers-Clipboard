"""Match-focused pure helpers for DataManager orchestration.

This module holds transformation and validation helpers used by DataManager's
match write flow. It intentionally performs no filesystem I/O and does not
depend on other data services.
"""

import logging
from datetime import datetime

from src.contracts.analytics import PlayerRatingHistory, RatedAppearance
from src.contracts.backend import (
    GoalkeeperPerformancePayload,
    MatchOverviewPayload,
    OutfieldPerformancePayload,
    PlayerPerformanceBuffer,
)
from src.schemas import (
    GoalkeeperPerformance,
    Match,
    MatchData,
    OutfieldPlayerPerformance,
    Player,
)
from src.utils import normalize_team_name

logger = logging.getLogger(__name__)


class MatchService:
    """Provide pure match-domain helpers for DataManager."""

    # ----------------- Match Construction Flow -----------------

    def build_match(
        self,
        *,
        match_id: int,
        match_data: MatchOverviewPayload,
        player_performances: PlayerPerformanceBuffer,
        players: list[Player],
        timestamp: datetime,
    ) -> Match:
        """Build a validated Match model from raw input data.

        This method orchestrates the transformation of raw match overview data and
        player performance buffers into a fully-formed Match instance ready for
        persistence. It handles player name resolution, performance type
        differentiation, and delegates the construction of specific performance models
        to dedicated helpers.

        Args:
            match_id (int): Unique identifier for the match, typically assigned
                            by DataManager.
            match_data (MatchOverviewPayload): The raw match overview data.
            player_performances (PlayerPerformanceBuffer): The raw player
                                                           performance data.
            players (list[Player]): The list of available players.
            timestamp (datetime): The timestamp for the match.

        Returns:
            Match: A validated Match instance.

        Raises:
            ValidationError: If any part of the match data or player performances fails
                            validation checks during model construction.
            KeyError: If expected fields are missing from the input data.
        """
        normalized_performances = self.normalize_player_performances(
            player_performances=player_performances,
            players=players,
            match_id=match_id,
        )

        return Match(
            id=match_id,
            datetime=timestamp,
            data=MatchData.model_validate(match_data),
            player_performances=normalized_performances,
        )

    @staticmethod
    def require_known_players(
        *,
        player_performances: PlayerPerformanceBuffer,
        players: list[Player],
        match_id: int,
    ) -> None:
        """Raise if any performance names a player id that is not in the database.

        Pure and cheap, so it can run before anything is written: a match that
        cannot be saved should not first change other data on disk.

        Args:
            player_performances (PlayerPerformanceBuffer): The raw performances.
            players (list[Player]): The known players.
            match_id (int): The id the match would be saved under, for the message.

        Raises:
            ValueError: If a performance names an unknown player id.
        """
        known_ids = {player.id for player in players}
        for performance in player_performances:
            if performance["player_id"] not in known_ids:
                message = (
                    f"Cannot save match {match_id}: stats for "
                    f"'{performance.get('player_name', 'Unknown')}' name player id "
                    f"{performance['player_id']}, who is not in the database."
                )
                logger.error(message)
                raise ValueError(message)

    def normalize_player_performances(
        self,
        *,
        player_performances: PlayerPerformanceBuffer,
        players: list[Player],
        match_id: int,
    ) -> list[GoalkeeperPerformance | OutfieldPlayerPerformance]:
        """Normalize raw player performance data into validated performance models.

        This method iterates through the raw performance buffer, checks each
        performance's player id against the known players, differentiates between
        goalkeeper and outfield performances, and builds the corresponding
        performance models using dedicated helper methods.

        Args:
            player_performances (PlayerPerformanceBuffer): The raw player performance
                                                           data to normalize.
            players (list[Player]): The list of available players.
            match_id (int): The ID of the match for which to normalize performances.

        Returns:
            list[GoalkeeperPerformance | OutfieldPlayerPerformance]: The list of
                                                                     normalized
                                                                     performance models.

        Raises:
            ValidationError: If any performance data fails validation
                             during model construction.
            KeyError: If expected fields are missing from the performance data.
            ValueError: If a performance names a player id that does not exist.
        """
        self.require_known_players(
            player_performances=player_performances,
            players=players,
            match_id=match_id,
        )
        normalized_performances: list[
            GoalkeeperPerformance | OutfieldPlayerPerformance
        ] = []

        for performance in player_performances:
            player_id = performance["player_id"]

            if performance["performance_type"] == "GK":
                normalized_performances.append(
                    self._build_goalkeeper_performance(performance, player_id)
                )
            else:
                normalized_performances.append(
                    self._build_outfield_performance(performance, player_id)
                )

        return normalized_performances

    @staticmethod
    def _build_goalkeeper_performance(
        performance: GoalkeeperPerformancePayload,
        player_id: int,
    ) -> GoalkeeperPerformance:
        """Build a validated goalkeeper performance model from typed payload data.

        Raises:
            ValidationError: If the performance data fails validation
                             during model construction.
        """
        return GoalkeeperPerformance(
            performance_type="GK",
            shots_against=performance["shots_against"],
            shots_on_target=performance["shots_on_target"],
            saves=performance["saves"],
            goals_conceded=performance["goals_conceded"],
            save_success_rate=performance["save_success_rate"],
            punch_saves=performance["punch_saves"],
            rush_saves=performance["rush_saves"],
            penalty_saves=performance["penalty_saves"],
            penalty_goals_conceded=performance["penalty_goals_conceded"],
            shoot_out_saves=performance["shoot_out_saves"],
            shoot_out_goals_conceded=performance["shoot_out_goals_conceded"],
            match_rating=performance.get("match_rating"),
            player_id=player_id,
        )

    @staticmethod
    def _build_outfield_performance(
        performance: OutfieldPerformancePayload,
        player_id: int,
    ) -> OutfieldPlayerPerformance:
        """Build a validated outfield performance model from typed payload data.

        Raises:
            ValidationError: If the performance data fails validation
                             during model construction.
        """
        return OutfieldPlayerPerformance(
            performance_type="Outfield",
            positions_played=performance["positions_played"],
            goals=performance["goals"],
            assists=performance["assists"],
            shots=performance["shots"],
            shot_accuracy=performance["shot_accuracy"],
            passes=performance["passes"],
            pass_accuracy=performance["pass_accuracy"],
            dribbles=performance["dribbles"],
            dribble_success_rate=performance["dribble_success_rate"],
            tackles=performance["tackles"],
            tackle_success_rate=performance["tackle_success_rate"],
            offsides=performance["offsides"],
            fouls_committed=performance["fouls_committed"],
            possession_won=performance["possession_won"],
            possession_lost=performance["possession_lost"],
            minutes_played=performance["minutes_played"],
            distance_covered=performance["distance_covered"],
            distance_sprinted=performance["distance_sprinted"],
            match_rating=performance.get("match_rating"),
            player_id=player_id,
        )

    # ----------------- Helpers -----------------

    def get_latest_in_game_date(self, matches: list[Match]) -> datetime | None:
        """Return the latest in-game date from an in-memory match list."""
        if not matches:
            return None

        try:
            latest = max(matches, key=lambda match: match.data.in_game_date)
            return latest.data.in_game_date
        except Exception as e:
            logger.warning("Failed to compute latest match date: %s", e)
            return None

    def build_rated_histories(
        self,
        matches: list[Match],
        players: list[Player],
        player_ids: set[int] | None = None,
    ) -> list[PlayerRatingHistory]:
        """Build per-player rated appearance histories for form scoring.

        Walks the matches in chronological order (in-game date, then match ID)
        and collects each player's rated appearances. Only tracked matches, those
        with at least one player performance recorded, count towards absence, so
        matches saved without player stats never make a player look absent.

        Args:
            matches (list[Match]): The career's matches, in any order.
            players (list[Player]): The career's players. One history is built
                                    for each, after any filtering.
            player_ids (set[int] | None): Restrict the output to these player
                                          IDs. Defaults to None (all players).

        Returns:
            list[PlayerRatingHistory]: One history per player, in the order of
                                       `players`. Appearances are chronological
                                       and include only performances with a match
                                       rating. `matches_since_last_rated` is 0 if
                                       the player was rated in the most recent
                                       tracked match, and equals the number of
                                       tracked matches if they were never rated.
        """
        ordered: list[Match] = sorted(
            matches, key=lambda match: (match.data.in_game_date, match.id)
        )
        tracked: list[Match] = [match for match in ordered if match.player_performances]

        appearances: dict[int, list[RatedAppearance]] = {}
        last_rated_index: dict[int, int] = {}
        for index, match in enumerate(tracked):
            for performance in match.player_performances:
                if performance.match_rating is None:
                    continue
                appearances.setdefault(performance.player_id, []).append(
                    RatedAppearance(
                        match_id=match.id,
                        in_game_date=match.data.in_game_date,
                        rating=performance.match_rating,
                    )
                )
                last_rated_index[performance.player_id] = index

        total_tracked = len(tracked)
        histories: list[PlayerRatingHistory] = []
        for player in players:
            if player_ids is not None and player.id not in player_ids:
                continue
            last_index = last_rated_index.get(player.id, -1)
            histories.append(
                PlayerRatingHistory(
                    player_id=player.id,
                    player_name=player.name,
                    appearances=appearances.get(player.id, []),
                    matches_since_last_rated=total_tracked - 1 - last_index,
                )
            )

        logger.debug(
            "Built rated histories (tracked=%d, players=%d).",
            total_tracked,
            len(histories),
        )
        return histories

    def _build_reference_names(
        self,
        full_matches_list: list[Match],
        career_team_name: str | None = None,
    ) -> set[str]:
        """Collect every distinct team name seen so far, plus the career's own club."""
        reference_names: set[str] = set()
        for match in full_matches_list:
            reference_names.add(match.data.home_team_name)
            reference_names.add(match.data.away_team_name)

        if career_team_name:
            reference_names.add(career_team_name)
        return reference_names

    def normalize_team_names(
        self,
        match_names: list[str],
        full_matches_list: list[Match],
        career_team_name: str | None = None,
    ) -> list[str]:
        """Normalize team names from match overview data against existing matches."""
        reference_names = self._build_reference_names(
            full_matches_list, career_team_name
        )
        return [
            normalize_team_name(name, list(reference_names)) for name in match_names
        ]

    def get_known_team_names(
        self,
        full_matches_list: list[Match],
        career_team_name: str | None = None,
    ) -> list[str]:
        """Return every distinct team name known to this career, sorted.

        Combines the career's own club name with every distinct
        `home_team_name`/`away_team_name` recorded across its match history.
        """
        reference_names = self._build_reference_names(
            full_matches_list, career_team_name
        )
        return sorted(reference_names)
