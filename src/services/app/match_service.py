"""
MatchService - application-facing match persistence and lookup operations.

This module defines `MatchService`, a thin service layer over `DataManager`
for saving match records and retrieving match-related metadata. It enforces
minimal preconditions for match writes, normalizes optional performance payloads,
and translates lower-level persistence failures into service-level exceptions.

Responsibilities:
- Persist match overview data and optional player performance payloads.
- Guard against incomplete match saves (missing overview data).
- Wrap DataManager write failures as `DataPersistenceError`.
- Provide safe access to the latest in-game match date.

The service is UI-agnostic and focused on orchestration, validation gates,
and error-boundary behavior for match workflows.
"""

import logging
from collections.abc import Sequence
from datetime import datetime
from typing import Literal, cast

from src.contracts.backend import (
    MatchOverviewPayload,
    MatchStatsPayload,
    PlayerPerformanceBuffer,
)
from src.data_manager import DataManager
from src.exceptions import (
    DataDiscrepancyError,
    DataPersistenceError,
    IncompleteDataError,
)
from src.utils import (
    RuleIssue,
    StatMapping,
    match_anomalies,
    match_impossible_issues,
    stat_total_is_acceptable,
)

logger = logging.getLogger(__name__)


def _score(overview: MatchOverviewPayload, side: Literal["home", "away"]) -> int:
    """Return one side's score from an overview payload, 0 when absent."""
    value = overview.get(f"{side}_score", 0)
    return value if isinstance(value, int) else 0


def _sum_stat(performances: Sequence[StatMapping], stat: str) -> int:
    """Sum one numeric stat across performances, skipping missing values."""
    total = 0
    for performance in performances:
        value = performance.get(stat)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total += int(value)
    return total


