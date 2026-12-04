"""Composable mixins for shared view behavior in CustomTkinter frames.

This module groups focused, UI-level behaviors that are reused by multiple
screens without requiring a deep inheritance chain. Each mixin addresses one
interaction concern and relies on host protocols from `src.contracts.ui` so
frames can opt into specific capabilities while preserving static typing.

Mixin scope:
- `PlayerDropdownMixin`: player availability checks, selected-name
    normalization, and dropdown value refresh.
- `OCRDataMixin`: host variable discovery and safe OCR payload mapping into
    bound `ctk.StringVar` entries.
- `PerformanceSidebarMixin`: buffered-performance removal and sidebar
    repopulation.
- `EntryFocusMixin`: recursive entry focus styling and success-flash button
    feedback.
- `PlayerSigningMixin`: loan-in inputs on the add-player forms and the
    confirmation prompt for re-signing a player who has left the club.

Architectural intent:
- Keep feature frames thin by extracting repeated controller-to-widget glue.
- Preserve MVC boundaries by delegating data operations to controller
    contracts instead of embedding persistence behavior in views.
- Maintain consistent UI interactions across player, match, and career
    configuration workflows.
"""

import contextlib
import logging
import tkinter as tk
from typing import cast

import customtkinter as ctk

from src.contracts.backend import OCRScalar, PlayerSigningPayload
from src.contracts.ui import (
    EntryFocusMixinHostProtocol,
    FinancialPromptMixinHostProtocol,
    OCRStatsPayload,
    PerformanceSidebarMixinHostProtocol,
    PlayerDropdownMixinHostProtocol,
    PlayerSigningMixinHostProtocol,
)
from src.exceptions import UIPopulationError
from src.utils import safe_int_conversion

logger = logging.getLogger(__name__)

# Loan lengths offered by the game: UI label and the length in seasons.
LOAN_LENGTH_CHOICES: dict[str, float] = {
    "6 months (0.5 seasons)": 0.5,
    "1 season": 1.0,
    "2 seasons": 2.0,
}


class FinancialPromptMixin:
    """A feature pack that nudges users to add financials for a saved player."""

    def offer_financial_entry(
        self: FinancialPromptMixinHostProtocol, player_name: str
    ) -> bool:
        """Offer to record financials when a just-saved player has none.

        Args:
            player_name (str): Name of the player that was just saved.

        Returns:
            bool: True if the user accepted and the financial page was opened;
            False if the player already has financials or the user declined.
        """
        if self.controller.player_has_financial_data(player_name):
            return False

        choice = self.show_warning(
            title="No Financial Data Yet",
            message=(
                f"{player_name} has no financial snapshot yet.\n\n"
                "Add their contract and value details now?"
            ),
            options=["Add financials now", "Later"],
        )
        if choice != "Add financials now":
            return False

        self.controller.queue_financial_player(player_name)
        self.controller.show_frame(self.controller.get_frame_class("AddFinancialFrame"))
        return True


