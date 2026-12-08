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

from src.contracts.backend import (
    OCRScalar,
    PlayerChoice,
    PlayerNameMatch,
    PlayerSigningPayload,
)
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

# Button that adds a typed name as a different player, even if the name exists.
NEW_PLAYER_OPTION = "Add as a different player"

# Loan lengths offered by the game: UI label and the length in seasons.
LOAN_LENGTH_CHOICES: dict[str, float] = {
    "6 months (0.5 seasons)": 0.5,
    "1 season": 1.0,
    "2 seasons": 2.0,
}


def _ids_by_label(choices: list[PlayerChoice]) -> dict[str, int]:
    """Map each dropdown label to a player id.

    Players who are identical in every detail the label shows (name, position,
    age, nationality) share a label, and picking it selects the first of them.
    """
    ids: dict[str, int] = {}
    for choice in choices:
        ids.setdefault(choice["label"], choice["id"])
    return ids


class FinancialPromptMixin:
    """A feature pack that nudges users to add financials for a saved player."""

    def offer_financial_entry(
        self: FinancialPromptMixinHostProtocol, player_id: int, player_name: str
    ) -> bool:
        """Offer to record financials when a just-saved player has none.

        Args:
            player_id (int): Id of the player that was just saved.
            player_name (str): Display name of that player, for the prompt.

        Returns:
            bool: True if the user accepted and the financial page was opened;
            False if the player already has financials or the user declined.
        """
        if self.controller.player_has_financial_data(player_id):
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

        self.controller.queue_financial_player(player_id)
        self.controller.show_frame(self.controller.get_frame_class("AddFinancialFrame"))
        return True