class MatchService:
    """Provide match persistence and lookup operations for the application.

    MatchService coordinates saving match payloads and retrieving match metadata
    through a shared DataManager instance while enforcing simple validation
    and error handling boundaries.
    """

    def __init__(self, data_manager: DataManager) -> None:
        """Initialize the match service with a shared DataManager instance.

        Args:
            data_manager (DataManager): Persistence layer used for match reads
                and writes.
        """
        self.data_manager = data_manager

    def save_match(
        self,
        match_overview: MatchOverviewPayload,
        player_performances: PlayerPerformanceBuffer | None = None,
        force_save: bool = False,
    ) -> None:
        """Persist a match overview and optional player performances.

        Validate the supplied payload, normalize optional performance data, and
        delegate the save operation to the DataManager with error translation.

        Args:
            match_overview (MatchOverviewPayload): Core match metadata and summary
                details required to describe the match.
            player_performances (PlayerPerformanceBuffer | None, optional): Optional
                collection of player-level performance records for the match.
            force_save (bool, optional): If True, bypass certain validation checks
                and attempt to save the match regardless of data completeness. Use
                with caution.

        Raises:
            IncompleteDataError: If the match overview payload is missing or
                empty.
            DataDiscrepancyError: If the player stats disagree with the overview.
                Team-total mismatches, unusual facts (an own goal, a possible
                duplicate match) and impossible facts (a player with more goals
                than shots, players with more goals than the club scored) are all
                reported. Only the impossible facts are raised when `force_save` is
                True, so those can never be force-saved.
            DataPersistenceError: If the underlying DataManager fails while
                saving the match.
        """
        if not match_overview:
            logger.error("Match save aborted: Match overview payload is missing.")
            raise IncompleteDataError("Cannot save match: Missing match overview data.")

        normalized_performances = player_performances or []

        discrepancies, anomalies, impossible = self._collect_findings(
            match_overview, normalized_performances, force_save
        )
        if discrepancies or anomalies or impossible:
            logger.warning(
                "Match findings: discrepancies=%s anomalies=%s impossible=%s",
                discrepancies,
                anomalies,
                impossible,
            )
            raise DataDiscrepancyError(
                "Mismatch between team totals and player sums.",
                discrepancies=discrepancies,
                anomalies=anomalies,
                impossible=impossible,
            )

        logger.info(
            "Persisting match (competition: %s, opponent: %s, performances: %s).",
            match_overview.get("competition", "Unknown"),
            match_overview.get("away_team_name", "Unknown"),
            len(normalized_performances),
        )

        try:
            self.data_manager.add_match(
                match_data=match_overview,
                player_performances=normalized_performances,
            )
            logger.info(
                "Match persisted successfully for opponent: %s",
                match_overview.get("away_team_name", "Unknown"),
            )
        except Exception as e:
            logger.error("DataManager failed to save match: %s", e, exc_info=True)
            raise DataPersistenceError(f"Failed to save match data: {e}") from e

    def _collect_findings(
        self,
        overview: MatchOverviewPayload,
        performances: PlayerPerformanceBuffer,
        force_save: bool,
    ) -> tuple[dict[str, dict[str, int | float]], list[str], list[str]]:
        """Gather everything that should stop or question a match save.

        Args:
            overview (MatchOverviewPayload): The match overview being saved.
            performances (PlayerPerformanceBuffer): Its player performances.
            force_save (bool): When True, only impossible facts are reported.

        Returns:
            tuple: The team-total discrepancies, the unusual facts (anomalies) and
            the impossible facts, in that order.
        """
        discrepancies: dict[str, dict[str, int | float]] = {}
        anomalies: list[str] = []
        impossible: list[str] = []

        if performances and not force_save:
            discrepancies = self._check_stat_cohesion(overview, performances)

        side = self._club_side(overview) if performances else None
        if side is not None:
            outfield = [
                p for p in performances if p.get("performance_type") == "Outfield"
            ]
            keepers = [p for p in performances if p.get("performance_type") == "GK"]
            club_score = _score(overview, side)
            opponent_score = _score(overview, "away" if side == "home" else "home")
            issues = match_impossible_issues(club_score, outfield)
            impossible = [issue.message for issue in issues]
            if not force_save:
                anomalies = match_anomalies(
                    club_score, opponent_score, outfield, keepers
                )
            self._add_review_rows(
                discrepancies, issues, overview, side, outfield, club_score
            )

        duplicate = None if force_save else self._duplicate_note(overview)
        if duplicate is not None:
            anomalies.append(duplicate)
        return discrepancies, anomalies, impossible

    def _club_side(
        self, overview: MatchOverviewPayload
    ) -> Literal["home", "away"] | None:
        """Return which side the career's club is on, or None without a career."""
        career_meta = self.data_manager.get_current_career_metadata()
        if not career_meta:
            return None
        return (
            "home"
            if overview.get("home_team_name") == career_meta.club_name
            else "away"
        )

    @staticmethod
    def _add_review_rows(
        discrepancies: dict[str, dict[str, int | float]],
        issues: list[RuleIssue],
        overview: MatchOverviewPayload,
        side: Literal["home", "away"],
        outfield: Sequence[StatMapping],
        club_score: int,
    ) -> None:
        """Make sure the review grid has a row for every stat an issue involves.

        The grid only lists stats whose team total mismatches the players' sum, so
        an issue about a stat that happens to match would leave the user nothing to
        edit. Such stats are added as non-strict rows.
        """
        raw_stats = overview.get(f"{side}_stats", {})
        team_stats = raw_stats if isinstance(raw_stats, dict) else {}
        for issue in issues:
            for stat in issue.stats:
                if stat in discrepancies:
                    continue
                team_total = club_score if stat == "goals" else team_stats.get(stat, 0)
                discrepancies[stat] = {
                    "expected": team_total
                    if isinstance(team_total, (int, float))
                    else 0,
                    "actual": _sum_stat(outfield, stat),
                    "strict": False,
                }

    def _duplicate_note(self, overview: MatchOverviewPayload) -> str | None:
        """Describe an already-saved match that this one would duplicate, if any."""
        home = overview.get("home_team_name")
        away = overview.get("away_team_name")
        home_score = overview.get("home_score")
        away_score = overview.get("away_score")
        if not (
            isinstance(home, str)
            and isinstance(away, str)
            and isinstance(home_score, int)
            and isinstance(away_score, int)
        ):
            return None
        played = overview.get("in_game_date")
        try:
            existing = self.data_manager.find_matching_match(
                played if isinstance(played, (str, datetime)) else None,
                home,
                away,
                home_score,
                away_score,
            )
        except Exception as e:  # a failed look-up must never block a save
            logger.debug("Duplicate match look-up failed: %s", e)
            return None
        if existing is None:
            return None
        return (
            f"A match on {existing.data.in_game_date:%d/%m/%y}, "
            f"{existing.data.home_team_name} {existing.data.home_score}-"
            f"{existing.data.away_score} {existing.data.away_team_name}, is "
            f"already saved (match {existing.id}). Saving again would add a duplicate."
        )

    def _check_stat_cohesion(
        self, overview: MatchOverviewPayload, performances: PlayerPerformanceBuffer
    ) -> dict[str, dict[str, int | float]]:
        """Evaluate consistency between team statistics and player-level aggregates.

        This method cross-checks key match stats from the overview against the
        sum of outfield player performances, applying stat-specific tolerance
        rules and returning any detected discrepancies.

        Args:
            overview (MatchOverviewPayload): Match overview payload containing the
                user's team stats and scoreline.
            performances (PlayerPerformanceBuffer): Collection of player
                performance entries used to calculate aggregated player statistics.

        Returns:
            dict[str, dict[str, int | float]]: A mapping of stat names to discrepancy
                details, including expected team total, actual player sum, and
                a strictness flag indicating validation severity.
        """
        career_meta = self.data_manager.get_current_career_metadata()
        if not career_meta:
            logger.debug("No career metadata available for stat cohesion check.")
            return {}
        career_name: str = career_meta.club_name
        home_team = overview.get("home_team_name")
        home_or_away: Literal["home", "away"] = (
            "home" if home_team == career_name else "away"
        )
        raw_user_stats = overview.get(f"{home_or_away}_stats", {})
        if isinstance(raw_user_stats, dict):
            user_stats = cast(MatchStatsPayload, raw_user_stats)
        else:
            user_stats = {}

        # Define stats and their validation 'strictness'
        # True = Must match exactly (except Own Goal logic for goals)
        # False = Warning only
        stat_manifest = {
            "goals": True,
            "shots": True,
            "fouls_committed": True,
            "offsides": True,
            "tackles": False,
            "passes": True,
        }

        discrepancies = {}

        for stat, is_strict in stat_manifest.items():
            team_total = user_stats.get(stat, 0)
            player_sum = sum(
                p.get(stat, 0)
                for p in performances
                if p.get("performance_type") == "Outfield"
            )

            # Goals need to be processed differently, as they are not stored in
            # "home_stats"/"away_stats", but rather directly in the overview as
            # "home_score"/"away_score". We can infer the team total goals from these
            # fields instead of relying on the user_stats.
            if stat == "goals":
                team_total = overview.get(f"{home_or_away}_score", 0)

            # Special Case: Own Goals
            if stat == "goals" and team_total > player_sum:
                # This is likely an own goal, not an error.
                continue

            # Passes may fall short by the goalkeeper's unrecorded passes; every
            # other stat must match exactly (see `stat_total_is_acceptable`).
            if not isinstance(team_total, (int, float)):
                continue
            if not stat_total_is_acceptable(stat, team_total, player_sum):
                discrepancies[stat] = {
                    "expected": team_total,
                    "actual": player_sum,
                    "strict": is_strict,
                }

        return discrepancies

    def get_latest_match_in_game_date(self) -> datetime | None:
        """Fetch the in-game date of the most recently recorded match.

        Provides a safe wrapper around the DataManager, returning None instead of
        propagating errors if the lookup fails or no matches are available.

        Returns:
            datetime | None: The in-game date of the latest match, or None on failure.
        """
        try:
            return self.data_manager.get_latest_match_in_game_date()
        except Exception as e:
            logger.debug("Failed to get latest match date from DataManager: %s", e)
            return None
