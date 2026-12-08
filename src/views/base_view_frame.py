"""Shared base view infrastructure for form-driven CustomTkinter screens.

This module defines `BaseViewFrame`, the common superclass for most view
frames in Gaffer's Clipboard. It consolidates cross-cutting UI concerns that
would otherwise be repeated in each screen, including main-menu navigation,
semantic button styling, popup routing, responsive label wrapping, and common
input validation.

Primary responsibilities:
- Provide a typed controller/theme boundary for MVC-safe interactions.
- Coordinate unsaved-work checks before navigation transitions.
- Expose alert helpers with consistent styling and interaction behavior.
- Generate standard label-and-entry rows backed by `ctk.StringVar` values.
- Supply hard and soft validation helpers for common form inputs.

Design notes:
- Feature frames are expected to compose domain-specific UI behavior on top of
    this base class rather than duplicating generic layout and validation code.
- Validation concerns stay in the UI layer, while persistence and schema
    enforcement remain delegated to controller and service boundaries.
"""

import logging
import tkinter as tk
from datetime import datetime
from typing import Any, Literal, get_args

import customtkinter as ctk

from src.contracts.ui import (
    AlertOption,
    AppearanceFloorControllerProtocol,
    AttributeHistoryDateControllerProtocol,
    BaseViewControllerProtocol,
    BaseViewThemeProtocol,
    CareerDetailsControllerProtocol,
    FinancialHistoryDateControllerProtocol,
    InjuryDateFloorControllerProtocol,
    LatestMatchDateControllerProtocol,
    LoadProblemsControllerProtocol,
    MatchSaveControllerProtocol,
    RepeatedSnapshotControllerProtocol,
    SuspensionDateFloorControllerProtocol,
    WarningValue,
    WidthEventProtocol,
)
from src.exceptions import DataDiscrepancyError
from src.schemas import (
    ATTRIBUTE_RATING_MAX,
    ATTRIBUTE_RATING_MIN,
    CAREER_HALF_LENGTH_MAX,
    CAREER_HALF_LENGTH_MIN,
    PLAYER_AGE_MAX,
    PLAYER_AGE_MIN,
    PLAYER_WEIGHT_MAX,
    PLAYER_WEIGHT_MIN,
    CareerMetadata,
    PositionType,
)
from src.utils import (
    MATCH_CROSS_SEASON_MAX_DAYS_AFTER,
    MATCH_SAME_SEASON_MAX_DAYS_AFTER,
    is_before_reference,
    is_consecutive_season,
    max_days_after_latest_match,
    normalize_height,
    normalize_season,
    parse_in_game_date_string,
)
from src.views.widgets.custom_alert import CustomAlert

logger = logging.getLogger(__name__)

# In-game date plausibility tolerances, in days, keyed by what kind of record
# is being dated. These only drive soft confirmation warnings (see
# `soft_validate`), never a hard block. Matches happen roughly weekly, so a
# large gap is suspicious; attribute/financial snapshots are often updated
# once a season, so they get a wider allowance. Injuries and suspensions
# aren't tied to this kind of cadence at all (see `_check_injury_date_floor`
# and `_check_suspension_date_floor` for those checks instead).
type DateReferenceKind = Literal["match", "attribute", "financial", "sell"]

SNAPSHOT_DATE_MAX_DAYS_AFTER = 365

_VALID_POSITIONS: frozenset[str] = frozenset(get_args(PositionType))

# Match and sell dates are checked against the latest match with a season-aware
# allowance (see `max_days_after_latest_match`); the cross-season value here is
# only the default before that refinement.
_REFERENCE_TOLERANCE_DAYS: dict[DateReferenceKind, int] = {
    "match": MATCH_CROSS_SEASON_MAX_DAYS_AFTER,
    "attribute": SNAPSHOT_DATE_MAX_DAYS_AFTER,
    "financial": SNAPSHOT_DATE_MAX_DAYS_AFTER,
    "sell": MATCH_CROSS_SEASON_MAX_DAYS_AFTER,
}