class PlayerDropdownMixin:
    """A feature pack that adds player dropdown functionality to any frame."""

    def enforce_player_database(
        self: PlayerDropdownMixinHostProtocol,
        only_gk: bool = False,
        only_outfield: bool = False,
        remove_on_loan: bool = False,
    ) -> list[PlayerChoice]:
        """Return available players or route the user to the library flow.

        Query the active career player library using the provided filters and
        remember which player id each dropdown label stands for. When no players
        are available, show a warning and navigate to `PlayerLibraryFrame` so the
        user can add players first.

        Args:
            only_gk (bool): When True, include only goalkeepers.
            only_outfield (bool): When True, include only outfield players.
            remove_on_loan (bool): When True, exclude players marked as on loan.

        Returns:
            list[PlayerChoice]: Filtered players (id and label), or an empty list
            when none are found.
        """
        choices: list[PlayerChoice] = self.controller.get_all_player_choices(
            only_gk=only_gk, only_outfield=only_outfield, remove_on_loan=remove_on_loan
        )
        self.player_ids_by_label = _ids_by_label(choices)
        if not choices:
            self.show_warning(
                title="No Players Found",
                message="Add players to the library first",
                options=["Go to Library"],
            )
            self.controller.show_frame(
                self.controller.get_frame_class("PlayerLibraryFrame")
            )
            return []
        return choices

    def resolve_selected_player(
        self: PlayerDropdownMixinHostProtocol,
        selected_value: str | None,
    ) -> PlayerChoice | None:
        """Resolve a dropdown value to the player it stands for.

        Strip the incoming dropdown value and look it up among the labels the
        dropdown was last filled with. Anything else, such as the placeholder
        text, resolves to nobody.

        Args:
            selected_value (str | None): Raw value from a player dropdown variable.

        Returns:
            PlayerChoice | None: The selected player's id and label, or None when
            the value is not one of the listed players.
        """
        candidate = (selected_value or "").strip()
        player_id = getattr(self, "player_ids_by_label", {}).get(candidate)
        return None if player_id is None else {"id": player_id, "label": candidate}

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
        if choices := self.enforce_player_database(
            only_gk=only_gk,
            only_outfield=only_outfield,
            remove_on_loan=remove_on_loan,
        ):
            self.player_dropdown.set_values([choice["label"] for choice in choices])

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
        choices: list[PlayerChoice] = self.controller.get_all_player_choices(
            only_gk=only_gk,
            only_outfield=only_outfield,
            remove_on_loan=remove_on_loan,
        )
        self.player_ids_by_label = _ids_by_label(choices)
        if choices:
            self.player_dropdown.set_values([choice["label"] for choice in choices])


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
        self: PerformanceSidebarMixinHostProtocol, player_id: str | int
    ) -> None:
        """Remove a buffered player and immediately refresh sidebar rows.

        Args:
            player_id (str | int): Id of the buffered player; sidebar rows hand it
                over as the text of their id column.
        """
        self.controller.remove_player_from_buffer(int(player_id))
        self.refresh_performance_sidebar()

    def refresh_performance_sidebar(self: PerformanceSidebarMixinHostProtocol) -> None:
        """Reload and display buffered performance rows in the sidebar widget.

        Requests display-ready rows from the controller with fixed display keys
        and repopulates the bound performance sidebar.
        """
        buffered_players = self.controller.get_buffered_player_performances(
            display_keys=["player_name", "positions_played"], id_key="player_id"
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
        selected: PlayerChoice | None,
        *,
        position: str | None = None,
        age: int | None = None,
        nationality: str | None = None,
    ) -> tuple[bool, int | None, PlayerSigningPayload | None]:
        """Work out which player is being saved and how they join the club.

        Reads the loan inputs. A player picked from the dropdown is an update of
        that player. For a typed name that someone in the career already has, asks
        the user whether this is an update, a re-signing of someone who has left,
        or a different player who happens to share the name. A different player
        is refused when they match an existing one on name, position, age and
        nationality.

        Args:
            player_name (str): The typed player name.
            selected (PlayerChoice | None): The player picked from the dropdown,
                which only lists players currently at the club, or None.
            position (str | None): The position entered for the player.
            age (int | None): The age entered for the player.
            nationality (str | None): The nationality entered for the player.

        Returns:
            tuple[bool, int | None, PlayerSigningPayload | None]: Whether to
            continue, the id of the existing player to update or re-sign (None
            for a new player), and the signing details to stage (None for a
            plain add or update).
        """
        loan_ok, loan = self._read_loan_signing(selected is not None)
        if not loan_ok:
            return False, None, None

        if selected is not None:
            return True, selected["id"], loan

        found = self._find_name_candidates(player_name)
        if found is None:
            return True, None, loan
        title, message, matches = found

        options = {
            f"{'Update' if _at_club(match) else 'Re-sign'} {match['label']}": match
            for match in matches
        }
        choice = self.show_warning(
            title=title,
            message=message,
            options=["Cancel", NEW_PLAYER_OPTION, *options],
        )
        if choice == NEW_PLAYER_OPTION:
            if self._refuse_duplicate(player_name, position, age, nationality):
                return False, None, None
            return True, None, loan
        match = options.get(choice or "")
        if match is None:
            # Drop anything staged by an earlier attempt, so it cannot be saved.
            self.controller.buffer_player_signing(None)
            self.controller.buffer_player_id(None)
            return False, None, None
        if _at_club(match):
            if loan is not None:
                self.show_error(
                    "Validation Error",
                    "Loan details only apply to a new player, or one who has left "
                    "the club. Untick 'Joining on loan' to update this player.",
                )
                return False, None, None
            return True, match["id"], None
        permanent: PlayerSigningPayload = {"kind": "signed"}
        return True, match["id"], loan or permanent

    def _find_name_candidates(
        self: PlayerSigningMixinHostProtocol, player_name: str
    ) -> tuple[str, str, list[PlayerNameMatch]] | None:
        """Find existing players the typed name might refer to.

        Players with exactly this name come first. If there are none, players whose
        names nearly match (a typo or a spelling variant such as an accent) are
        offered instead, so a mistyped name does not silently create a second
        record with an empty history.

        Returns:
            tuple[str, str, list[PlayerNameMatch]] | None: The prompt title, its
            message and the candidates, or None when nobody has a matching or
            similar name.
        """
        matches = self.controller.find_players_named(player_name)
        if matches:
            return (
                "Player Already Exists",
                _same_name_message(player_name, matches),
                matches,
            )
        similar = self.controller.find_similar_players(player_name)
        if similar:
            return (
                "Similar Player Found",
                _similar_name_message(player_name, similar),
                similar,
            )
        return None

    def _refuse_duplicate(
        self: PlayerSigningMixinHostProtocol,
        player_name: str,
        position: str | None,
        age: int | None,
        nationality: str | None,
    ) -> bool:
        """Refuse a new player who matches an existing one in every shown detail.

        Shows an error popup explaining the problem and what to change.

        Returns:
            bool: True when the player was refused (a popup was shown).
        """
        twin = self.controller.find_identical_player(
            player_name, position, age, nationality
        )
        if twin is None:
            return False
        self.show_error(
            "Duplicate Player",
            f"{twin['label']} already exists with the same name, position, age "
            f"and nationality ({position}, {age}, {nationality}), so a different "
            "player with those details could not be told apart from them.\n\n"
            "Change at least one of those details (for example the name, age or "
            "nationality) to add a different player, or go back and choose to "
            "update the existing player instead.",
        )
        self.controller.buffer_player_signing(None)
        self.controller.buffer_player_id(None)
        return True

    def _read_loan_signing(
        self: PlayerSigningMixinHostProtocol, is_existing_player: bool
    ) -> tuple[bool, PlayerSigningPayload | None]:
        """Read the 'joining on loan' inputs into a signing payload.

        Returns:
            tuple[bool, PlayerSigningPayload | None]: Whether the inputs are
            valid (an error dialog was shown if not), and the loan-in signing
            when the box is ticked, otherwise None.
        """
        if not self.loan_in_var.get():
            return True, None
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
        return True, {
            "kind": "loaned_in",
            "loan_length_seasons": LOAN_LENGTH_CHOICES[self.loan_length_var.get()],
            "loan_wage_percentage": wage,
        }


