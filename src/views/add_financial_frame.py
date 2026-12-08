"""UI frame for editing player financial and contract details.

This module defines AddFinancialFrame, a CustomTkinter view used to capture
financial updates for an existing player. It handles roster selection, in-game
date entry, field normalization for currency-style inputs, and validation of
required values before delegating persistence to the frame controller.
"""

import logging

import customtkinter as ctk

from src.contracts.backend import FinancialEntryPayload
from src.contracts.ui import (
    AddFinancialFrameControllerProtocol,
    BaseViewThemeProtocol,
)
from src.schemas import (
    FINANCIAL_MIN_VALUE,
    FINANCIAL_SELL_ON_CLAUSE_MAX,
    FINANCIAL_SELL_ON_CLAUSE_MIN,
)
from src.utils import parse_money
from src.views.base_view_frame import BaseViewFrame
from src.views.mixins import EntryFocusMixin, PlayerDropdownMixin
from src.views.widgets.scrollable_dropdown import ScrollableDropdown

logger = logging.getLogger(__name__)


class AddFinancialFrame(BaseViewFrame, PlayerDropdownMixin, EntryFocusMixin):
    """Data-entry frame for player financial and contract updates.

    The frame isolates UI concerns for financial editing while delegating
    persistence and navigation to the controller interface.
    """

    def __init__(
        self,
        parent: ctk.CTkFrame,
        controller: AddFinancialFrameControllerProtocol,
        theme: BaseViewThemeProtocol,
    ) -> None:
        """Build and configure the financial update form.

        Constructs the full widget layout for player selection, in-game date
        entry, and financial fields. It also registers callback wiring for the
        save action and initializes dynamic data bindings used by shared base
        validation helpers.

        Financial fields are generated from ``self.stat_definitions`` so UI
        labels and payload keys remain synchronized in one canonical mapping.

        Args:
            parent (ctk.CTkFrame): Parent container for this frame.
            controller (AddFinancialFrameControllerProtocol): Controller providing
                navigation and save actions.
            theme (BaseViewThemeProtocol): Appearance tokens and fonts used
                to style widgets.
        """
        super().__init__(parent, controller, theme)
        self.controller: AddFinancialFrameControllerProtocol = controller

        logger.info("Initializing AddFinancialFrame")

        self.stat_definitions: list[tuple[str, str]] = [
            ("wage", "Wage"),
            ("market_value", "Market Value"),
            ("contract_left", "Contract Left (e.g. 2y 9m)"),
            ("release_clause", "Release Clause"),
            ("sell_on_clause", "Sell On Clause (%)"),
        ]

        self._setup_ui()
        self._refresh_contract_state()

    def _setup_ui(self) -> None:
        """Construct and arrange widgets for the financial update workflow.

        Builds player selection, in-game date, and financial input controls
        so users can record contract and valuation changes for an existing
        player in a single, structured form.
        """
        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=2)
        self.grid_columnconfigure(2, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=0)
        self.grid_rowconfigure(2, weight=0)
        self.grid_rowconfigure(3, weight=0)
        self.grid_rowconfigure(4, weight=0)
        self.grid_rowconfigure(5, weight=0)
        self.grid_rowconfigure(6, weight=1)

        # Main Heading
        self.main_heading = ctk.CTkLabel(
            self, text="Update Player Financials", font=self.fonts["title"]
        )
        self.main_heading.grid(row=1, column=1, pady=(80, 10))

        # Player and season selection mini-frame
        self.selection_frame = ctk.CTkFrame(self)
        self.selection_frame.grid(row=2, column=1, pady=(0, 20))

        # Dropdown to select player
        self.player_dropdown_var = ctk.StringVar(value="Click here to select player")
        self.player_dropdown = ScrollableDropdown(
            self.selection_frame,
            theme=self.theme,
            fonts=self.fonts,
            variable=self.player_dropdown_var,
            width=350,
            dropdown_height=200,
            placeholder="Click here to select player",
        )
        self.player_dropdown.grid(row=1, column=1, pady=(0, 20), padx=(0, 20))

        # In-game Date mini frame
        self.in_game_date_frame = ctk.CTkFrame(self)
        self.in_game_date_frame.grid(
            row=3, column=1, padx=(20, 0), pady=(0, 20), sticky="ew"
        )
        self.in_game_date_frame.grid_columnconfigure(0, weight=1)
        self.in_game_date_frame.grid_columnconfigure(1, weight=0)
        self.in_game_date_frame.grid_columnconfigure(2, weight=0)
        self.in_game_date_frame.grid_columnconfigure(3, weight=1)
        self.in_game_date_frame.grid_rowconfigure(0, weight=1)
        self.in_game_date_frame.grid_rowconfigure(1, weight=0)
        self.in_game_date_frame.grid_rowconfigure(2, weight=1)

        self.in_game_date_label = ctk.CTkLabel(
            self.in_game_date_frame,
            text="Enter the in-game date for this update:",
            font=self.fonts["body"],
        )
        self.in_game_date_label.grid(row=1, column=1, padx=(20, 0), sticky="w")
        self.in_game_date_var = ctk.StringVar(value="")
        self.in_game_date_entry = ctk.CTkEntry(
            self.in_game_date_frame,
            font=self.fonts["body"],
            width=200,
            textvariable=self.in_game_date_var,
        )
        self.in_game_date_entry.grid(row=1, column=2, padx=(20, 0), sticky="e")

        # financial data subgrid
        self.financial_frame = ctk.CTkFrame(self)
        self.financial_frame.grid(row=4, column=1, pady=(0, 20))

        self.financial_frame.grid_columnconfigure(0, weight=1)
        self.financial_frame.grid_columnconfigure(1, weight=0)
        self.financial_frame.grid_columnconfigure(2, weight=0)
        self.financial_frame.grid_columnconfigure(3, weight=1)

        # The contract preview line sits in its own row right under the contract entry
        contract_row = [key for key, _ in self.stat_definitions].index("contract_left")
        for i in range(len(self.stat_definitions) + 2):
            self.financial_frame.grid_rowconfigure(i, weight=1)

        for i, (key, label) in enumerate(self.stat_definitions):
            entry = self.create_data_row(
                parent_widget=self.financial_frame,
                index=i if i <= contract_row else i + 1,
                stat_key=key,
                stat_label=label,
                target_dict=self.data_vars,
            )
            if key == "contract_left":
                self.contract_entry = entry

        self.contract_preview_label = ctk.CTkLabel(
            self.financial_frame,
            text="",
            font=self.fonts["body"],
            justify="left",
            wraplength=520,
        )
        self.contract_preview_label.grid(
            row=contract_row + 1, column=1, columnspan=2, sticky="w", padx=5
        )
        self._contract_preview_default_colour = self.contract_preview_label.cget(
            "text_color"
        )

        self.blank_hint_label = ctk.CTkLabel(
            self.financial_frame,
            text=(
                "Leave a field blank to keep its value from the player's last update."
            ),
            font=self.fonts["body"],
            justify="left",
            wraplength=520,
        )
        self.blank_hint_label.grid(
            row=len(self.stat_definitions) + 1,
            column=1,
            columnspan=2,
            sticky="w",
            padx=5,
            pady=(5, 0),
        )

        # Re-check the contract whenever what it depends on changes
        for var in (
            self.data_vars["contract_left"],
            self.in_game_date_var,
            self.player_dropdown_var,
        ):
            var.trace_add("write", self._refresh_contract_state)

        # Done Button
        self.done_button = ctk.CTkButton(
            self,
            text="Save Financials",
            font=self.fonts["button"],
            command=self._on_done_button_press,
        )
        self.done_button.grid(row=5, column=1)
        self.style_submit_button(self.done_button)

        self.apply_focus_flourishes(self)

    def on_show(self) -> None:
        """Reset view state whenever the frame becomes active.

        Clears all financial field variables, refreshes player options from the
        active career, restores the dropdown placeholder, and resets the date
        entry widget. This prevents stale input from previous interactions from
        carrying into a new save flow.
        """
        for var in self.data_vars.values():
            var.set("")

        # Refresh player dropdown
        self.refresh_player_dropdown()

        self.player_dropdown.set_value("Click here to select player")

        # Pre-select a player queued by the add-player flow, if any
        queued_id = self.controller.consume_queued_financial_player()
        for label, player_id in getattr(self, "player_ids_by_label", {}).items():
            if queued_id is not None and player_id == queued_id:
                self.player_dropdown.set_value(label)
                break

        self.in_game_date_entry.delete(0, "end")
        self._refresh_contract_state()

    def _refresh_contract_state(self, *_: object) -> None:
        """Show the contract preview or rejection, and lock the entry on a loan-in.

        The controller decides what the typed contract means for the selected
        player and in-game date; this only displays it. A player on loan into the
        club has no contract to type (it is the loan), so the entry is disabled.
        """
        contract_var = self.data_vars["contract_left"]
        player = self.resolve_selected_player(self.player_dropdown_var.get())
        if player is None:
            self.contract_entry.configure(state="normal")
            self._set_contract_preview("", None)
            return

        state = self.controller.get_contract_entry_state(
            player["id"], contract_var.get(), self.in_game_date_var.get()
        )
        if state["loan_locked"]:
            if contract_var.get():
                contract_var.set("")
            self.contract_entry.configure(state="disabled")
        else:
            self.contract_entry.configure(state="normal")

        colours = self.theme.semantic_colors
        if not state["valid"]:
            colour: str | None = colours.error
        elif state["loan_locked"]:
            colour = colours.info
        elif state["expiry"] is not None:
            colour = colours.success
        else:
            colour = None
        self._set_contract_preview(state["message"], colour)

    def _set_contract_preview(self, message: str, colour: str | None) -> None:
        """Set the preview line's text and colour (None = the normal text colour)."""
        self.contract_preview_label.configure(
            text=message, text_color=colour or self._contract_preview_default_colour
        )

    def _on_done_button_press(self) -> None:
        """Handle Save Financials button clicks.

        This method is the submit pipeline for the frame. It resolves the
        selected player identity, normalizes currency-style text into integer
        values, validates the typed values and the in-game date, and checks the
        contract. Fields left blank are not an error: they take the player's last
        update, after a warning that lists them (or, for a player with no earlier
        update, wage and market value are reported as missing).

        Once all checks pass, it delegates persistence to the controller,
        reports success to the user, and navigates back to the player library.
        Validation failures short-circuit early with contextual UI feedback.
        """
        player = self.resolve_selected_player(self.player_dropdown_var.get())
        if player is None:
            self.show_warning(
                title="No Player Selected",
                message="Please select a player from the dropdown before saving.",
            )
            return

        ui_data, unreadable = self._read_money_fields()
        if unreadable:
            self.show_warning(
                title="Couldn't Read Value",
                message=(
                    f"Couldn't read {', '.join(unreadable)}. Enter a number such as "
                    "45000, 45k or 1.5m, or leave the field blank to keep the last "
                    "update's value."
                ),
            )
            return

        if not self._validate_typed_values(ui_data):
            return

        in_game_date: str = self.in_game_date_entry.get().strip()
        if not self.validate_in_game_date(
            in_game_date,
            reference_kind="financial",
            player_name=player["label"],
            player_id=player["id"],
        ):
            return

        contract_state = self.controller.get_contract_entry_state(
            player["id"], self.data_vars["contract_left"].get(), in_game_date
        )
        if not contract_state["valid"]:
            self.show_warning(
                title="Invalid Contract", message=contract_state["message"]
            )
            return

        # Any field left blank takes the player's last entry, once the user agrees
        payload: FinancialEntryPayload = {
            "wage": ui_data["wage"],
            "market_value": ui_data["market_value"],
            "contract_left": self.data_vars["contract_left"].get().strip(),
            "release_clause": ui_data["release_clause"],
            "sell_on_clause": ui_data["sell_on_clause"],
        }
        if not self._confirm_typed_values(player["id"], payload, in_game_date):
            return
        if not self._confirm_carried_values(player["id"], payload, in_game_date):
            return

        try:
            logger.info(
                f"Validation passed. Saving financial data for {player['label']}."
            )
            self.controller.save_financial_data(player["id"], payload, in_game_date)
            self.show_success(
                "Data Saved",
                f"Financial details for {player['label']} updated successfully.",
            )
            self.controller.show_frame(
                self.controller.get_frame_class("PlayerLibraryFrame")
            )
        except Exception as e:
            # Safely catch Pydantic rejections or DB locks
            logger.error(f"Failed to save financial data: {e}", exc_info=True)
            self.show_error(
                "Error Saving Data", f"An error occurred: {e!s}\n\nPlease try again."
            )

    def _read_money_fields(self) -> tuple[dict[str, int | None], list[str]]:
        """Parse the money and clause entries, noting any that can't be read.

        Blank entries are None (they take the last update's value); an entry with
        text that is not a number is also None but its label is reported, so a typo
        is never mistaken for a blank.

        Returns:
            tuple[dict[str, int | None], list[str]]: The parsed values keyed by
            field, and the labels of the entries that could not be read.
        """
        labels = dict(self.stat_definitions)
        values: dict[str, int | None] = {}
        unreadable: list[str] = []
        for key, var in self.data_vars.items():
            if key == "contract_left":
                continue
            text = var.get()
            amount = parse_money(text)
            if amount is None and text.strip():
                unreadable.append(labels.get(key, key))
            values[key] = amount
        return values, unreadable

    def _confirm_typed_values(
        self, player_id: int, payload: FinancialEntryPayload, in_game_date: str
    ) -> bool:
        """Ask the user to confirm typed values that look wrong next to the last entry.

        Args:
            player_id (int): The selected player's id.
            payload (FinancialEntryPayload): The entry as typed.
            in_game_date (str): The validated in-game date.

        Returns:
            bool: True when nothing looks wrong or the user confirmed the values.
        """
        concerns = self.controller.get_financial_entry_warnings(
            player_id, payload, in_game_date
        )
        if not concerns:
            return True
        lines = "\n".join(f"- {concern}" for concern in concerns)
        return self.soft_validate(
            warning_key="financial_entry_values",
            value=tuple(concerns),
            title="Check These Values",
            message=f"{lines}\n\nAre these correct?",
        )

    def _validate_typed_values(self, ui_data: dict[str, int | None]) -> bool:
        """Check the values the user typed; blank fields are left for the carry-over.

        A typed 0 is refused for wage and market value (leave them blank to keep
        the last entry's value), and every typed value must be within the
        schema's bounds.

        Args:
            ui_data (dict[str, int | None]): Normalized values, None where blank.

        Returns:
            bool: True when every typed value is acceptable.
        """
        zero_labels = [
            label
            for key, label in self.stat_definitions
            if key in ("wage", "market_value") and ui_data.get(key) == 0
        ]
        if zero_labels:
            self.show_warning(
                title="Invalid Financial Values",
                message=(
                    f"{' and '.join(zero_labels)} can't be 0. Leave a field blank "
                    "to keep its value from the last update."
                ),
            )
            return False
        return self._validate_financial_schema_bounds(ui_data)

    def _confirm_carried_values(
        self, player_id: int, payload: FinancialEntryPayload, in_game_date: str
    ) -> bool:
        """Report missing required fields, or warn about blanks that will carry over.

        Args:
            player_id (int): The selected player's id.
            payload (FinancialEntryPayload): The entry as typed.
            in_game_date (str): The validated in-game date.

        Returns:
            bool: True to go ahead and save; False when a required field is missing
                or the user chose to go back.
        """
        carry = self.controller.get_financial_carry_forward(
            player_id, payload, in_game_date
        )
        if carry["missing"]:
            self.show_warning(
                title="Missing Information",
                message=(
                    "The following required fields are missing: "
                    f"{', '.join(carry['missing'])}. This player has no earlier "
                    "financial update to take them from."
                ),
            )
            return False
        if not carry["carried"]:
            return True

        lines = "\n".join(
            f"- {item['label']}: {item['value']}" for item in carry["carried"]
        )
        from_date = carry["from_date"]
        source = f" (from {from_date:%d/%m/%y})" if from_date is not None else ""
        choice = self.show_warning(
            title="Using Previous Values",
            message=(
                "These fields were left blank, so the last financial update"
                f"{source} will be used:\n\n{lines}"
            ),
            options=["Save with these values", "Go back"],
        )
        return choice == "Save with these values"

    def _validate_financial_schema_bounds(self, ui_data: dict[str, int | None]) -> bool:
        """Hard-validate financial values against schema-backed bounds.

        Args:
            ui_data (dict[str, int | None]): Normalized financial payload.

        Returns:
            bool: True when all bounded values are valid, otherwise False.
        """
        violations: list[str] = []

        wage: int | None = ui_data.get("wage")
        if wage is not None and wage < FINANCIAL_MIN_VALUE:
            violations.append(f"Wage must be at least {FINANCIAL_MIN_VALUE}.")

        market_value: int | None = ui_data.get("market_value")
        if market_value is not None and market_value < FINANCIAL_MIN_VALUE:
            violations.append(f"Market Value must be at least {FINANCIAL_MIN_VALUE}.")

        release_clause: int | None = ui_data.get("release_clause")
        if release_clause is not None and release_clause < FINANCIAL_MIN_VALUE:
            violations.append(f"Release Clause must be at least {FINANCIAL_MIN_VALUE}.")

        sell_on_clause: int | None = ui_data.get("sell_on_clause")
        if sell_on_clause is not None and not (
            FINANCIAL_SELL_ON_CLAUSE_MIN
            <= sell_on_clause
            <= FINANCIAL_SELL_ON_CLAUSE_MAX
        ):
            violations.append(
                "Sell On Clause (%) must be between "
                f"{FINANCIAL_SELL_ON_CLAUSE_MIN} and "
                f"{FINANCIAL_SELL_ON_CLAUSE_MAX}."
            )

        if violations:
            logger.warning(
                "Financial validation failed for bounded fields: %s",
                "; ".join(violations),
            )
            self.show_warning(
                title="Invalid Financial Values",
                message=(
                    "One or more financial values are outside the allowed bounds:\n\n"
                    + "\n".join(f"- {violation}" for violation in violations)
                ),
            )
            return False

        return True
