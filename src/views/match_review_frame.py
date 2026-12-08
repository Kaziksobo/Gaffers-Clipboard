"""Match review view.

Provides the MatchReviewFrame CTk frame used to surface and resolve
discrepancies between team-level match overview data and individual
player performance records. The frame renders a scrollable comparison
grid of team totals and per-player editable entries, validates user
corrections, and delegates re-validation and save operations to a
controller implementing `MatchReviewControllerProtocol`.

Exports:
- MatchReviewFrame: UI for reviewing and correcting OCR-derived match data.

Dependencies: `customtkinter`, controller protocols from `src.contracts`,
and `DataDiscrepancyError` from `src.exceptions`.
"""

import contextlib
import logging
from typing import cast

import customtkinter as ctk

from src.contracts.backend import MatchOverviewPayload, PlayerPerformancePayload
from src.contracts.ui import BaseViewThemeProtocol, MatchReviewControllerProtocol
from src.exceptions import DataDiscrepancyError, PlayerNotFoundInBufferError
from src.utils import outfield_pair_violations, stat_total_is_acceptable
from src.views.base_view_frame import BaseViewFrame
from src.views.mixins import EntryFocusMixin

logger = logging.getLogger(__name__)


class MatchReviewFrame(BaseViewFrame, EntryFocusMixin):
    """Review discrepancies between team-level data and player performances.

    If discrepancies exist, shows the team-level data alongside that data point
    in all player entries, allowing the user to identify and correct OCR errors
    before saving. Users are prompted to review all players if discrepancies
    exist, but can bypass the review if they choose to trust the OCR data as-is.
    """

    def __init__(
        self,
        parent: ctk.CTkFrame,
        controller: MatchReviewControllerProtocol,
        theme: BaseViewThemeProtocol,
    ) -> None:
        """Initialize the match-discrepancy review interface and state.

        Wires the frame into the controller, prepares per-stat tracking
        structures for team and player values, and builds the base layout used
        to display discrepancy rows and review actions.

        Args:
            parent (ctk.CTkFrame): The parent container widget.
            controller (MatchReviewControllerProtocol): Controller responsible
                for supplying discrepancy data and handling re-validation and
                save operations.
            theme (BaseViewThemeProtocol): Theme tokens used for styling this
                review frame.
        """
        super().__init__(parent, controller, theme)

        logger.info("Initializing MatchReviewFrame")

        # State tracking for the dynamically generated variables
        self.team_vars: dict[str, ctk.StringVar] = {}
        # Structure: { "stat_name": { player_index: ("Player Name", StringVar) } }
        # stat -> row index -> (player id, entry variable)
        self.player_vars: dict[str, dict[int, tuple[int, ctk.StringVar]]] = {}
        # player id -> display name, for messages about a player's row
        self.player_names: dict[int, str] = {}
        # stat -> the team total as first shown, to spot an edit to the scoreline
        self._initial_team_values: dict[str, str] = {}

        # New tracking for live player sums
        self.player_totals_vars: dict[str, ctk.StringVar] = {}
        self.player_totals_labels: dict[str, object] = {}

        self.stat_definitions: list[tuple[str, str]] = [
            ("goals", "Goals"),
            ("shots", "Shots"),
            ("passes", "Passes"),
            ("tackles", "Tackles"),
            ("offsides", "Offsides"),
            ("fouls_committed", "Fouls Committed"),
        ]

        self._live_rating_debounce_ms = 400

        self._setup_ui()

    def _setup_ui(self) -> None:
        """Construct and arrange widgets for the match discrepancy review view.

        Builds headings, the scrollable discrepancy grid, and action buttons so
        users can inspect mismatched team/player stats, adjust values, and
        either cancel review or re-validate and save the match.
        """
        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=2)
        self.grid_columnconfigure(2, weight=1)
        for i in range(6):
            self.grid_rowconfigure(i, weight=1 if i in [0, 5] else 0)

        self.main_heading = ctk.CTkLabel(
            self, text="Match Review", font=self.fonts["title"]
        )
        self.main_heading.grid(row=1, column=1, pady=(0, 60))

        self.sub_heading = ctk.CTkLabel(
            self,
            text=(
                "Review discrepancies between team-level data and player performances."
            ),
            font=self.fonts["body"],
        )
        self.sub_heading.grid(row=2, column=1, pady=(0, 30))

        self.discrepancy_frame = ctk.CTkFrame(self)
        self.discrepancy_frame.grid(row=3, column=1, pady=(0, 30), sticky="nsew")
        self.discrepancy_frame.grid_rowconfigure(0, weight=1)
        self.discrepancy_frame.grid_columnconfigure(0, weight=1)
        self.discrepancy_frame.grid_columnconfigure(1, weight=0)
        self.discrepancy_frame.grid_columnconfigure(2, weight=1)

        self.discrepancy_grid = ctk.CTkFrame(
            self.discrepancy_frame, fg_color="transparent"
        )
        self.discrepancy_grid.grid(row=0, column=1, sticky="nsew")

        self.button_frame = ctk.CTkFrame(self)
        self.button_frame.grid(row=4, column=1, pady=(0, 30), sticky="nsew")
        self.button_frame.grid_columnconfigure(0, weight=1)
        self.button_frame.grid_columnconfigure(1, weight=0)
        self.button_frame.grid_columnconfigure(2, weight=0)
        self.button_frame.grid_columnconfigure(3, weight=0)
        self.button_frame.grid_columnconfigure(4, weight=1)
        self.button_frame.grid_rowconfigure(0, weight=1)

        self.cancel_exit_button = ctk.CTkButton(
            self.button_frame,
            text="Cancel Review and Exit",
            font=self.fonts["button"],
            command=self._on_cancel_exit_review,
        )
        self.cancel_exit_button.grid(row=0, column=1, padx=(0, 10))

        self.cancel_save_button = ctk.CTkButton(
            self.button_frame,
            text="Cancel Review and Force save",
            font=self.fonts["button"],
            command=self._on_cancel_save_review,
        )
        self.cancel_save_button.grid(row=0, column=2, padx=(10, 10))

        self.submit_button = ctk.CTkButton(
            self.button_frame,
            text="Re-Validate & Save",
            font=self.fonts["button"],
            command=self._on_submit_review,
        )
        self.submit_button.grid(row=0, column=3, padx=(10, 0))

    def on_show(self) -> None:
        """Refresh discrepancy context whenever the frame becomes visible.

        Retrieves the latest match overview, player performances, and
        discrepancy set from the controller, then rebuilds the review grid so
        users always act on up-to-date data.
        """
        match_overview, player_performances, discrepancies = (
            self.controller.get_match_review_context()
        )
        self.populate_review_grid(match_overview, player_performances, discrepancies)

    def populate_review_grid(
        self,
        overview_data: MatchOverviewPayload,
        performances_data: list[PlayerPerformancePayload],
        discrepancies: dict[str, dict[str, int | float]],
    ) -> None:
        """Populate the discrepancy grid with team and player stat comparisons.

        Clears any existing rows, rebuilds the grid for each discrepant stat,
        and wires editable entries so users can adjust team totals and per-
        player values prior to re-validation.

        Args:
            overview_data (MatchOverviewPayload): Current team-level overview
                values used as the authoritative baseline.
            performances_data (list[PlayerPerformancePayload]): Collection of
                player performance records contributing to each stat.
            discrepancies (dict[str, dict[str, int | float]]): Mapping of stat
                keys to discrepancy details that should be surfaced for review.
        """
        # Clear existing widgets if re-populated
        for widget in self.discrepancy_grid.winfo_children():
            widget.destroy()

        self.team_vars.clear()
        self.player_vars.clear()
        self.player_names.clear()
        self._initial_team_values.clear()

        outfield_performances: list[PlayerPerformancePayload] = [
            performance
            for performance in performances_data
            if performance.get("performance_type") == "Outfield"
        ]

        max_columns = 4
        stat_columns = min(max_columns, max(1, len(discrepancies)))
        for col in range(max_columns):
            weight = 1 if col < stat_columns else 0
            self.discrepancy_grid.grid_columnconfigure(col, weight=weight)

        for stat_index, stat in enumerate(discrepancies):
            stat_row = stat_index // stat_columns
            stat_col = stat_index % stat_columns
            display_name: str = next(
                (name for key, name in self.stat_definitions if key == stat),
                stat.replace("_", " ").title(),
            )

            stat_frame = ctk.CTkFrame(self.discrepancy_grid)
            stat_frame.grid(row=stat_row, column=stat_col, padx=20, pady=10, sticky="n")
            stat_frame.grid_columnconfigure(0, weight=1)
            stat_frame.grid_columnconfigure(1, weight=0)

            row_idx = 0

            stat_label = ctk.CTkLabel(
                stat_frame,
                text=display_name,
                font=self.fonts["body"],
            )
            stat_label.grid(
                row=row_idx, column=0, columnspan=2, pady=(0, 5), sticky="w"
            )
            row_idx += 1

            team_label = ctk.CTkLabel(
                stat_frame, text="Team Total:", font=self.fonts["body"]
            )
            team_label.grid(row=row_idx, column=0, padx=(10, 20), pady=2, sticky="w")

            expected_total = discrepancies.get(stat, {}).get("expected")
            team_val = str(
                expected_total
                if expected_total is not None
                else overview_data.get(stat, 0)
            )
            team_var = ctk.StringVar(value=team_val)
            self.team_vars[stat] = team_var
            self._initial_team_values[stat] = team_val

            team_var.trace_add("write", lambda *_, s=stat: self._update_live_sum(s))

            team_entry = ctk.CTkEntry(
                stat_frame,
                textvariable=team_var,
                width=60,
                font=self.fonts["body"],
            )
            team_entry.grid(row=row_idx, column=1, pady=2, sticky="w")
            row_idx += 1

            # Live Player Sum Row (Read-Only)
            players_sum_label = ctk.CTkLabel(
                stat_frame, text="Players Sum:", font=self.fonts["body"]
            )
            players_sum_label.grid(
                row=row_idx, column=0, padx=(10, 20), pady=(2, 10), sticky="w"
            )

            sum_var = ctk.StringVar(value="0")
            self.player_totals_vars[stat] = sum_var

            sum_entry = ctk.CTkEntry(
                stat_frame, textvariable=sum_var, width=60, font=self.fonts["body"]
            )

            try:
                sum_entry.configure(state="readonly")
            except Exception:
                sum_entry.bind("<Key>", lambda event: "break")

            sum_entry.grid(row=row_idx, column=1, pady=(2, 10), sticky="w")
            self.player_totals_labels[stat] = sum_entry
            row_idx += 1

            sum_val_label = ctk.CTkLabel(
                stat_frame, textvariable=sum_var, font=self.fonts["body"]
            )
            sum_val_label.grid(row=row_idx, column=1, pady=(2, 10), sticky="w")
            self.player_totals_labels[stat] = sum_val_label
            row_idx += 1

            self.player_vars[stat] = {}
            for p_idx, performance in enumerate(outfield_performances):
                player_name: str = performance.get("player_name", f"Player {p_idx + 1}")
                player_id: int = performance["player_id"]
                self.player_names[player_id] = player_name
                player_val = str(performance.get(stat, 0))

                player_label = ctk.CTkLabel(
                    stat_frame,
                    text=f"  ↳ {player_name}:",
                    font=self.fonts["body"],
                )
                player_label.grid(
                    row=row_idx, column=0, padx=(20, 20), pady=2, sticky="w"
                )

                p_var = ctk.StringVar(value=player_val)
                self.player_vars[stat][p_idx] = (player_id, p_var)

                p_var.trace_add("write", lambda *_, s=stat: self._update_live_sum(s))

                player_entry = ctk.CTkEntry(
                    stat_frame,
                    textvariable=p_var,
                    width=60,
                    font=self.fonts["body"],
                )
                player_entry.grid(row=row_idx, column=1, pady=2, sticky="w")
                row_idx += 1

            self._update_live_sum(stat)

        self.apply_focus_flourishes(self.discrepancy_grid)

    def _update_live_sum(self, stat_key: str) -> None:
        player_sum = 0
        for _, p_var in self.player_vars[stat_key].values():
            with contextlib.suppress(ValueError):
                # Safely parse integer, ignoring empty strings or
                # temporary invalid chars
                player_sum += int(p_var.get().strip())

        self.player_totals_vars[stat_key].set(str(player_sum))

        # Visual feedback: Compare player sum to team total
        try:
            team_total = int(self.team_vars[stat_key].get().strip())
            is_match = stat_total_is_acceptable(stat_key, team_total, player_sum)
        except ValueError:
            is_match = False

        # Apply semantic coloring based on discrepancy status
        target_color = (
            self.theme.semantic_colors.rating_good
            if is_match
            else self.theme.semantic_colors.rating_bad
        )

        if sum_label := self.player_totals_labels.get(stat_key):
            sum_label.configure(text_color=target_color)

    def _on_submit_review(self) -> None:
        try:
            updated_overview, updated_performances, stat_keys = (
                self._collect_updated_review_values()
            )
        except ValueError:
            self.show_error(
                "Invalid Input",
                (
                    "All corrected stats must be valid whole numbers. "
                    "Please check your inputs and remove any letters or symbols."
                ),
            )
            return

        if errs := self._validate_discrepancy_inputs(
            updated_overview, updated_performances, stat_keys
        ):
            self.show_error("Invalid Input", "\n".join(errs))
            return

        if not self._confirm_scoreline_change(updated_overview):
            return

        try:
            self._submit_manual_corrections(updated_overview, updated_performances)

        except PlayerNotFoundInBufferError as e:
            logger.warning("Player not found when applying corrections: %s", e)
            self.show_error(
                "Player Not Found",
                (
                    "One or more corrected player names could not be matched to the "
                    "current buffered players. Please verify "
                    "the player names and try again."
                ),
            )
            return

        except DataDiscrepancyError as e:
            logger.warning(
                "Manual corrections submitted, but discrepancies still exist."
            )
            self._handle_remaining_discrepancies(e, updated_performances)

        except Exception as e:
            # Catch file IO errors or other unexpected crashes
            logger.error(
                f"Critical error during correction submission: {e}", exc_info=True
            )
            self.show_error("Save Failed", f"An unexpected error occurred: {e}")

    def _confirm_scoreline_change(self, updated_overview: dict[str, int]) -> bool:
        """Ask for confirmation when the club's score was edited on this screen.

        The score is read from the match overview, so changing it to make the
        players' goals add up hides a misread player stat. Editing it is allowed,
        but only after the user confirms.

        Args:
            updated_overview (dict[str, int]): The team totals as now entered.

        Returns:
            bool: True when the score is unchanged or the user confirmed the change.
        """
        initial = self._initial_team_values.get("goals")
        new = updated_overview.get("goals")
        if initial is None or new is None or str(new) == initial:
            return True
        return self.soft_validate(
            warning_key="review_scoreline_change",
            value=(initial, new),
            title="Scoreline Changed",
            message=(
                f"You changed the club's score from {initial} to {new}. The score "
                "comes from the match overview screen, so only change it if it was "
                "misread. If the players' goals are wrong instead, correct those."
                "\n\nIs the new score correct?"
            ),
        )

    def _collect_updated_review_values(
        self,
    ) -> tuple[dict[str, int], dict[int, dict[str, int | float]], list[str]]:
        updated_overview: dict[str, int] = {
            stat: int(var.get().strip()) for stat, var in self.team_vars.items()
        }
        updated_performances: dict[int, dict[str, int | float]] = {}
        stat_keys = list(updated_overview.keys())

        for stat, players in self.player_vars.items():
            for _, (player_id, var) in players.items():
                if player_id not in updated_performances:
                    updated_performances[player_id] = {}
                updated_performances[player_id][stat] = int(var.get().strip())

        return updated_overview, updated_performances, stat_keys

    def _submit_manual_corrections(
        self,
        updated_overview: dict[str, int],
        updated_performances: dict[int, dict[str, int | float]],
    ) -> None:
        logger.info("Attempting to submit manual corrections...")
        self.controller.submit_match_corrections(updated_overview, updated_performances)
        self.controller.show_frame(self.controller.get_frame_class("MatchAddedFrame"))

    def _handle_remaining_discrepancies(
        self,
        error: DataDiscrepancyError,
        updated_performances: dict[int, dict[str, int | float]],
    ) -> None:
        """Show what is still wrong after a correction and act on the choice.

        Args:
            error (DataDiscrepancyError): The findings from the re-validation.
            updated_performances (dict[int, dict[str, int | float]]): The values
                just entered, kept in the grid if it is redrawn.
        """
        choice = self.show_discrepancy_alert(error)
        if choice == "force":
            try:
                self.controller.save_buffered_match(force_save=True)
                self.controller.show_frame(
                    self.controller.get_frame_class("MatchAddedFrame")
                )
            except DataDiscrepancyError as again:
                self._handle_remaining_discrepancies(again, updated_performances)
            except Exception as e:
                logger.error(f"Critical error during forced save: {e}", exc_info=True)
                self.show_error("Save Failed", f"An unexpected error occurred: {e}")
            return

        if error.discrepancies:
            self._repopulate_review_grid(
                discrepancies=error.discrepancies,
                updated_performances=updated_performances,
            )

    def _repopulate_review_grid(
        self,
        discrepancies: dict[str, dict[str, int | float]],
        updated_performances: dict[int, dict[str, int | float]],
    ) -> None:
        # Fetch latest buffered payloads so the review grid reflects
        # the controller's current, side-specific overview state.
        overview_payload, orig_performances, _ = (
            self.controller.get_match_review_context()
        )

        # Build lookup for outfield performances only.
        orig_by_id: dict[int, PlayerPerformancePayload] = {}
        for performance in orig_performances:
            if performance.get("performance_type") != "Outfield":
                continue
            player_id = performance.get("player_id")
            if isinstance(player_id, int):
                orig_by_id[player_id] = performance

        performances_payloads: list[PlayerPerformancePayload] = []
        for player_id, stats in updated_performances.items():
            player_name = self.player_names.get(player_id, f"Player {player_id}")
            base = orig_by_id.get(player_id, {})
            if base:
                base = cast(PlayerPerformancePayload, base)
            else:
                # This should be rare since the grid is built from these same
                # performances, but if one is truly missing, this is a breaking
                # error since we won't have a valid performance record to merge.
                logger.error(
                    f"Player '{player_name}' (id {player_id}) not found in "
                    "original performances."
                )
                self.show_error(
                    "Player Not Found",
                    (
                        f"Player '{player_name}' not found in original "
                        "performances. Please go back and try again."
                    ),
                )
                return

            perf_type: str = base.get("performance_type", "Outfield")
            # merge: keep player identity and performance_type,
            # overlay updated stats
            merged_dict = {
                "player_id": player_id,
                "player_name": player_name,
                "performance_type": perf_type,
                **(base if isinstance(base, dict) else {}),
                **stats,
            }
            merged = cast(PlayerPerformancePayload, merged_dict)
            performances_payloads.append(merged)

        self.populate_review_grid(
            overview_data=overview_payload,
            performances_data=performances_payloads,
            discrepancies=discrepancies,
        )

    def _validate_discrepancy_inputs(
        self,
        updated_overview: dict[str, int],
        updated_performances: dict[int, dict[str, int | float]],
        stat_keys: list[str],
    ) -> list[str]:
        errors = []
        # overview validation
        for k in stat_keys:
            try:
                v = int(updated_overview.get(k, 0))
                if v < 0:
                    errors.append(f"Team {k} must be zero or positive.")
            except (TypeError, ValueError):
                errors.append(f"Team {k} must be a whole number.")
        # per-player validation
        for player_id, upd in updated_performances.items():
            player = self.player_names.get(player_id, f"Player {player_id}")
            for k in stat_keys:
                if k in upd:
                    try:
                        val = int(str(upd[k]).strip())
                        if val < 0:
                            errors.append(f"{player}: {k} must be >= 0.")
                    except (TypeError, ValueError):
                        errors.append(f"{player}: {k} must be a whole number.")
        errors.extend(self._pair_rule_errors(updated_performances))
        return errors

    def _pair_rule_errors(
        self, updated_performances: dict[int, dict[str, int | float]]
    ) -> list[str]:
        """Check the corrected values against the shared stat-pair rules.

        Each player's corrected stats are merged over their buffered performance,
        so a pair involving a stat that is not shown here (assists and passes, for
        example) is still checked. The same rules run on the entry forms.

        Args:
            updated_performances (dict[int, dict[str, int | float]]): Corrected
                stats per player id.

        Returns:
            list[str]: One sentence per broken rule, prefixed with the player.
        """
        _, originals, _ = self.controller.get_match_review_context()
        by_id = {p.get("player_id"): p for p in originals}
        errors: list[str] = []
        for player_id, updates in updated_performances.items():
            merged = {**by_id.get(player_id, {}), **updates}
            player = self.player_names.get(player_id, f"Player {player_id}")
            errors.extend(
                f"{player}: {violation}"
                for violation in outfield_pair_violations(merged)
            )
        return errors

    def _on_cancel_exit_review(self) -> None:
        self.controller.cancel_match_review()
        self.controller.show_frame(self.controller.get_frame_class("MainMenuFrame"))

    def _on_cancel_save_review(self) -> None:
        self.controller.cancel_match_review()
        try:
            self.controller.save_buffered_match(force_save=True)
        except DataDiscrepancyError as e:
            # Only impossible facts survive a force-save: say what they are and
            # redraw the grid so they can be fixed.
            self.show_discrepancy_alert(e)
            self.on_show()
            return
        except Exception as e:
            logger.error(f"Critical error during forced save: {e}", exc_info=True)
            self.show_error("Save Failed", f"An unexpected error occurred: {e}")
            return
        self.controller.show_frame(self.controller.get_frame_class("MatchAddedFrame"))