def _at_club(match: PlayerNameMatch) -> bool:
    """Return whether a name match is currently part of the club."""
    return match["status"] in ("owned", "loaned_out", "loaned_in")


def _status_text(match: PlayerNameMatch) -> str:
    """Describe a name match's status in a few words."""
    when = match["left_on"]
    when_text = f" on {when:%d/%m/%y}" if when else ""
    return {
        "owned": "at the club",
        "loaned_out": "on loan at another club",
        "loaned_in": "at the club on loan",
        "sold": f"sold{when_text}",
        "retired": f"retired{when_text}",
        "loan_in_ended": f"left the club{when_text} when their loan ended",
    }[match["status"]]


def _same_name_message(player_name: str, matches: list[PlayerNameMatch]) -> str:
    """Build the prompt listing the existing players who share a typed name."""
    listing = "\n".join(f"  - {m['label']}: {_status_text(m)}" for m in matches)
    return (
        f"A player called {player_name} already exists:\n{listing}\n\n"
        "Is this one of them, or a different player with the same name? Updating "
        "or re-signing keeps their record, ratings and history."
    )


def _similar_name_message(player_name: str, matches: list[PlayerNameMatch]) -> str:
    """Build the prompt listing existing players whose names nearly match."""
    listing = "\n".join(f"  - {m['label']}: {_status_text(m)}" for m in matches)
    return (
        f"Nobody is called {player_name}, but a similar name already exists:\n"
        f"{listing}\n\n"
        "Is this one of them (a typo or a different spelling), or a different "
        "player? Updating or re-signing keeps their record, ratings and history."
    )