class PlayerDropdownMixin:
    """A feature pack that adds player dropdown functionality to any frame."""

    def enforce_player_database(
        self: PlayerDropdownMixinHostProtocol,
        only_gk: bool = False,
        only_outfield: bool = False,
        remove_on_loan: bool = False,
    ) -> list[str]:
        """Return available player names or route the user to the library flow.

        Query the active career player library using the provided filters. When
        no players are available, show a warning and navigate to
        `PlayerLibraryFrame` so the user can add players first.

        Args:
            only_gk (bool): When True, include only goalkeeper names.
            only_outfield (bool): When True, include only outfield player names.
            remove_on_loan (bool): When True, exclude players marked as on loan.

        Returns:
            list[str]: Filtered player names, or an empty list when none are found.
        """
        names: list[str] = self.controller.get_all_player_names(
            only_gk=only_gk, only_outfield=only_outfield, remove_on_loan=remove_on_loan
        )
        if not names:
            self.show_warning(
                title="No Players Found",
                message="Add players to the library first",
                options=["Go to Library"],
            )
            self.controller.show_frame(
                self.controller.get_frame_class("PlayerLibraryFrame")
            )
            return []
        return names

    def resolve_selected_player_name(
        self: PlayerDropdownMixinHostProtocol,
        selected_value: str | None,
    ) -> str | None:
        """Resolve a dropdown value to a valid, existing player name.

        Strip the incoming dropdown value and verify that it resolves to a known
        player in the active career context.

        Args:
            selected_value (str | None): Raw value from a player dropdown variable.

        Returns:
            str | None: Normalized player name when it maps to an existing player;
            otherwise None.
        """
        if candidate := (selected_value or "").strip():
            return (
                candidate
                if self.controller.get_player_bio(candidate) is not None
                else None
            )
        else:
            return None

    def refresh_player_dropdown(
        self: PlayerDropdownMixinHostProtocol,
        only_gk: bool = False,
        only_outfield: bool = False,
        remove_on_loan: bool = False,
    ) -> None:
        """Refresh the dropdown options using the current filtered player set.

        Re-query the player database using the provided filters and update the
        bound dropdown widget values when at least one player is available.

        Args:
            only_gk (bool): When True, include only goalkeeper names.
            only_outfield (bool): When True, include only outfield player names.
            remove_on_loan (bool): When True, exclude players marked as on loan.
        """
        if names := self.enforce_player_database(
            only_gk=only_gk,
            only_outfield=only_outfield,
            remove_on_loan=remove_on_loan,
        ):
            self.player_dropdown.set_values(names)

    def refresh_optional_player_dropdown(
        self: PlayerDropdownMixinHostProtocol,
        only_gk: bool = False,
        only_outfield: bool = False,
        remove_on_loan: bool = False,
    ) -> None:
        """Refresh the dropdown without redirecting away when it is empty.

        Intended for frames where selecting an existing player is optional
        (e.g. creating a brand-new player), so an empty library is a valid
        state rather than one requiring a warning and navigation away.

        Args:
            only_gk (bool): When True, include only goalkeeper names.
            only_outfield (bool): When True, include only outfield player names.
            remove_on_loan (bool): When True, exclude players marked as on loan.
        """
        if names := self.controller.get_all_player_names(
            only_gk=only_gk,
            only_outfield=only_outfield,
            remove_on_loan=remove_on_loan,
        ):
            self.player_dropdown.set_values(names)


class OCRDataMixin:
    """A feature pack that adds OCR data validation and processing to any frame."""

    def get_ocr_mapping(self) -> dict[str, dict[str, ctk.StringVar]]:
        """Return the active OCR variable mapping exposed by the host frame.

        Probes for common frame attributes used by OCR-populated views and
        returns a normalized mapping keyed by payload prefix. The empty-string
        prefix denotes a flat OCR payload.

        Returns:
            dict[str, dict[str, ctk.StringVar]]: Prefix-to-variable mapping used
            by `populate_stats`, or an empty mapping when no compatible
            variable container is present.
        """
        with contextlib.suppress(AttributeError):
            attr_vars: dict[str, ctk.StringVar] = cast(
                dict[str, ctk.StringVar],
                object.__getattribute__(self, "attr_vars"),
            )
            return {"": attr_vars}
        with contextlib.suppress(AttributeError):
            stats_vars: dict[str, ctk.StringVar] = cast(
                dict[str, ctk.StringVar],
                object.__getattribute__(self, "stats_vars"),
            )
            return {"": stats_vars}
        return {}

    def populate_stats(self, stats: OCRStatsPayload) -> None:
        """Populate bound StringVar fields from OCR statistics payloads.

        Supports both flat payloads and nested payloads where the top-level key
        maps to a prefixed dictionary. Values are coerced to strings for entry
        compatibility, with None rendered as an empty string.

        Args:
            stats (OCRStatsPayload): OCR-derived mapping of stat keys to values.

        Raises:
            UIPopulationError: If an empty payload is provided.
        """
        if not stats:
            raise UIPopulationError("No stats data provided for population")

        def _to_entry_text(value: OCRScalar) -> str:
            return "" if value is None else str(value)

        mapping: dict[str, dict[str, ctk.StringVar]] = self.get_ocr_mapping()

        for prefix, var_dict in mapping.items():
            for key, var in var_dict.items():
                # Case A: Nested dict (e.g. stats["home"]["possession"])
                nested_value = stats.get(prefix) if prefix else None
                if isinstance(nested_value, dict):
                    nested_stats = nested_value
                    if key in nested_stats:
                        var.set(_to_entry_text(nested_stats[key]))
                    else:
                        logger.warning(f"Key '{key}' not found in stats['{prefix}']")

                # Case B: Flat dict (e.g. stats["possession"])
                elif not prefix and key in stats:
                    flat_value = stats[key]
                    if isinstance(flat_value, dict):
                        continue
                    var.set(_to_entry_text(flat_value))


