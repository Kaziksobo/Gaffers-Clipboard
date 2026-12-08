"""UI frame for managing player transfers.

This module defines LeftPlayerFrame, a management view used to process player
status transitions: permanent sales, loan-outs, loan returns, ending a loan-in,
and buying a loaned-in player. Only the actions that make sense for the selected
player are offered. It validates player selection and the in-game date, then
delegates persistence and navigation to the controller.
"""

import logging
from collections.abc import Callable

import customtkinter as ctk

from src.contracts.backend import PlayerChoice, PlayerClubStatus
from src.contracts.ui import BaseViewThemeProtocol, LeftPlayerFrameControllerProtocol
from src.utils import safe_int_conversion
from src.views.base_view_frame import BaseViewFrame
from src.views.mixins import LOAN_LENGTH_CHOICES, EntryFocusMixin, PlayerDropdownMixin
from src.views.widgets.scrollable_dropdown import ScrollableDropdown

logger = logging.getLogger(__name__)

PLACEHOLDER = "Click here to select player"
WAGE_PLACEHOLDER = "0-100 (%)"


class LeftPlayerFrame(BaseViewFrame, PlayerDropdownMixin, EntryFocusMixin):
    """Management frame for selling, loaning, and returning players.

    The frame centralizes transfer actions and user confirmations, while leaving
    mutation logic to the controller layer. The buttons shown depend on the
    selected player: none until a player is chosen, then sell / loan out /
    retire for a permanent player, sell / return from loan for one loaned out,
    and end loan / buy for one on loan at the club.
    """

    def __init__(
        self,
        parent: ctk.CTkFrame,
        controller: LeftPlayerFrameControllerProtocol,
        theme: BaseViewThemeProtocol,
    ) -> None:
        """Build and configure the player transfer management interface.

        Args:
            parent (ctk.CTkFrame): The parent container widget.
            controller (LeftPlayerFrameControllerProtocol):
                The main application controller.
            theme (BaseViewThemeProtocol): The application's theme configuration.
        """
        super().__init__(parent, controller, theme)
        self.controller: LeftPlayerFrameControllerProtocol = controller

        logger.info("Initializing LeftPlayerFrame")

        self._setup_ui()

    def _setup_ui(self) -> None:
        """Construct and arrange widgets for managing player transfers.

        Builds player selection, a status line, the in-game date input, the loan
        length picker, and the action buttons. The picker and buttons are shown
        and hidden as the selected player changes.
        """
        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=2)
        self.grid_columnconfigure(2, weight=1)
        self.grid_rowconfigure(0, weight=1)
        for row in range(1, 7):
            self.grid_rowconfigure(row, weight=0)
        self.grid_rowconfigure(7, weight=1)

        self.main_heading = ctk.CTkLabel(
            self, text="Sell/Loan Player", font=self.fonts["title"]
        )
        self.main_heading.grid(row=1, column=1, pady=(10, 5))

        # Dropdown to select player (reusable scrollable dropdown)
        self.player_list_var = ctk.StringVar(value=PLACEHOLDER)
        self.player_dropdown = ScrollableDropdown(
            self,
            theme=self.theme,
            fonts=self.fonts,
            variable=self.player_list_var,
            width=350,
            dropdown_height=200,
            placeholder=PLACEHOLDER,
            command=self._on_player_selected,
        )
        self.player_dropdown.grid(row=2, column=1, pady=(0, 10))

        self.status_label = ctk.CTkLabel(self, text="", font=self.fonts["body"])
        self.status_label.grid(row=3, column=1, pady=(0, 10))

        # In-game Date mini frame
        self.in_game_date_frame = ctk.CTkFrame(self)
        self.in_game_date_frame.grid(
            row=4, column=1, padx=(20, 0), pady=(0, 20), sticky="ew"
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
            text="Enter the in-game date of the transfer:",
            font=self.fonts["body"],
        )
        self.in_game_date_label.grid(row=1, column=1, padx=(20, 0), sticky="w")
        self.in_game_date_entry = ctk.CTkEntry(
            self.in_game_date_frame,
            font=self.fonts["body"],
            width=200,
            placeholder_text="dd/mm/yy",
        )
        self.in_game_date_entry.grid(row=1, column=2, padx=(20, 0), sticky="e")

        # Loan length picker, only relevant when loaning a player out
        self.loan_length_frame = ctk.CTkFrame(self)
        self.loan_length_frame.grid(row=5, column=1, pady=(0, 20), sticky="ew")
        self.loan_length_frame.grid_columnconfigure(0, weight=1)
        self.loan_length_frame.grid_columnconfigure(4, weight=1)
        self.loan_length_label = ctk.CTkLabel(
            self.loan_length_frame, text="Loan length:", font=self.fonts["body"]
        )
        self.loan_length_label.grid(row=0, column=1, padx=(20, 10), pady=5)
        self.loan_length_var = ctk.StringVar(value="1 season")
        self.loan_length_menu = ctk.CTkOptionMenu(
            self.loan_length_frame,
            values=list(LOAN_LENGTH_CHOICES),
            variable=self.loan_length_var,
            font=self.fonts["body"],
            width=200,
        )
        self.loan_length_menu.grid(row=0, column=2, padx=(0, 10), pady=5)
        self.loan_wage_label = ctk.CTkLabel(
            self.loan_length_frame,
            text="Share of wage the other club pays:",
            font=self.fonts["body"],
        )
        self.loan_wage_label.grid(row=1, column=1, padx=(20, 10), pady=(0, 5))
        self.loan_wage_entry = ctk.CTkEntry(
            self.loan_length_frame,
            placeholder_text=WAGE_PLACEHOLDER,
            font=self.fonts["body"],
            width=200,
        )
        self.loan_wage_entry.grid(row=1, column=2, padx=(0, 10), pady=(0, 5))

        # Action buttons: shown per selected player via _show_actions
        self.sell_loan_frame = ctk.CTkFrame(self)
        self.sell_loan_frame.grid(row=6, column=1, pady=(0, 20), sticky="nsew")
        self.sell_loan_frame.grid_columnconfigure(0, weight=1)
        self.sell_loan_frame.grid_columnconfigure(1, weight=1)
        self.sell_loan_frame.grid_rowconfigure(0, weight=1)

        self.sell_button = self._make_button("Sell Player", self._sell_player)
        self.loan_out_button = self._make_button(
            "Loan Out Player", self._loan_out_player
        )
        self.retire_button = self._make_button("Retire Player", self._retire_player)
        self.return_button = self._make_button(
            "Return From Loan", self._return_loan_player
        )
        self.end_loan_button = self._make_button("End Loan", self._end_loan_in_player)
        self.buy_button = self._make_button(
            "Buy Loaned Player", self._buy_loaned_player
        )

        # Which buttons to show for each kind of player, in column order.
        self._actions_by_status: dict[str, list[ctk.CTkButton]] = {
            "owned": [self.sell_button, self.loan_out_button, self.retire_button],
            "loaned_out": [self.sell_button, self.return_button],
            "loaned_in": [self.end_loan_button, self.buy_button],
        }

        self.apply_focus_flourishes(self)
        self._show_actions(None)

    def _make_button(self, text: str, command: Callable[[], None]) -> ctk.CTkButton:
        """Create an action button inside the button frame (not yet placed)."""
        return ctk.CTkButton(
            self.sell_loan_frame,
            text=text,
            font=self.fonts["button"],
            command=command,
        )

    def on_show(self) -> None:
        """Reset frame state whenever the view becomes active.

        Refreshes player options, restores the dropdown placeholder, clears the
        in-game date entry, and hides the action buttons until a player is chosen.
        """
        self.refresh_player_dropdown()
        self.player_dropdown.set_value(PLACEHOLDER)

        self.in_game_date_entry.delete(0, "end")
        self.in_game_date_entry.configure(placeholder_text="dd/mm/yy")

        self.loan_length_var.set("1 season")
        self.loan_wage_entry.delete(0, "end")
        self.loan_wage_entry.configure(placeholder_text=WAGE_PLACEHOLDER)
        self._show_actions(None)

    def _on_player_selected(self, name: str) -> None:
        """Show the actions that fit the selected player's club status."""
        player = self.resolve_selected_player(name)
        self._show_actions(
            self.controller.get_player_club_status(player["id"]) if player else None
        )

    def _show_actions(self, club_status: PlayerClubStatus | None) -> None:
        """Show only the buttons that apply to a player, and describe their status.

        Args:
            club_status (PlayerClubStatus | None): The selected player's status,
                or None when no player is selected (no buttons are shown).
        """
        for button in (
            self.sell_button,
            self.loan_out_button,
            self.retire_button,
            self.return_button,
            self.end_loan_button,
            self.buy_button,
        ):
            button.grid_remove()
        self.loan_length_frame.grid_remove()

        status = club_status["status"] if club_status else None
        buttons = self._actions_by_status.get(status or "", [])
        for column, button in enumerate(buttons):
            button.grid(row=0, column=column, padx=10, pady=5, sticky="ew")
        if status == "owned":
            self.loan_length_frame.grid()

        self.status_label.configure(text=self._describe_status(club_status))

    @staticmethod
    def _describe_status(club_status: PlayerClubStatus | None) -> str:
        """Return the short status line for a player."""
        if club_status is None:
            return ""
        end = club_status["loan_end_date"]
        until = f" until {end:%d/%m/%y}" if end else ""
        match club_status["status"]:
            case "owned":
                return "Permanent player."
            case "loaned_out":
                return f"On loan at another club{until}."
            case "loaned_in":
                return f"On loan here from another club{until}."
            case _:
                return ""

    def _run_transfer(
        self,
        action: Callable[[int, str], None],
        *,
        started: str,
        success_title: str,
        success_message: str,
        failure_title: str,
        failure_message: str,
        confirm: Callable[[PlayerChoice, str], bool] | None = None,
        check_appearance_floor: bool = True,
    ) -> None:
        """Run a dated transfer action for the selected player.

        Validates the selected player and in-game date, optionally asks for
        confirmation, delegates the action to the controller, and navigates to
        the player library on success.

        Args:
            action (Callable[[int, str], None]): Controller method taking the
                player id and in-game date.
            started (str): Log text for the start of the action.
            success_title (str): Title of the success popup.
            success_message (str): Message of the success popup; `{name}` is
                replaced with the player's name.
            failure_title (str): Title of the failure popup.
            failure_message (str): Message of the failure popup; `{name}` is
                replaced with the player's name.
            confirm (Callable[[PlayerChoice, str], bool] | None): Called with the
                player and date after validation; return False to abandon.
            check_appearance_floor (bool): Warn when the date is before the
                player's last match appearance. Off for buying a loaned player,
                who plays on after the purchase.
        """
        player: PlayerChoice | None = self._get_player()
        if player is None:
            return

        in_game_date: str | None = self._get_in_game_date(
            player, check_appearance_floor=check_appearance_floor
        )
        if in_game_date is None:
            return

        if confirm is not None and not confirm(player, in_game_date):
            return

        try:
            logger.info(f"{started}: {player['label']} (id {player['id']})")
            action(player["id"], in_game_date)
            self.show_success(
                success_title, success_message.format(name=player["label"])
            )
            self.controller.show_frame(
                self.controller.get_frame_class("PlayerLibraryFrame")
            )
        except Exception as e:
            logger.error(f"{failure_title}: {e}", exc_info=True)
            self.show_error(failure_title, failure_message.format(name=player["label"]))

    def _sell_player(self) -> None:
        """Confirm and process a permanent player sale."""

        def confirm(player: PlayerChoice, _in_game_date: str) -> bool:
            return (
                self.show_warning(
                    title="Confirm Player Sale",
                    message=(
                        f"Are you sure you want to sell {player['label']}? "
                        "This action cannot be undone."
                    ),
                    options=["Cancel", "Sell Player"],
                )
                == "Sell Player"
            )

        self._run_transfer(
            self.controller.sell_player,
            started="Initiating sale for player",
            success_title="Player Sold",
            success_message="{name} has been successfully sold.",
            failure_title="Player Sale Failed",
            failure_message="Failed to sell player {name}. Please try again.",
            confirm=confirm,
        )

    def _retire_player(self) -> None:
        """Confirm and process a player's retirement."""

        def confirm(player: PlayerChoice, _in_game_date: str) -> bool:
            return (
                self.show_warning(
                    title="Confirm Retirement",
                    message=(
                        f"Are you sure you want to retire {player['label']}? "
                        "This action cannot be undone."
                    ),
                    options=["Cancel", "Retire Player"],
                )
                == "Retire Player"
            )

        self._run_transfer(
            self.controller.retire_player,
            started="Initiating retirement for player",
            success_title="Player Retired",
            success_message="{name} has been retired.",
            failure_title="Player Retirement Failed",
            failure_message="Failed to retire player {name}. Please try again.",
            confirm=confirm,
        )

    def _loan_out_player(self) -> None:
        """Process a loan-out action for the selected player."""
        wage_percentage = safe_int_conversion(self.loan_wage_entry.get())
        if wage_percentage is None or not 0 <= wage_percentage <= 100:
            self.show_error(
                "Validation Error",
                "Enter the percentage (0-100) of the player's wage the other "
                "club pays during the loan.",
            )
            return
        length_seasons = LOAN_LENGTH_CHOICES[self.loan_length_var.get()]
        self._run_transfer(
            lambda player_id, date: self.controller.loan_out_player(
                player_id, date, length_seasons, wage_percentage
            ),
            started="Initiating loan-out for player",
            success_title="Player Loaned Out",
            success_message="{name} has been successfully loaned out.",
            failure_title="Player Loan Failed",
            failure_message="Failed to loan out player {name}. Please try again.",
        )

    def _return_loan_player(self) -> None:
        """Process a return-from-loan action for the selected player."""
        self._run_transfer(
            self.controller.return_loan_player,
            started="Initiating loan return for player",
            success_title="Player Returned",
            success_message="{name} has been successfully returned from loan.",
            failure_title="Player Return Failed",
            failure_message=(
                "Failed to return player {name} from loan. Please try again."
            ),
        )

    def _end_loan_in_player(self) -> None:
        """Process the end of a loan-in, warning first if it is not yet due."""

        def confirm(player: PlayerChoice, in_game_date: str) -> bool:
            scheduled_end = self.controller.check_early_loan_end(
                player["id"], in_game_date
            )
            if scheduled_end is None:
                return True
            return (
                self.show_warning(
                    title="Loan Not Finished",
                    message=(
                        f"{player['label']}'s loan isn't due to end until "
                        f"{scheduled_end:%d/%m/%y}. End it now anyway?"
                    ),
                    options=["Cancel", "End Loan"],
                )
                == "End Loan"
            )

        self._run_transfer(
            self.controller.end_loan_in_player,
            started="Initiating end of loan-in for player",
            success_title="Loan Ended",
            success_message="{name}'s loan has ended and they have left the squad.",
            failure_title="End Loan Failed",
            failure_message="Failed to end the loan of {name}. Please try again.",
            confirm=confirm,
        )

    def _buy_loaned_player(self) -> None:
        """Process the permanent purchase of the selected loaned-in player."""
        self._run_transfer(
            self.controller.buy_loaned_player,
            started="Initiating purchase of loaned-in player",
            success_title="Player Bought",
            success_message="{name} has been bought permanently.",
            failure_title="Purchase Failed",
            failure_message="Failed to buy {name}. Please try again.",
            check_appearance_floor=False,
        )

    def _get_player(self) -> PlayerChoice | None:
        """Resolve and validate the currently selected player from the dropdown.

        Presents a warning dialog when no valid player is selected.

        Returns:
            PlayerChoice | None: Selected player's id and label when valid;
            otherwise None.
        """
        player = self.resolve_selected_player(self.player_list_var.get())

        if player is None:
            self.show_warning(
                "Selection Error", "Please select a player before performing an action."
            )
            return None

        return player

    def _get_in_game_date(
        self, player: PlayerChoice, *, check_appearance_floor: bool
    ) -> str | None:
        """Read and validate the in-game date required for transfer actions.

        Besides the usual date checks, warns when the date is before the player's
        last match appearance, which would put the transfer before a match they
        played in.

        Args:
            player (PlayerChoice): The player the transfer is for.
            check_appearance_floor (bool): Whether to check the last appearance.

        Returns:
            str | None: Validated in-game date string, or None when invalid.
        """
        in_game_date_str: str = self.in_game_date_entry.get().strip()

        if not self.validate_in_game_date(
            in_game_date_str,
            reference_kind="sell",
            player_name=player["label"],
            player_id=player["id"],
            check_appearance_floor=check_appearance_floor,
        ):
            return None

        return in_game_date_str