class BaseViewFrame(ctk.CTkFrame):
    """Shared parent frame for navigation and data-entry oriented views.

    Subclasses inherit common fonts, theme access, alert routing, and
    unsaved-work safeguards, then add only screen-specific controls and
    workflows. This keeps feature views focused on their domain logic while
    preserving consistent UX patterns across the application.

    Key capabilities:
    - Main-menu navigation with optional unsaved-work confirmation.
    - Semantic style hooks for submit and remove actions.
    - Responsive wraplength registration for long instructional labels.
    - Utility constructors for labeled data-entry rows.
    - Hard and soft validation helpers for frequently used input types.
    """

    _show_main_menu_nav = True

    def __init__(
        self,
        parent: ctk.CTkFrame,
        controller: BaseViewControllerProtocol,
        theme: BaseViewThemeProtocol,
    ) -> None:
        """Initialize the BaseViewFrame layout and common UI elements.

        Configure shared frame state, font references, responsive wrapping
        bindings, and optional main-menu navigation controls.

        Args:
            parent (ctk.CTkFrame): The parent container widget.
            controller (BaseViewControllerProtocol): The main application controller.
            theme (BaseViewThemeProtocol): The application's theme configuration.
        """
        super().__init__(parent)
        self.controller: BaseViewControllerProtocol = controller
        self.theme: BaseViewThemeProtocol = theme
        self.fonts: dict[str, ctk.CTkFont] = self.controller.dynamic_fonts

        self.data_vars: dict[str, ctk.StringVar] = {}
        self._dismissed_warnings: list[tuple[str, WarningValue]] = []

        # Stores tuples of (widget_instance, width_ratio)
        self._wrapping_widgets: list[tuple[ctk.CTkLabel, float]] = []

        self.bind("<Configure>", self._apply_dynamic_wraps)

        if self._show_main_menu_nav:
            self._main_menu_button = ctk.CTkButton(
                self,
                text="← Main Menu",
                font=self.fonts["button"],
                command=self._on_main_menu_press,
            )
            self._main_menu_button.place(x=10, y=10)
            # Capture defaults so we can temporarily toggle visible fg on hover
            try:
                self._main_menu_button_default_fg: str | None = (
                    self._main_menu_button.cget("fg_color")
                )
            except Exception:
                self._main_menu_button_default_fg: str | None = None
            try:
                self._main_menu_button_default_hover: str | None = (
                    self._main_menu_button.cget("hover_color")
                )
            except Exception:
                self._main_menu_button_default_hover: str | None = None

            # Ensure hover state is always set; refresh on enter/leave
            self._main_menu_button.bind("<Enter>", self._on_main_menu_enter)
            self._main_menu_button.bind("<Leave>", self._on_main_menu_leave)
            self._refresh_main_menu_button_style()

    def style_submit_button(self, button: ctk.CTkButton) -> None:
        """Apply semantic hover styling for submit-action buttons.

        Args:
            button (ctk.CTkButton): Button widget to style.
        """
        button.configure(hover_color=self.theme.semantic_colors.submit_hover)

    def style_remove_button(self, button: ctk.CTkButton) -> None:
        """Apply semantic hover styling for remove-action buttons.

        Args:
            button (ctk.CTkButton): Button widget to style.
        """
        button.configure(hover_color=self.theme.semantic_colors.remove_hover)

    def _refresh_main_menu_button_style(self) -> None:
        """Refresh main-menu hover color based on unsaved-work state.

        Chooses a warning-style hover color when there is unsaved session data;
        otherwise uses the standard accent hover color.
        """
        if not self._show_main_menu_nav or not hasattr(self, "_main_menu_button"):
            return
        # Resolve safe color fallbacks in case theme entries are missing
        sc: BaseViewThemeProtocol = self.theme.semantic_colors
        accent: str = getattr(sc, "accent", "#00bfff")
        unsaved: str = getattr(
            sc, "unsaved_nav_hover", getattr(sc, "warning", "#ffcc00")
        )

        hover_color: str = (
            unsaved if self.controller.has_unsaved_work() else accent
        ) or accent

        try:
            self._main_menu_button.configure(hover_color=hover_color)
        except Exception:
            # Best-effort: ignore if widget doesn't accept hover_color on this platform
            logger.debug(
                "Could not configure main menu button hover color", exc_info=True
            )

    def _on_main_menu_enter(self, _event: tk.Event | None = None) -> None:
        """Apply a visible foreground color when the cursor enters navigation.

        Uses unsaved-work semantics to choose either warning or accent color.

        Args:
            _event (tk.Event | None, optional): Tkinter event payload for the
                enter binding.
        """
        sc: BaseViewThemeProtocol = self.theme.semantic_colors
        accent: str = getattr(sc, "accent", "#00bfff")
        unsaved: str = getattr(
            sc, "unsaved_nav_hover", getattr(sc, "warning", "#ffcc00")
        )
        fg: str = (unsaved if self.controller.has_unsaved_work() else accent) or accent
        try:
            self._main_menu_button.configure(fg_color=fg)
        except Exception:
            logger.debug(
                "Could not set main menu button fg_color on enter", exc_info=True
            )

    def _on_main_menu_leave(self, _event: tk.Event | None = None) -> None:
        """Restore the main-menu button foreground color on cursor leave.

        Args:
            _event (tk.Event | None, optional): Tkinter event payload for the
                leave binding.
        """
        try:
            if getattr(self, "_main_menu_button_default_fg", None) is not None:
                self._main_menu_button.configure(
                    fg_color=self._main_menu_button_default_fg
                )
        except Exception:
            logger.debug(
                "Could not restore main menu button fg_color on leave", exc_info=True
            )

    def refresh_semantic_styles(self) -> None:
        """Re-apply semantic styling for shared navigation controls."""
        self._refresh_main_menu_button_style()

    # --- Dynamic Wrapping for Responsiveness ---
    def register_wrapping_widget(
        self, widget: ctk.CTkLabel, width_ratio: float = 0.8
    ) -> None:
        """Register a label for automatic wraplength updates on resize.

        Args:
            widget (ctk.CTkLabel): Label widget whose wraplength should scale.
            width_ratio (float): Portion of frame width used for wraplength.
                Defaults to 0.8.
        """
        self._wrapping_widgets.append((widget, width_ratio))

    def _apply_dynamic_wraps(self, event: WidthEventProtocol) -> None:
        """Update registered label wraplengths in response to resize events.

        Args:
            event (WidthEventProtocol): Configure event containing current
                frame width.
        """
        if event.width > 100 and self._wrapping_widgets:
            for widget, ratio in self._wrapping_widgets:
                try:
                    dynamic_limit = int(event.width * ratio)
                    widget.configure(wraplength=dynamic_limit)
                except Exception as e:
                    logger.debug(f"Error applying dynamic wrap to widget {widget}: {e}")

    # --- Navigation ---
    def _on_main_menu_press(self) -> None:
        """Handle navigation back to the main menu with unsaved-work safeguards.

        Shows a confirmation warning when staged data exists, clears session
        buffers on confirmation, and routes the user to `MainMenuFrame`.
        """
        if self.controller.has_unsaved_work():
            result = self.show_warning(
                title="Unsaved Work",
                message=(
                    "You have unsaved work in progress. Returning to the main "
                    "menu will discard it.\n\nAre you sure you want to continue?"
                ),
                options=["Yes, Discard It", "No, Stay Here"],
            )
            if result != "Yes, Discard It":
                self._refresh_main_menu_button_style()
                return
            self.controller.clear_session_buffers()
            self._refresh_main_menu_button_style()

        self.controller.show_frame(self.controller.get_frame_class("MainMenuFrame"))

    # --- Popup Managers ---
    def show_info(
        self,
        title: str,
        message: str,
        options: list[AlertOption] | None = None,
    ) -> str | None:
        """Display an informational alert dialog.

        The `options` argument supports label-only entries and hover-color
        overrides for individual buttons. Supported option shapes:
        - `"Undo"`
        - `(label, hover_color)`
        - `{'label': ..., 'hover_color': ...}`

        When an option does not provide a custom hover color, the dialog uses
        the alert's semantic accent color as the fallback hover color.

        Args:
            title (str): Alert title text.
            message (str): Alert body text.
            options (list[AlertOption] | None): Optional button definitions
                for custom actions.

        Returns:
            str | None: The selected option label, or None when no selection is
            returned by the dialog.
        """
        alert = CustomAlert(
            parent=self,
            theme=self.theme,
            fonts=self.fonts,
            title=title,
            message=message,
            alert_type="info",
            options=options,
        )
        return alert.get_result()

    def show_error(self, title: str, message: str) -> None:
        """Display a blocking error alert dialog.

        Args:
            title (str): Alert title text.
            message (str): Alert body text.
        """
        CustomAlert(
            parent=self,
            theme=self.theme,
            fonts=self.fonts,
            title=title,
            message=message,
            alert_type="error",
        )

    def show_success(self, title: str, message: str, timeout: int = 2) -> None:
        """Display a success alert that automatically closes after a timeout.

        Args:
            title (str): Alert title text.
            message (str): Alert body text.
            timeout (int): Auto-close duration in seconds. Defaults to 2.
        """
        CustomAlert(
            parent=self,
            theme=self.theme,
            fonts=self.fonts,
            title=title,
            message=message,
            alert_type="success",
            success_timeout=timeout,
        )

    def show_warning(
        self, title: str, message: str, options: list[str] | None = None
    ) -> str | None:
        """Display a warning alert dialog.

        Args:
            title (str): Alert title text.
            message (str): Alert body text.
            options (list[str] | None): Optional button labels for custom actions.

        Returns:
            str | None: The selected option label, or None when no selection is
            returned by the dialog.
        """
        alert = CustomAlert(
            parent=self,
            theme=self.theme,
            fonts=self.fonts,
            title=title,
            message=message,
            alert_type="warning",
            options=options,
        )
        return alert.get_result()

    def prompt_similar_name(
        self, kind: str, name: str, suggestions: list[str]
    ) -> str | None:
        """Ask whether a typed name should be swapped for a similar existing one.

        Args:
            kind (str): What the name is, e.g. "Team" or "Competition".
            name (str): The name the user typed.
            suggestions (list[str]): Similar existing names, best first.

        Returns:
            str | None: The suggested existing name if the user picked it, or
            None to keep the name as typed (including a dismissed dialog).
        """
        suggestion = suggestions[0]
        use_label = f"Use {suggestion}"
        choice = self.show_warning(
            title=f"Did You Mean This {kind}?",
            message=(
                f"'{name}' is new, but it looks very similar to the existing "
                f"{kind.lower()} '{suggestion}'.\n\n"
                f"Use '{suggestion}' instead?"
            ),
            options=[use_label, "Keep as typed"],
        )
        return suggestion if choice == use_label else None

    def show_discrepancy_alert(
        self, error: DataDiscrepancyError
    ) -> tuple[Literal["force", "review", "back", "remove"], int | None]:
        """Tell the user what is wrong with a match and ask what to do.

        Three kinds of finding can be listed. Impossible facts cannot be saved at
        all: the user can review the stats, or (for a player who was not at the
        club) remove that player from the match or go back. Team totals that do not
        match the players' sums can be force-saved or reviewed. Unusual facts on
        their own (an own goal, an injury, a possible duplicate match) can be saved
        anyway or the user can go back.

        Args:
            error (DataDiscrepancyError): The findings raised by the match save.

        Returns:
            tuple: The chosen action (`force`, `review`, `back` or `remove`) and,
            for `remove`, the id of the player to remove from the match.
        """
        sections: list[str] = []
        if error.impossible:
            sections.append(
                "These cannot be right and must be corrected before saving:\n"
                + "\n".join(f"- {line}" for line in error.impossible)
            )
        if error.discrepancies:
            lines: list[str] = []
            for stat, details in error.discrepancies.items():
                expected = details.get("expected", 0)
                actual = details.get("actual", 0)
                strict = bool(details.get("strict", True))
                severity = "strict" if strict else "warning"
                label = stat.replace("_", " ").title()
                lines.append(
                    f"- {label}: team total = {expected}, "
                    f"player sum = {actual} ({severity})"
                )
            sections.append(
                "Team totals do not match the sum of scanned outfield player "
                "statistics:\n" + "\n".join(lines)
            )
        if error.anomalies:
            sections.append(
                "Please check:\n" + "\n".join(f"- {line}" for line in error.anomalies)
            )

        body = "\n\n".join(sections) or "- No details available."
        if error.impossible:
            return self._ask_about_impossible(error, body)
        if error.discrepancies:
            result = self.show_warning(
                title="Stat Discrepancies Found",
                message=(
                    f"{body}\n\nSelect 'Force Save Match' to continue anyway, or "
                    "'Review Match Data' to correct the entries."
                ),
                options=["Force Save Match", "Review Match Data"],
            )
            return ("force" if result == "Force Save Match" else "review"), None
        result = self.show_warning(
            title="Check This Match",
            message=f"{body}\n\nSave the match anyway?",
            options=["Save Anyway", "Go Back"],
        )
        return ("force" if result == "Save Anyway" else "back"), None

    def _ask_about_impossible(
        self, error: DataDiscrepancyError, body: str
    ) -> tuple[Literal["review", "back", "remove"], int | None]:
        """Ask what to do about facts that make the match impossible to save.

        A player who was not at the club can be removed from this match; stats that
        cannot be right are corrected on the review screen. Returns the choice.
        """
        removals = {
            f"Remove {name} from this match": player_id
            for player_id, name in error.unavailable.items()
        }
        needs_review = len(error.impossible) > len(error.unavailable)
        options = list(removals)
        if needs_review or not removals:
            options.append("Review Match Data")
        if removals:
            options.append("Go Back")
        advice = (
            "Remove the player from this match, or go back and correct the "
            "player's club history (for example the date they were signed or "
            "loaned in)."
            if removals
            else "Open the review screen to correct the entries."
        )
        result = self.show_warning(
            title="Match Can't Be Saved Yet",
            message=f"{body}\n\n{advice}",
            options=options,
        )
        if result in removals:
            return "remove", removals[result]
        if result == "Go Back":
            return "back", None
        return "review", None

    def handle_match_discrepancy(self, error: DataDiscrepancyError) -> None:
        """Resolve a match save that was stopped by a `DataDiscrepancyError`.

        Shows the findings and then force-saves, opens the review screen, removes
        a player who was not at the club, or stays, as the user chooses. A save that
        is refused again (an impossible fact found at the final check) is shown the
        same way instead of failing.

        Args:
            error (DataDiscrepancyError): The findings raised by the match save.
        """
        logger.warning(
            "Match discrepancy: discrepancies=%s anomalies=%s impossible=%s",
            error.discrepancies,
            error.anomalies,
            error.impossible,
        )
        action, player_id = self.show_discrepancy_alert(error)
        if action == "back":
            return
        if not isinstance(self.controller, MatchSaveControllerProtocol):
            self.controller.show_frame(
                self.controller.get_frame_class("MatchReviewFrame")
            )
            return
        if action == "review":
            self.controller.show_frame(
                self.controller.get_frame_class("MatchReviewFrame")
            )
            return
        self._save_after_choice(
            force_save=action == "force",
            remove_player_id=player_id if action == "remove" else None,
        )

    def _save_after_choice(
        self, *, force_save: bool, remove_player_id: int | None = None
    ) -> None:
        """Save the staged match after the user chose to, or removed a player.

        Args:
            force_save (bool): Whether to save past the overridable findings.
            remove_player_id (int | None): A player to drop from the match first.

        Findings that appear again are handed back to `handle_match_discrepancy`.
        """
        if not isinstance(self.controller, MatchSaveControllerProtocol):
            return
        if remove_player_id is not None:
            self.controller.remove_player_from_buffer(remove_player_id)
        try:
            self.controller.save_buffered_match(force_save=force_save)
            self.controller.show_frame(
                self.controller.get_frame_class("MatchAddedFrame")
            )
        except DataDiscrepancyError as again:
            self.handle_match_discrepancy(again)
        except Exception as save_error:
            logger.error("Error while saving the match: %s", save_error, exc_info=True)
            self.show_error(
                "Error Saving Match",
                (
                    "An error occurred while saving the match data: "
                    f"\n{save_error!s}\n\nPlease try again."
                ),
            )

    def report_load_problems(self) -> None:
        """Tell the user about saved data that could not be read, if there is any.

        Rows that fail validation are left out of what the app shows but stay on
        disk untouched; without this notice the user would see fewer players or
        matches with no explanation. Call after a career has been activated.
        """
        if not isinstance(self.controller, LoadProblemsControllerProtocol):
            return
        problems = self.controller.get_load_problems()
        if not problems:
            return
        self.show_warning(
            title="Some Saved Data Could Not Be Read",
            message=(
                "Part of this career's saved data could not be read, so it is not "
                "shown:\n\n"
                + "\n\n".join(f"- {problem}" for problem in problems)
                + "\n\nNothing has been changed or deleted: the file is kept exactly "
                "as it is. When you save, a backup (.bak) of the file as it was is "
                "kept beside it."
            ),
        )

    def show_rule_violations(
        self, violations: list[str], title: str = "Invalid stat pairs"
    ) -> bool:
        """Warn about stats that cannot be true together, if there are any.

        Args:
            violations (list[str]): Sentences from the `src.utils` stat-rule checks.
            title (str): Dialog title.

        Returns:
            bool: True when there are no violations; False after warning about them.
        """
        if not violations:
            return True
        self.show_warning(
            title=title,
            message=(
                "The following stats are inconsistent: \n\n"
                + "\n".join(f"- {violation}" for violation in violations)
                + "\n\nPlease correct these before proceeding."
            ),
        )
        return False

    # --- UI Generators ---
    def create_data_row(
        self,
        parent_widget: ctk.CTkBaseClass,
        index: int,
        stat_key: str,
        stat_label: str,
        target_dict: dict[str, ctk.StringVar],
        label_col: int = 1,
        entry_col: int = 2,
        entry_width: int = 140,
    ) -> ctk.CTkEntry:
        """Create a row in the UI for a specific stat, with a label and entry field.

        Creates and grids a label plus a bound entry widget, then stores the
        entry variable in `target_dict` under `stat_key`.

        Args:
            parent_widget (ctk.CTkBaseClass): Parent widget to which the row
                will be added.
            index (int): The row index for grid placement.
            stat_key (str): The key used to store the stat value in data_vars.
            stat_label (str): The label text to display for the stat.
            target_dict (dict[str, ctk.StringVar]): Destination mapping for the
                created entry variable.
            label_col (int): Grid column for the label. Defaults to 1.
            entry_col (int): Grid column for the entry. Defaults to 2.
            entry_width (int): Entry width in pixels. Defaults to 140.

        Returns:
            ctk.CTkEntry: The created entry, for callers that need to configure it.
        """
        label = ctk.CTkLabel(parent_widget, text=stat_label, font=self.fonts["body"])
        label.grid(row=index, column=label_col, sticky="w", padx=5, pady=5)

        entry_var = ctk.StringVar(value="")
        target_dict[stat_key] = entry_var
        entry = ctk.CTkEntry(
            parent_widget,
            textvariable=entry_var,
            width=entry_width,
            font=self.fonts["body"],
        )
        entry.grid(row=index, column=entry_col, sticky="ew", pady=5, padx=5)
        return entry

    # --- Validation Helpers ---
    def check_missing_fields(
        self,
        data: dict[str, Any],
        key_to_label: dict[str, str],
        required_keys: list[str] | None = None,
        zero_invalid_keys: list[str] | None = None,
    ) -> bool:
        """Validate that required keys are present and non-empty.

        Optionally treats zero-like values as invalid for selected fields and
        surfaces a warning dialog listing all missing or invalid inputs.

        Args:
            data (dict[str, Any]): Input mapping to validate.
            key_to_label (dict[str, str]): Display labels keyed by data field.
            required_keys (list[str] | None): Specific keys to enforce. Defaults
                to all keys from `key_to_label`.
            zero_invalid_keys (list[str] | None): Keys for which zero-like values
                should be treated as invalid.

        Returns:
            bool: True when validation passes, False when it fails.
        """

        def is_zero_value(value: int | float | str | bool | None) -> bool:
            if value is None:
                return False
            if isinstance(value, bool):
                return False
            if isinstance(value, (int, float)):
                return value == 0

            normalized: str = str(value).strip().lower().replace(",", "")
            if normalized in {"", "none", "null", "n/a"}:
                return False
            try:
                return float(normalized) == 0
            except ValueError:
                return False

        if required_keys is None:
            required_keys: list[str] = list(key_to_label.keys())
        if zero_invalid_keys is None:
            zero_invalid_keys: list[str] = []

        if missing_fields := [
            key
            for key in required_keys
            if (
                key not in data
                or data.get(key) is None
                or not str(data.get(key)).strip()
                or (key in zero_invalid_keys and is_zero_value(data.get(key)))
            )
        ]:
            logger.debug(f"Missing required fields: {missing_fields}")
            missing_fields_text: str = ", ".join(
                key_to_label.get(key, key) for key in missing_fields
            )
            self.show_warning(
                title="Missing Information",
                message=(
                    "The following required fields are missing: "
                    f"{missing_fields_text}. "
                    "Please fill them in before proceeding."
                ),
            )
            return False
        return True

    def validate_attr_range(
        self,
        data: dict[str, Any],
        data_definitions: list[tuple[str, str]],
        min_val: int = ATTRIBUTE_RATING_MIN,
        max_val: int = ATTRIBUTE_RATING_MAX,
    ) -> bool:  # sourcery skip: extract-method
        """Validate numeric attribute values fall within an allowed range.

        Accepts int/float inputs directly and attempts string-to-float parsing
        for textual numeric inputs. Any non-numeric or out-of-range values are
        reported in a warning dialog.

        Args:
            data (dict[str, Any]): Attribute mapping to validate.
            data_definitions (list[tuple[str, str]]): Key/label pairs used for
                user-facing error messages.
            min_val (int): Inclusive minimum accepted value. Defaults to 1.
            max_val (int): Inclusive maximum accepted value. Defaults to 99.

        Returns:
            bool: True when all values are valid, otherwise False.
        """
        invalid_attrs: list[str] = []

        for key, value in data.items():
            if value is None:
                continue

            if isinstance(value, (int, float)):
                numeric_value = float(value)
            elif isinstance(value, str):
                normalized: str = value.strip().replace(",", "")
                if not normalized:
                    continue
                try:
                    numeric_value = float(normalized)
                except ValueError:
                    invalid_attrs.append(key)
                    continue
            else:
                invalid_attrs.append(key)
                continue

            if numeric_value > max_val or numeric_value < min_val:
                invalid_attrs.append(key)

        if invalid_attrs:
            key_to_label: dict[str, str] = dict(data_definitions)
            invalid_labels: list[str] = [
                key_to_label.get(key, key) for key in invalid_attrs
            ]
            invalid_labels_text: str = ", ".join(invalid_labels)
            logger.warning(
                "Validation failed: Invalid or non-numeric attribute values for %s",
                invalid_labels_text,
            )
            self.show_warning(
                title="Invalid Attribute Values",
                message=(
                    "The following attributes have invalid values (must be "
                    f"numeric and between {min_val} and {max_val}): "
                    f"{invalid_labels_text}. "
                    "Please correct them before proceeding."
                ),
            )
            return False
        return True

    def validate_season(self, season: str) -> str | None:
        """Validate and normalize season input to `YY/YY` format.

        Accepts either short form (`24/25`) or long form (`2024/2025`) and
        returns the standardized short representation.

        Args:
            season (str): Raw season string entered by the user.

        Returns:
            str | None: Normalized `YY/YY` season string, or None when invalid.
        """
        normalized = normalize_season(season)
        if normalized is None:
            logger.warning(f"Season validation failed for input: {season.strip()}")
            self.show_warning(
                title="Invalid Season Format",
                message=(
                    "Season must be in the format '24/25' or '2024/2025'. "
                    "Please correct it before proceeding."
                ),
            )
            return None

        if not is_consecutive_season(normalized):
            logger.warning(f"Season is not consecutive years: {normalized}")
            self.show_warning(
                title="Invalid Season",
                message=(
                    f"'{season.strip()}' is not a season: the second year must "
                    "be the year after the first, like '24/25' or '2024/2025'. "
                    "Please correct it before proceeding."
                ),
            )
            return None
        return normalized

    def validate_half_length(
        self,
        half_length: int | None,
        min_length: int = CAREER_HALF_LENGTH_MIN,
        max_length: int = CAREER_HALF_LENGTH_MAX,
    ) -> bool:
        """Validate match half length against supported gameplay bounds.

        Args:
            half_length (int | None): Parsed half length value in minutes.
            min_length (int): Inclusive minimum allowed value. Defaults to 4.
            max_length (int): Inclusive maximum allowed value. Defaults to 20.

        Returns:
            bool: True when value is present and within range, otherwise False.
        """
        if half_length is None:
            logger.warning("Half length validation failed: value is missing")
            self.show_warning(
                title="Invalid Half Length",
                message=(
                    "Half length must be a whole number between "
                    f"{min_length} and {max_length} minutes."
                ),
            )
            return False

        if min_length <= half_length <= max_length:
            return True

        logger.warning(
            "Half length validation failed for value: %s (expected %s-%s)",
            half_length,
            min_length,
            max_length,
        )
        self.show_warning(
            title="Invalid Half Length",
            message=(
                f"Half length must be between {min_length} and {max_length} minutes."
            ),
        )
        return False

    def validate_height(self, height: str) -> str | None:
        """Validate and normalize height input to feet-and-inches format.

        Accepts feet and inches such as `6'2`, `6'2"` or `6ft 2in` (see
        `normalize_height`) with range checks for realistic values.

        Args:
            height (str): Raw height string entered by the user.

        Returns:
            str | None: Normalized height string (`X'Y"`) or None when invalid.
        """
        height = height.strip()
        if (normalized := normalize_height(height)) is not None:
            return normalized

        logger.warning(f"Height validation failed for input: {height}")
        self.show_warning(
            title="Invalid Height Format",
            message=(
                "Height must be feet and inches, for example 6'2, 6'2\" or "
                "6ft 2in (1-8 feet, 0-11 inches). Please correct it before "
                "proceeding."
            ),
        )
        return None

    def validate_position(self, position: str) -> str | None:
        """Validate and normalize a position string against `PositionType`.

        Accepts any casing or surrounding whitespace (e.g. `cam`, ` Cam `) and
        normalizes to the canonical uppercase form (e.g. `CAM`).

        Args:
            position (str): Raw position string entered by the user.

        Returns:
            str | None: Normalized, canonical position code, or None when
            the value doesn't match a recognized position.
        """
        normalized = position.strip().upper()
        if normalized in _VALID_POSITIONS:
            return normalized

        logger.warning(f"Position validation failed for input: {position}")
        self.show_warning(
            title="Invalid Position",
            message=(
                f"'{position}' is not a recognized position. Valid positions: "
                f"{', '.join(sorted(_VALID_POSITIONS))}. "
                "Please correct it before proceeding."
            ),
        )
        return None

    def soft_validate(
        self, warning_key: str, value: WarningValue, title: str, message: str
    ) -> bool:
        """Run an overridable validation warning with per-value dismissal memory.

        If the same `(warning_key, value)` pair has already been acknowledged,
        the check passes silently. Otherwise, the user can confirm the value or
        reject and return to editing.

        Args:
            warning_key (str): Stable identifier for the warning category.
            value (WarningValue): Value being validated and potentially
                remembered.
            title (str): Warning dialog title.
            message (str): Warning dialog body text.

        Returns:
            bool: True when validation is accepted, False when user chooses to fix.
        """
        if (warning_key, value) in self._dismissed_warnings:
            return True

        result = self.show_warning(
            title=title,
            message=message,
            options=["Yes, it's correct", "No, I'll fix it"],
        )
        if result == "Yes, it's correct":
            self._dismissed_warnings.append((warning_key, value))
            return True
        else:
            return False

    def validate_age(
        self,
        age: int | None,
        min_age: int = PLAYER_AGE_MIN,
        max_age: int = PLAYER_AGE_MAX,
    ) -> bool:
        """Hard-validate age against schema-backed bounds.

        Args:
            age (int | None): Age value to validate.
            min_age (int): Lower bound for accepted ages.
            max_age (int): Upper bound for accepted ages.

        Returns:
            bool: True when valid or empty, otherwise False.
        """
        if age is None:
            return True

        if min_age <= age <= max_age:
            return True

        logger.warning(
            "Age validation failed for value: %s (expected %s-%s)",
            age,
            min_age,
            max_age,
        )
        self.show_warning(
            title="Invalid Age",
            message=(
                f"Age must be between {min_age} and {max_age}. "
                "Please correct it before proceeding."
            ),
        )
        return False

    def validate_weight(
        self,
        weight: int | None,
        min_weight: int = PLAYER_WEIGHT_MIN,
        max_weight: int = PLAYER_WEIGHT_MAX,
    ) -> bool:
        """Hard-validate weight against schema-backed bounds.

        Args:
            weight (int | None): Weight in pounds.
            min_weight (int): Lower bound for accepted values.
            max_weight (int): Upper bound for accepted values.

        Returns:
            bool: True when valid or empty, otherwise False.
        """
        if weight is None:
            return True

        if min_weight <= weight <= max_weight:
            return True

        logger.warning(
            "Weight validation failed for value: %s (expected %s-%s)",
            weight,
            min_weight,
            max_weight,
        )
        self.show_warning(
            title="Invalid Weight",
            message=(
                f"Weight must be between {min_weight} and {max_weight} lbs. "
                "Please correct it before proceeding."
            ),
        )
        return False

    def validate_minutes_played(
        self, minutes: int | None, max_minutes: int = 130
    ) -> bool:
        """Soft-validate minutes played for positive and realistic bounds.

        Args:
            minutes (int | None): Minutes played value.
            max_minutes (int): Upper bound for expected match minutes.
                Defaults to 130 (stored minutes reach about 122 with extra time).

        Returns:
            bool: True when valid or user-confirmed, otherwise False.
        """
        if minutes is not None and (minutes > max_minutes or minutes <= 0):
            return self.soft_validate(
                warning_key="minutes_played",
                value=minutes,
                title="Unusual Minutes Played Value",
                message=(
                    f"The minutes played you entered ({minutes}) is outside "
                    f"the typical range of 1-{max_minutes} minutes. "
                    "Are you sure this is correct?"
                ),
            )
        return True

    def validate_xg(self, xg: float | None, max_xg: float = 8.0) -> bool:
        """Soft-validate expected-goals value within plausible bounds.

        Args:
            xg (float | None): xG value to validate.
            max_xg (float): Upper bound for typical xG values. Defaults to 8.0.

        Returns:
            bool: True when valid or user-confirmed, otherwise False.
        """
        if xg is not None and (xg > max_xg or xg < 0):
            return self.soft_validate(
                warning_key="xg",
                value=xg,
                title="Unusual xG Value",
                message=(
                    f"The xG you entered ({xg}) is outside the typical range "
                    f"of 0-{max_xg}. Are you sure this is correct?"
                ),
            )
        return True

    def validate_pair_hard(
        self, data: dict[str, Any], constraints: list[tuple[str, str, str, str]]
    ) -> bool:
        """Hard-validate stat ordering constraints between paired fields.

        Each constraint enforces that value A must be less than or equal to
        value B when both are present.

        Args:
            data (dict[str, Any]): Source mapping containing numeric values.
            constraints (list[tuple[str, str, str, str]]): Constraint tuples in
                the form `(key_a, label_a, key_b, label_b)`.

        Returns:
            bool: True when all constraints pass, otherwise False.
        """
        violations: list[tuple[str, int, str, int]] = []
        for key_a, label_a, key_b, label_b in constraints:
            val_a: int | None = data.get(key_a)
            val_b: int | None = data.get(key_b)
            if val_a is not None and val_b is not None and val_a > val_b:
                violations.append((label_a, val_a, label_b, val_b))

        if violations:
            self.show_warning(
                title="Invalid stat pairs",
                message="The following stat pairs are inconsistent: \n\n"
                + "\n".join(
                    f"- {label_a} ({val_a}) should not be greater than "
                    f"{label_b} ({val_b})"
                    for label_a, val_a, label_b, val_b in violations
                )
                + "\n\nPlease correct these before proceeding.",
            )
            return False
        return True

    def validate_stat_max(
        self, data: dict[str, Any], stat_key: str, stat_label: str, max_value: int
    ) -> bool:
        """Soft-validate that a single stat does not exceed a threshold.

        Args:
            data (dict[str, Any]): Source mapping containing the target stat.
            stat_key (str): Data key for the stat value.
            stat_label (str): User-facing label used in warning text.
            max_value (int): Upper bound for typical values.

        Returns:
            bool: True when valid or user-confirmed, otherwise False.
        """
        value: int | None = data.get(stat_key)
        if value is not None and value > max_value:
            return self.soft_validate(
                warning_key=stat_key,
                value=value,
                title=f"Unusually High {stat_label}",
                message=(
                    f"The {stat_label} you entered ({value}) is unusually high "
                    f"(greater than {max_value}).\n"
                    "Are you sure this is correct?"
                ),
            )
        return True

    def validate_in_game_date(
        self,
        date_str: str,
        disallow_older_than_last: bool = False,
        reference_kind: DateReferenceKind | None = None,
        player_name: str | None = None,
        player_id: int | None = None,
        check_injury_floor: bool = False,
        check_suspension_floor: bool = False,
        check_career_floor: bool = True,
        check_appearance_floor: bool = False,
    ) -> bool:
        """Validate in-game date format and sense-check it against known history.

        Accepts `dd/mm/yy`, `dd/mm/yyyy`, and ISO formats. Beyond format
        checking, this performs up to five additional passes:

        1. If `disallow_older_than_last` is set, hard-blocks a date earlier
           than the latest stored match date (match entries only).
        2. If `reference_kind` is given, soft-warns (with an overridable
           confirmation dialog) when the date is implausibly far after the
           relevant reference date for that kind of record — e.g. a player's
           previous attribute snapshot, or the latest match. For attribute and
           financial entries it also soft-warns when the date is *before* the
           player's previous snapshot (a back-dated entry would not become their
           current one).
        3. If `check_injury_floor` is set, soft-warns when the date is before
           the player's last injury (or, absent any, before they existed in
           the save) — injuries (unlike attribute/financial snapshots) have no
           regular cadence, so a "too long since" check doesn't apply here.
        4. If `check_suspension_floor` is set, soft-warns when the date is
           before the player's last suspension (or, absent any, before they
           existed in the save) — same rationale as the injury floor check.
        5. Unless `check_career_floor` is False, soft-warns when the date
           predates the active career's starting season.
        6. If `check_appearance_floor` is set, soft-warns when the date is before
           the player's last saved match appearance (a player cannot be sold, or
           sent out on loan, before a match they then played in).

        Args:
            date_str (str): The user-provided date string.
            disallow_older_than_last (bool): If True, block dates earlier than
                the latest stored match date.
            reference_kind (DateReferenceKind | None): The kind of record being
                dated, used to pick the right plausibility reference and
                tolerance. None skips the plausibility check entirely.
            player_name (str | None): Display name of the player this date
                concerns, used in warning messages.
            player_id (int | None): Id of the player this date concerns, when
                `reference_kind` needs player-specific history (attribute,
                financial), or `check_injury_floor`/`check_suspension_floor`
                is set. None (a new player) has no history to compare with.
            check_injury_floor (bool): If True, warn when the date is before
                the player's most recent injury or earliest attribute snapshot.
            check_suspension_floor (bool): If True, warn when the date is
                before the player's most recent suspension or earliest
                attribute snapshot.
            check_appearance_floor (bool): If True, warn when the date is before
                the player's last saved match appearance.
            check_career_floor (bool): If True, warn when the date predates the
                active career's starting season.

        Returns:
            bool: True if valid (and the user confirmed any warnings),
            otherwise False.
        """
        date_str = date_str.strip()
        parsed = self._parse_in_game_date_input(date_str)
        if parsed is None:
            return False

        if disallow_older_than_last and not self._check_not_older_than_last_match(
            date_str, parsed
        ):
            return False

        if reference_kind is not None and not self._check_date_plausibility(
            date_str, parsed, reference_kind, player_name, player_id
        ):
            return False

        if reference_kind is not None and not self._check_not_before_last_snapshot(
            date_str, parsed, reference_kind, player_name, player_id
        ):
            return False

        if check_injury_floor and not self._check_injury_date_floor(
            date_str, parsed, player_name, player_id
        ):
            return False

        if check_suspension_floor and not self._check_suspension_date_floor(
            date_str, parsed, player_name, player_id
        ):
            return False

        if check_appearance_floor and not self._check_appearance_floor(
            date_str, parsed, player_name, player_id
        ):
            return False

        return not check_career_floor or self._check_career_floor(date_str, parsed)

    def _parse_in_game_date_input(self, date_str: str) -> datetime | None:
        """Parse a UI-entered in-game date, showing a warning on failure.

        Args:
            date_str (str): The already-stripped user-provided date string.

        Returns:
            datetime | None: The parsed date, or None (with a warning shown)
            if the string doesn't match a supported format.
        """
        try:
            return parse_in_game_date_string(date_str)
        except ValueError:
            logger.warning(f"Date validation failed for input: {date_str}")
            self.show_warning(
                title="Invalid Date Format",
                message=(
                    "The 'In-game Date' field must be in the format dd/mm/yy "
                    "or dd/mm/yyyy. Please correct it before proceeding."
                ),
            )
            return None

    def _check_not_older_than_last_match(self, date_str: str, parsed: datetime) -> bool:
        """Hard-block a date earlier than the latest stored match date.

        Args:
            date_str (str): The original user-provided date string, for
                messaging.
            parsed (datetime): The parsed date being validated.

        Returns:
            bool: False (with a warning shown) if a later match is already on
            record, otherwise True.
        """
        latest: datetime | None = None
        try:
            if isinstance(self.controller, LatestMatchDateControllerProtocol):
                latest = self.controller.get_latest_match_in_game_date()
        except Exception as e:
            logger.debug(f"Could not retrieve latest match date for validation: {e}")

        if latest is not None and parsed < latest:
            self.show_warning(
                title="Date Earlier Than Last Match",
                message=(
                    f"The date you entered ({date_str}) is earlier than "
                    "the most recent stored match "
                    f"({latest.strftime('%d/%m/%y')}).\n\n"
                    "Please enter a date on or after the most recent match date."
                ),
            )
            return False
        return True

    def _resolve_plausibility_reference(
        self,
        reference_kind: DateReferenceKind,
        player_name: str | None,
        player_id: int | None,
    ) -> tuple[datetime | None, str]:
        """Resolve the comparison date and label used for a plausibility check.

        Player-specific history is preferred when `reference_kind` calls for
        it and the controller supports the relevant optional capability;
        otherwise falls back to the latest stored match date.

        Args:
            reference_kind (DateReferenceKind): The kind of record being dated.
            player_name (str | None): Display name of the player, for the label.
            player_id (int | None): Id of the player this date concerns, if any.

        Returns:
            tuple[datetime | None, str]: The reference date (None if
            unavailable) and a human-readable label describing it.
        """
        reference, label = self._player_snapshot_reference(
            reference_kind, player_name, player_id
        )

        if reference is None:
            if isinstance(self.controller, LatestMatchDateControllerProtocol):
                reference = self.controller.get_latest_match_in_game_date()
            label = "the most recent match"

        return reference, label

    def _player_snapshot_reference(
        self,
        reference_kind: DateReferenceKind,
        player_name: str | None,
        player_id: int | None,
    ) -> tuple[datetime | None, str]:
        """Find the date of the player's previous snapshot of this kind.

        Args:
            reference_kind (DateReferenceKind): The kind of record being dated.
            player_name (str | None): Display name of the player, for the label.
            player_id (int | None): Id of the player this date concerns, if any.

        Returns:
            tuple[datetime | None, str]: The previous snapshot's in-game date and a
            label for it, or (None, "") when the kind is not a player snapshot, the
            player is new, or the controller cannot supply it.
        """
        if player_id is None:
            return None, ""
        name = player_name or "the player"
        if reference_kind == "attribute" and isinstance(
            self.controller, AttributeHistoryDateControllerProtocol
        ):
            return (
                self.controller.get_last_attribute_update_date(player_id),
                f"{name}'s last attribute update",
            )
        if reference_kind == "financial" and isinstance(
            self.controller, FinancialHistoryDateControllerProtocol
        ):
            return (
                self.controller.get_last_financial_reference_date(player_id),
                f"{name}'s last financial or attribute update",
            )
        return None, ""

    def confirm_new_attribute_snapshot(self) -> bool:
        """Soft-warn when the buffered attributes repeat the player's latest update.

        Saving the same screen twice leaves two identical snapshots on one in-game
        date. Call after the attributes are buffered and before saving.

        Returns:
            bool: True when the update is new (or the controller can't tell) or the
            user confirmed saving it anyway, False if they chose to go back.
        """
        if not isinstance(self.controller, RepeatedSnapshotControllerProtocol):
            return True
        repeated = self.controller.describe_repeated_attribute_snapshot()
        if repeated is None:
            return True
        return self.soft_validate(
            warning_key="attribute_snapshot_repeat",
            value=repeated,
            title="Same As Last Update",
            message=(
                f"These attributes are identical to the last update saved for "
                f"{repeated}. Saving again adds a duplicate entry."
                "\n\nSave it anyway?"
            ),
        )

    def _check_not_before_last_snapshot(
        self,
        date_str: str,
        parsed: datetime,
        reference_kind: DateReferenceKind,
        player_name: str | None,
        player_id: int | None,
    ) -> bool:
        """Soft-warn when a snapshot is dated before the player's previous one.

        A back-dated entry does not become the player's current one (the latest
        by in-game date is), and a blank financial field would take its value
        from an older entry; usually the year was mistyped.

        Args:
            date_str (str): The original user-provided date string, for messaging.
            parsed (datetime): The parsed date being validated.
            reference_kind (DateReferenceKind): The kind of record being dated.
            player_name (str | None): Display name of the player, for messages.
            player_id (int | None): Id of the player this date concerns, if any.

        Returns:
            bool: True if not earlier than the previous snapshot (or there is none)
            or the user confirmed the warning, False if they chose to fix it.
        """
        reference, label = self._player_snapshot_reference(
            reference_kind, player_name, player_id
        )
        if not is_before_reference(parsed, reference) or reference is None:
            return True

        return self.soft_validate(
            warning_key="in_game_date_before_last_snapshot",
            value=(reference_kind, player_id, date_str),
            title="Date Before Last Update",
            message=(
                f"The date you entered ({date_str}) is before {label} "
                f"({reference.strftime('%d/%m/%y')}).\n\n"
                "An entry dated earlier than the last one won't count as the "
                "player's current details. Did you mean a later date?"
            ),
        )

    def _check_date_plausibility(
        self,
        date_str: str,
        parsed: datetime,
        reference_kind: DateReferenceKind,
        player_name: str | None,
        player_id: int | None,
    ) -> bool:
        """Soft-warn when a date is implausibly far after its reference date.

        Args:
            date_str (str): The original user-provided date string, for
                messaging.
            parsed (datetime): The parsed date being validated.
            reference_kind (DateReferenceKind): The kind of record being dated.
            player_name (str | None): Display name of the player, for messages.
            player_id (int | None): Id of the player this date concerns, if any.

        Returns:
            bool: True if within tolerance or the user confirmed the warning,
            False if the user chose to fix the date.
        """
        reference, label = self._resolve_plausibility_reference(
            reference_kind, player_name, player_id
        )
        if reference is None:
            return True

        max_days = _REFERENCE_TOLERANCE_DAYS[reference_kind]
        season_note = ""
        if reference_kind in ("match", "sell"):
            max_days = max_days_after_latest_match(reference, parsed)
            if max_days == MATCH_SAME_SEASON_MAX_DAYS_AFTER:
                season_note = " in the same season"
        if (parsed - reference).days <= max_days:
            return True

        return self.soft_validate(
            warning_key="in_game_date_plausibility",
            value=(reference_kind, player_id, date_str),
            title="Unusual In-Game Date",
            message=(
                f"The date you entered ({date_str}) is more than {max_days} days "
                f"after {label}{season_note} ({reference.strftime('%d/%m/%y')}).\n\n"
                "Did you mean to enter a different date?"
            ),
        )

    def _check_history_date_floor(
        self,
        *,
        date_str: str,
        parsed: datetime,
        floor: datetime | None,
        warning_key: str,
        title: str,
        floor_description: str,
    ) -> bool:
        """Soft-warn when a date is before a given player-history floor date.

        Shared by per-record-kind floor checks (injury, suspension) so the
        comparison and warning-dialog logic isn't duplicated per kind.

        Args:
            date_str (str): The original user-provided date string, for
                messaging.
            parsed (datetime): The parsed date being validated.
            floor (datetime | None): The floor date to compare against, or
                None if unavailable (in which case this always passes).
            warning_key (str): Unique soft-validate warning key for this check.
            title (str): Dialog title for the warning.
            floor_description (str): Human-readable description of what the
                floor date represents, used in the warning message.

        Returns:
            bool: True if on/after the floor (or unavailable) or the user
            confirmed the warning, False if the user chose to fix it.
        """
        if floor is None or parsed >= floor:
            return True

        return self.soft_validate(
            warning_key=warning_key,
            value=(date_str, floor_description),
            title=title,
            message=(
                f"The date you entered ({date_str}) is before {floor_description} "
                f"({floor.strftime('%d/%m/%y')}).\n\n"
                "Are you sure this is correct?"
            ),
        )

    def _check_injury_date_floor(
        self,
        date_str: str,
        parsed: datetime,
        player_name: str | None,
        player_id: int | None,
    ) -> bool:
        """Soft-warn when an injury date is before the player's last injury.

        Falls back to the player's earliest attribute snapshot date when they
        have no prior injury history, since a player can't be injured before
        they existed in the save.

        Args:
            date_str (str): The original user-provided date string, for
                messaging.
            parsed (datetime): The parsed date being validated.
            player_name (str | None): Display name of the player, for messages.
            player_id (int | None): Id of the player this date concerns.

        Returns:
            bool: True if on/after the floor (or unavailable) or the user
            confirmed the warning, False if the user chose to fix it.
        """
        if player_id is None or not isinstance(
            self.controller, InjuryDateFloorControllerProtocol
        ):
            return True

        floor = self.controller.get_injury_date_floor(player_id)
        return self._check_history_date_floor(
            date_str=date_str,
            parsed=parsed,
            floor=floor,
            warning_key="in_game_date_injury_floor",
            title="Date Before Last Injury",
            floor_description=(
                f"{player_name or 'the player'}'s most recent injury or earliest "
                "recorded attributes"
            ),
        )

    def _check_suspension_date_floor(
        self,
        date_str: str,
        parsed: datetime,
        player_name: str | None,
        player_id: int | None,
    ) -> bool:
        """Soft-warn when a suspension date is before the player's last suspension.

        Falls back to the player's earliest attribute snapshot date when they
        have no prior suspension history, since a player can't be suspended
        before they existed in the save.

        Args:
            date_str (str): The original user-provided date string, for
                messaging.
            parsed (datetime): The parsed date being validated.
            player_name (str | None): Display name of the player, for messages.
            player_id (int | None): Id of the player this date concerns.

        Returns:
            bool: True if on/after the floor (or unavailable) or the user
            confirmed the warning, False if the user chose to fix it.
        """
        if player_id is None or not isinstance(
            self.controller, SuspensionDateFloorControllerProtocol
        ):
            return True

        floor = self.controller.get_suspension_date_floor(player_id)
        return self._check_history_date_floor(
            date_str=date_str,
            parsed=parsed,
            floor=floor,
            warning_key="in_game_date_suspension_floor",
            title="Date Before Last Suspension",
            floor_description=(
                f"{player_name or 'the player'}'s most recent suspension or "
                "earliest recorded attributes"
            ),
        )

    def _check_appearance_floor(
        self,
        date_str: str,
        parsed: datetime,
        player_name: str | None,
        player_id: int | None,
    ) -> bool:
        """Soft-warn when a transfer is dated before the player's last match.

        Args:
            date_str (str): The original user-provided date string, for messaging.
            parsed (datetime): The parsed date being validated.
            player_name (str | None): Display name of the player, for messages.
            player_id (int | None): Id of the player this date concerns.

        Returns:
            bool: True if on or after the player's last appearance (or there is
            none, or the controller cannot tell) or the user confirmed the warning.
        """
        if player_id is None or not isinstance(
            self.controller, AppearanceFloorControllerProtocol
        ):
            return True
        return self._check_history_date_floor(
            date_str=date_str,
            parsed=parsed,
            floor=self.controller.get_last_appearance_date(player_id),
            warning_key="in_game_date_appearance_floor",
            title="Date Before Last Match",
            floor_description=(
                f"{player_name or 'the player'}'s last match appearance"
            ),
        )

    def current_club_name(self) -> str | None:
        """Return the active career's club name, or None when it is not known."""
        if not isinstance(self.controller, CareerDetailsControllerProtocol):
            return None
        career: CareerMetadata | None = self.controller.get_current_career_details()
        return career.club_name if career is not None else None

    def _get_career_floor_date(self) -> datetime | None:
        """Derive the earliest plausible in-game date for the active career.

        Returns:
            datetime | None: 1 July of the first year in the career's
            `starting_season` (e.g. "24/25" -> 01/07/2024), or None if no
            career is loaded or the season can't be parsed.
        """
        if not isinstance(self.controller, CareerDetailsControllerProtocol):
            return None
        career: CareerMetadata | None = self.controller.get_current_career_details()
        if career is None:
            return None
        try:
            start_year = 2000 + int(career.starting_season[:2])
            return datetime(start_year, 7, 1)
        except (ValueError, IndexError):
            return None

    def _check_career_floor(self, date_str: str, parsed: datetime) -> bool:
        """Soft-warn when a date predates the active career's starting season.

        Args:
            date_str (str): The original user-provided date string, for
                messaging.
            parsed (datetime): The parsed date being validated.

        Returns:
            bool: True if on/after the career floor (or unavailable) or the
            user confirmed the warning, False if the user chose to fix it.
        """
        floor = self._get_career_floor_date()
        if floor is None or parsed >= floor:
            return True

        return self.soft_validate(
            warning_key="in_game_date_career_floor",
            value=date_str,
            title="Date Before Career Start",
            message=(
                f"The date you entered ({date_str}) is before your career's "
                f"starting season ({floor.strftime('%d/%m/%y')}).\n\n"
                "Are you sure this is correct?"
            ),
        )