class PerformanceSidebarMixin:
    """A feature pack for syncing buffered performance rows with sidebar widgets."""

    def remove_player_from_buffer(
        self: PerformanceSidebarMixinHostProtocol, player_name: str
    ) -> None:
        """Remove a buffered player and immediately refresh sidebar rows.

        Args:
            player_name (str): Player identifier used by the buffer service.
        """
        self.controller.remove_player_from_buffer(player_name)
        self.refresh_performance_sidebar()

    def refresh_performance_sidebar(self: PerformanceSidebarMixinHostProtocol) -> None:
        """Reload and display buffered performance rows in the sidebar widget.

        Requests display-ready rows from the controller with fixed display keys
        and repopulates the bound performance sidebar.
        """
        buffered_players = self.controller.get_buffered_player_performances(
            display_keys=["player_name", "positions_played"], id_key="player_name"
        )
        self.performance_sidebar.populate(buffered_players)


class EntryFocusMixin:
    """A feature pack for entry focus styling and success-state button flashes."""

    def _theme_color(self: EntryFocusMixinHostProtocol, widget: str, key: str) -> str:
        """Resolve a theme color value for the active appearance mode.

        Reads the requested color token from CustomTkinter's active theme. When
        the token stores light/dark variants as a list, selects the appropriate
        value for the current appearance mode.

        Args:
            widget (str): CustomTkinter widget key in the theme table.
            key (str): Color property key under the widget section.

        Returns:
            str: The resolved color string for the active mode.
        """
        value: str | list[str] = ctk.ThemeManager.theme[widget][key]
        if isinstance(value, list):
            idx = 1 if ctk.get_appearance_mode().lower() == "dark" else 0
            return value[idx]
        return value

    def apply_focus_flourishes(
        self: EntryFocusMixinHostProtocol,
        parent_widget: ctk.CTkBaseClass,
    ) -> None:
        """Bind focus-in and focus-out border styling to entry widgets.

        Walk the widget tree recursively from `parent_widget`, attaching focus
        handlers to each `CTkEntry` so borders highlight with semantic info
        color on focus and reset to themed defaults on blur.

        Recurses through plain `tkinter.Canvas` containers too, since
        `CTkScrollableFrame` embeds its actual content frame inside an
        internal canvas (`_parent_canvas`) rather than parenting it directly
        under the frame that gets packed/gridded into the caller's layout —
        without this, every entry placed inside a scrollable frame would be
        skipped entirely.

        Args:
            parent_widget (ctk.CTkBaseClass): Root container to traverse.
        """
        for child in parent_widget.winfo_children():
            if isinstance(child, ctk.CTkEntry):
                child.bind(
                    "<FocusIn>",
                    lambda event, w=child: w.configure(
                        border_color=self.theme.semantic_colors.info
                    ),
                )
                child.bind(
                    "<FocusOut>",
                    lambda event, w=child: w.configure(
                        border_color=self._theme_color("CTkEntry", "border_color")
                    ),
                )
            elif isinstance(child, (ctk.CTkFrame, ctk.CTkScrollableFrame, tk.Canvas)):
                self.apply_focus_flourishes(child)

    def trigger_success_flash(
        self: EntryFocusMixinHostProtocol,
        button: ctk.CTkButton,
        original_text: str,
    ) -> None:
        """Temporarily style a button as successful, then restore defaults.

        Immediately applies semantic success colors and an "Added!" label, then
        schedules a one-second reset to the widget's theme-driven colors and the
        provided original label.

        Args:
            button (ctk.CTkButton): Button to animate.
            original_text (str): Label text to restore after the flash period.
        """
        button.configure(
            fg_color=self.theme.semantic_colors.success,
            hover_color=self.theme.semantic_colors.success,
            text="Added!",
        )
        button.after(
            1000,
            lambda: button.configure(
                fg_color=self._theme_color("CTkButton", "fg_color"),
                hover_color=self._theme_color("CTkButton", "hover_color"),
                text=original_text,
            ),
        )


class PlayerSigningMixin:
    """Adds loan-in inputs and the re-signing confirmation to add-player forms."""

    def build_signing_controls(
        self: PlayerSigningMixinHostProtocol, parent: ctk.CTkFrame, row: int
    ) -> None:
        """Create the "joining on loan" inputs inside the given container.

        Args:
            parent (ctk.CTkFrame): Container to place the controls in.
            row (int): Grid row of `parent` to use.
        """
        self.loan_frame = ctk.CTkFrame(parent, fg_color="transparent")
        self.loan_frame.grid(row=row, column=1, columnspan=2, pady=(0, 10), sticky="ew")
        self.loan_frame.grid_columnconfigure(2, weight=1)
        # An invisible spacer holds the row's height when everything else is hidden.
        spacer = ctk.CTkFrame(
            self.loan_frame, width=1, height=44, fg_color="transparent"
        )
        spacer.grid(row=0, column=3)
        loan_frame = self.loan_frame

        self.loan_in_var = ctk.BooleanVar(value=False)
        self.loan_check = ctk.CTkCheckBox(
            loan_frame,
            text="Joining on loan",
            font=self.fonts["body"],
            variable=self.loan_in_var,
            command=self.apply_loan_controls_state,
        )

        # The loan terms only exist while the box is ticked (see
        # apply_loan_controls_state), so nothing unlabelled sits there otherwise.
        self.loan_terms_frame = ctk.CTkFrame(loan_frame, fg_color="transparent")
        self.loan_terms_frame.grid(row=0, column=1, sticky="w")
        self.signing_available = True

        self.loan_length_var = ctk.StringVar(value="1 season")
        self.loan_length_menu = ctk.CTkOptionMenu(
            self.loan_terms_frame,
            values=list(LOAN_LENGTH_CHOICES),
            variable=self.loan_length_var,
            font=self.fonts["body"],
            width=170,
        )
        self.loan_length_menu.grid(row=0, column=0, padx=5, pady=5)

        wage_label = ctk.CTkLabel(
            self.loan_terms_frame,
            text="% of wage we pay:",
            font=self.fonts["body"],
        )
        wage_label.grid(row=0, column=1, padx=(10, 5), pady=5)
        self.loan_wage_entry = ctk.CTkEntry(
            self.loan_terms_frame,
            placeholder_text="0-100",
            font=self.fonts["body"],
            width=80,
        )
        self.loan_wage_entry.grid(row=0, column=2, padx=5, pady=5)

        self.apply_loan_controls_state()

    def apply_loan_controls_state(self: PlayerSigningMixinHostProtocol) -> None:
        """Lay out the loan row to match the checkbox and the selected player.

        With a player picked from the dropdown the row is empty (loan details only
        apply to a new player or one who has left). Otherwise the checkbox is
        centred while unticked, and moves left to make room for the loan length
        and wage inputs once ticked.
        """
        if not self.signing_available:
            self.loan_check.grid_remove()
            self.loan_terms_frame.grid_remove()
        elif self.loan_in_var.get():
            self.loan_check.grid(row=0, column=0, padx=(20, 10), pady=5, sticky="w")
            self.loan_terms_frame.grid()
        else:
            self.loan_terms_frame.grid_remove()
            self.loan_check.grid(row=0, column=0, columnspan=3, pady=5)

    def set_signing_available(
        self: PlayerSigningMixinHostProtocol, available: bool
    ) -> None:
        """Show or hide the loan inputs, e.g. when an existing player is picked.

        Hiding also unticks the box, so a stale loan choice cannot be saved.

        Args:
            available (bool): False to leave the row empty.
        """
        self.signing_available = available
        if not available:
            self.loan_in_var.set(False)
        self.apply_loan_controls_state()

    def reset_signing_controls(self: PlayerSigningMixinHostProtocol) -> None:
        """Clear the loan inputs, e.g. when the form is shown again."""
        self.loan_in_var.set(False)
        self.loan_length_var.set("1 season")
        self.loan_wage_entry.delete(0, "end")
        self.signing_available = True
        self.apply_loan_controls_state()

    def resolve_signing(
        self: PlayerSigningMixinHostProtocol,
        player_name: str,
        is_existing_player: bool,
    ) -> tuple[bool, PlayerSigningPayload | None]:
        """Work out how the player joins the club, confirming a re-signing.

        Reads the loan inputs, and when a typed name belongs to a player who has
        left the club (sold, or loan ended), asks the user to confirm re-signing
        them under their existing record.

        Args:
            player_name (str): The entered or selected player name.
            is_existing_player (bool): True when picked from the dropdown, which
                only lists players currently at the club.

        Returns:
            tuple[bool, PlayerSigningPayload | None]: Whether to continue, and the
            signing details to stage (None for a plain add or update).
        """
        signing: PlayerSigningPayload | None = None
        if self.loan_in_var.get():
            wage = safe_int_conversion(self.loan_wage_entry.get())
            if wage is None or not 0 <= wage <= 100:
                self.show_error(
                    "Validation Error",
                    "Enter the percentage of the player's wage the club pays "
                    "(0-100) for the loan.",
                )
                return False, None
            if is_existing_player:
                self.show_error(
                    "Validation Error",
                    "Loan details only apply to a new player, or one who has left "
                    "the club. Untick 'Joining on loan' to update this player.",
                )
                return False, None
            signing = {
                "kind": "loaned_in",
                "loan_length_seasons": LOAN_LENGTH_CHOICES[self.loan_length_var.get()],
                "loan_wage_percentage": wage,
            }

        club_status = (
            None
            if is_existing_player
            else self.controller.get_player_club_status(player_name)
        )
        if club_status is None or club_status["status"] not in (
            "sold",
            "retired",
            "loan_in_ended",
        ):
            return True, signing

        when = club_status["left_on"]
        when_text = f" on {when:%d/%m/%y}" if when else ""
        left_texts = {
            "sold": f"was sold{when_text}",
            "retired": f"retired{when_text}",
            "loan_in_ended": f"left the club{when_text} when their loan ended",
        }
        left_text = left_texts[club_status["status"]]
        how_text = "on loan" if signing else "permanently"
        confirmation = self.show_warning(
            title="Re-sign Player?",
            message=(
                f"{player_name} {left_text}. Add them back {how_text}? "
                "Their existing record, ratings and history are kept.\n\n"
                "Players are identified by name. If this is a different player "
                "with the same name, choose Cancel and give them a distinguishing "
                "name (such as a middle name or 'Jr')."
            ),
            options=["Cancel", "Re-sign Player"],
        )
        if confirmation != "Re-sign Player":
            # Drop any signing staged by an earlier attempt, so it cannot be saved.
            self.controller.buffer_player_signing(None)
            return False, None
        if signing is None:
            signing = {"kind": "signed"}
        return True, signing
