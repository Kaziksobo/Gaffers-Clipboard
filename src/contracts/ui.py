"""UI-layer typing contracts for controller/view interactions.

This module intentionally contains framework-specific typing helpers used by
CustomTkinter controllers and views. Keep cross-layer payload contracts in
src.contracts and persistence models in src.schemas.
"""

import tkinter as tk
from datetime import datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

import customtkinter as ctk

from src.contracts.analytics import PlayerForm
from src.contracts.backend import (
    ContractEntryState,
    DisplayRows,
    FinancialCarryForward,
    FinancialEntryPayload,
    InjuryDataPayload,
    MatchOverviewPayload,
    OCRStatsResult,
    PlayerAttributePayload,
    PlayerBioDict,
    PlayerChoice,
    PlayerClubStatus,
    PlayerNameMatch,
    PlayerPerformancePayload,
    PlayerSigningPayload,
    SuspensionDataPayload,
)

type AppFrameClass = type[ctk.CTkFrame]
type AppFrameRegistry = dict[AppFrameClass, ctk.CTkFrame]
type OCRStatsPayload = OCRStatsResult
type WarningScalar = str | int | float | bool | None
type WarningValue = WarningScalar | tuple[WarningScalar, ...]
type AlertOption = str | list[str] | tuple[str, str] | dict[str, str]
type PlaceGeometryValue = float | int | str


@runtime_checkable
class WidthEventProtocol(Protocol):
    """Minimal configure-event surface required for wrap calculations."""

    width: int


@runtime_checkable
class SemanticColorsProtocol(Protocol):
    """Theme semantic colors used by shared view helpers."""

    accent: str
    info: str
    warning: str
    success: str
    submit_hover: str
    remove_hover: str
    unsaved_nav_hover: str
    rating_bad: str
    rating_ok: str
    rating_good: str
    rating_great: str
    form_negative: str
    form_neutral: str
    form_positive: str


@runtime_checkable
class BaseViewThemeProtocol(Protocol):
    """Theme capability contract required by BaseViewFrame."""

    semantic_colors: SemanticColorsProtocol


@runtime_checkable
class DelayOverlayHostProtocol(Protocol):
    """Host capability contract required by delay overlay helper."""

    fonts: dict[str, ctk.CTkFont]
    _theme: BaseViewThemeProtocol


@runtime_checkable
class ThemeProtocol(BaseViewThemeProtocol, Protocol):
    """Backward-compatible alias for generic view theme contracts."""


@runtime_checkable
class DynamicFontsControllerProtocol(Protocol):
    """Controller capability for shared dynamic font access."""

    dynamic_fonts: dict[str, ctk.CTkFont]


@runtime_checkable
class UnsavedWorkControllerProtocol(Protocol):
    """Controller capability for unsaved-work checks and buffer clearing."""

    def has_unsaved_work(self) -> bool:
        """Return whether there is currently unsaved staged work."""

    def clear_session_buffers(self) -> None:
        """Clear staged in-memory session buffers."""


@runtime_checkable
class NavigationControllerProtocol(Protocol):
    """Controller capability for frame class lookup and navigation."""

    def show_frame(self, page_class: AppFrameClass) -> None:
        """Raise the requested frame in the main content area."""

    def get_frame_class(self, name: str) -> AppFrameClass:
        """Resolve a frame class by its registered class name."""


@runtime_checkable
class LatestMatchDateControllerProtocol(Protocol):
    """Optional controller capability for chronology validation flows."""

    def get_latest_match_in_game_date(self) -> datetime | None:
        """Return the latest saved in-game match date, if available."""


@runtime_checkable
class AttributeHistoryDateControllerProtocol(Protocol):
    """Optional controller capability for attribute-snapshot chronology checks."""

    def get_last_attribute_update_date(self, player_id: int) -> datetime | None:
        """Return the in-game date of the player's most recent attribute snapshot."""


@runtime_checkable
class LoadProblemsControllerProtocol(Protocol):
    """Optional controller capability for reporting unreadable saved data."""

    def get_load_problems(self) -> list[str]:
        """Return sentences describing saved data that could not be read."""


@runtime_checkable
class MatchSaveControllerProtocol(Protocol):
    """Optional controller capability for saving the staged match."""

    def save_buffered_match(self, force_save: bool = False) -> None:
        """Persist the staged match; `force_save` skips only the overridable checks."""

    def remove_player_from_buffer(self, player_id: int) -> None:
        """Drop a player's staged performance from the match."""


@runtime_checkable
class AppearanceFloorControllerProtocol(Protocol):
    """Optional controller capability for checking transfer dates against matches."""

    def get_last_appearance_date(self, player_id: int) -> datetime | None:
        """Return the in-game date of the player's last saved match, or None."""


@runtime_checkable
class RepeatedSnapshotControllerProtocol(Protocol):
    """Optional controller capability for spotting a repeated attribute update."""

    def describe_repeated_attribute_snapshot(self) -> str | None:
        """Return text if the buffered attributes repeat the player's latest update."""


@runtime_checkable
class FinancialHistoryDateControllerProtocol(Protocol):
    """Optional controller capability for financial-snapshot chronology checks."""

    def get_last_financial_reference_date(self, player_id: int) -> datetime | None:
        """Return the best available reference date for a new financial snapshot."""


@runtime_checkable
class InjuryDateFloorControllerProtocol(Protocol):
    """Optional controller capability for injury-record chronology checks."""

    def get_injury_date_floor(self, player_id: int) -> datetime | None:
        """Return the earliest plausible in-game date for a new injury record."""


@runtime_checkable
class SuspensionDateFloorControllerProtocol(Protocol):
    """Optional controller capability for suspension-record chronology checks."""

    def get_suspension_date_floor(self, player_id: int) -> datetime | None:
        """Return the earliest plausible in-game date for a new suspension record."""


@runtime_checkable
class BaseViewControllerProtocol(
    DynamicFontsControllerProtocol,
    UnsavedWorkControllerProtocol,
    NavigationControllerProtocol,
    Protocol,
):
    """Composed controller contract required by BaseViewFrame."""


@runtime_checkable
class ViewControllerProtocol(
    BaseViewControllerProtocol,
    LatestMatchDateControllerProtocol,
    AttributeHistoryDateControllerProtocol,
    FinancialHistoryDateControllerProtocol,
    InjuryDateFloorControllerProtocol,
    SuspensionDateFloorControllerProtocol,
    Protocol,
):
    """Backward-compatible superset for legacy view controller annotations."""


@runtime_checkable
class WarningDialogProtocol(Protocol):
    """Host capability for warning popups used by mixins."""

    def show_warning(
        self,
        title: str,
        message: str,
        options: list[str] | None = None,
    ) -> str | None:
        """Display a warning dialog and optionally return a selected option."""


@runtime_checkable
class PlayerLookupControllerProtocol(Protocol):
    """Controller capability for player listing and identity lookups."""

    def get_all_player_choices(
        self,
        only_outfield: bool = False,
        only_gk: bool = False,
        remove_on_loan: bool = False,
    ) -> list[PlayerChoice]:
        """Return filtered players (id and display label) for dropdown selection."""

    def get_player_bio(self, player_id: int) -> PlayerBioDict | None:
        """Return player bio details when a matching player exists."""


@runtime_checkable
class PlayerDropdownControllerProtocol(
    NavigationControllerProtocol,
    PlayerLookupControllerProtocol,
    Protocol,
):
    """Composed controller capability required by PlayerDropdownMixin."""


@runtime_checkable
class FinancialPromptControllerProtocol(Protocol):
    """Controller capability for prompting and pre-selecting financial entry."""

    def player_has_financial_data(self, player_id: int) -> bool:
        """Return whether the player has at least one financial snapshot."""

    def queue_financial_player(self, player_id: int | None) -> None:
        """Queue a player (by id) for the financial page to pre-select, or clear."""

    def consume_queued_financial_player(self) -> int | None:
        """Return and clear the player id queued for the financial page."""


@runtime_checkable
class FinancialSaveControllerProtocol(Protocol):
    """Controller capability for persisting player financial updates."""

    def save_financial_data(
        self,
        player_id: int,
        financial_data: FinancialEntryPayload,
        in_game_date: str,
    ) -> None:
        """Persist financial data for the selected player."""

    def get_contract_entry_state(
        self, player_id: int, contract_left: str, in_game_date: str
    ) -> ContractEntryState:
        """Return the contract entry preview, rejection or loan description."""

    def get_financial_carry_forward(
        self, player_id: int, financial_data: FinancialEntryPayload, in_game_date: str
    ) -> FinancialCarryForward:
        """Return the blank fields that will use the player's last entry."""

    def get_financial_entry_warnings(
        self, player_id: int, financial_data: FinancialEntryPayload, in_game_date: str
    ) -> list[str]:
        """Return concerns about typed values compared with the last entry."""


@runtime_checkable
class InjuryRecordControllerProtocol(Protocol):
    """Controller capability for persisting player injury records."""

    def add_injury_record(
        self,
        player_id: int,
        injury_data: InjuryDataPayload,
    ) -> None:
        """Persist an injury record for the selected player."""

    def get_injury_return_preview(
        self, in_game_date: str, time_out: str, unit: str
    ) -> str:
        """Return `Back around dd/mm/yy` for a typed injury, or empty if incomplete."""

    def get_injury_played_through_warning(
        self, player_id: int, in_game_date: str, time_out: str, unit: str
    ) -> str | None:
        """Return a sentence if the player played too soon after the typed injury."""


@runtime_checkable
class SuspensionRecordControllerProtocol(Protocol):
    """Controller capability for persisting player suspension records."""

    def add_suspension_record(
        self,
        player_id: int,
        suspension_data: SuspensionDataPayload,
    ) -> None:
        """Persist a suspension record for the selected player."""


@runtime_checkable
class CareerDetailsControllerProtocol(Protocol):
    """Controller capability for retrieving current career metadata."""

    def get_current_career_details(self):
        """Return the currently active career metadata, if any."""


@runtime_checkable
class CompetitionControllerProtocol(Protocol):
    """Controller capability for managing active-career competitions."""

    def add_competition(self, competition: str) -> None:
        """Add a competition to the active career."""

    def remove_competition(self, competition: str) -> None:
        """Remove a competition from the active career."""


@runtime_checkable
class CareerMetadataControllerProtocol(Protocol):
    """Controller capability for metadata patch updates."""

    def update_career_metadata(self, updates: dict[str, object]) -> None:
        """Apply metadata updates to the active career."""


@runtime_checkable
class CareerSelectionControllerProtocol(Protocol):
    """Controller capability for career listing and activation."""

    def get_all_career_names(self) -> list[str]:
        """Return all available career names."""

    def activate_career(self, career_name: str) -> None:
        """Load and activate the selected career."""


@runtime_checkable
class CareerCreationControllerProtocol(Protocol):
    """Controller capability for creating new careers."""

    PROJECT_ROOT: Path

    def describe_matching_career(
        self, club_name: str, starting_season: str
    ) -> str | None:
        """Describe an existing career with this club and season, or None."""

    def save_new_career(
        self,
        club_name: str,
        manager_name: str,
        starting_season: str,
        half_length: int,
        match_difficulty: str,
        league: str,
    ) -> None:
        """Create and save a new career with the provided details."""


@runtime_checkable
class MatchOverviewControllerProtocol(Protocol):
    """Controller capability for match-overview staging and OCR kickoff."""

    screenshot_delay: int

    def buffer_match_overview(self, overview_data: MatchOverviewPayload) -> None:
        """Stage global match overview statistics."""

    def process_match_stats(self) -> None:
        """Trigger screenshot and OCR for match overview stats."""


@runtime_checkable
class TeamNameSuggestionsControllerProtocol(Protocol):
    """Controller capability for team-name autocomplete suggestions."""

    def get_known_team_names(self) -> list[str]:
        """Return team names known to the active career, for autocomplete UI."""

    def find_similar_team_names(self, name: str) -> list[str]:
        """Return known team names that look like a typo or variant of `name`."""


@runtime_checkable
class PlayerAttributeProcessorControllerProtocol(Protocol):
    """Controller capability for OCR-driven player attribute extraction."""

    def process_player_attributes(
        self,
        is_goalkeeper: bool,
        is_first_page: bool,
    ) -> None:
        """Trigger screenshot and OCR for player attribute capture."""


@runtime_checkable
class PlayerTransferControllerProtocol(Protocol):
    """Controller capability for selling and loan-state player actions."""

    def sell_player(self, player_id: int, in_game_date: str) -> None:
        """Sell the selected player on the provided in-game date."""

    def retire_player(self, player_id: int, in_game_date: str) -> None:
        """Retire the selected player on the provided in-game date."""

    def loan_out_player(
        self,
        player_id: int,
        in_game_date: str,
        length_seasons: float,
        wage_percentage: int,
    ) -> None:
        """Loan out the selected player for 0.5, 1 or 2 seasons from the date."""

    def return_loan_player(self, player_id: int, in_game_date: str) -> None:
        """Return the selected player from loan on the provided in-game date."""

    def end_loan_in_player(self, player_id: int, in_game_date: str) -> None:
        """End the selected loaned-in player's loan on the provided in-game date."""

    def buy_loaned_player(self, player_id: int, in_game_date: str) -> None:
        """Permanently buy the selected loaned-in player on the in-game date."""

    def get_player_club_status(self, player_id: int) -> PlayerClubStatus | None:
        """Describe where a player stands with the club, or None if unknown."""

    def check_early_loan_end(
        self, player_id: int, in_game_date: str
    ) -> datetime | None:
        """Return the scheduled loan end if the given date is before it."""


@runtime_checkable
class SidebarStateControllerProtocol(Protocol):
    """Controller capability for sidebar collapse state management."""

    def set_sidebar_collapse_state(self, sidebar_id: str, collapsed: bool) -> None:
        """Store collapsed state for a sidebar."""

    def get_sidebar_collapse_state(self, sidebar_id: str) -> bool:
        """Read collapsed state for a sidebar."""


@runtime_checkable
class PlayerPerformanceControllerProtocol(Protocol):
    """Controller capability for per-player match performance staging and OCR."""

    def buffer_player_performance(
        self,
        performance_data: PlayerPerformancePayload,
    ) -> None:
        """Stage one player's performance payload."""

    def process_player_stats(self, is_goalkeeper: bool = False) -> None:
        """Trigger OCR flow for player performance stats."""


@runtime_checkable
class SaveBufferedMatchControllerProtocol(Protocol):
    """Controller capability for committing buffered match payloads."""

    def save_buffered_match(self, force_save: bool = False) -> None:
        """Persist staged match data, optionally bypassing discrepancy checks."""


@runtime_checkable
class AddFinancialFrameControllerProtocol(
    BaseViewControllerProtocol,
    PlayerDropdownControllerProtocol,
    FinancialSaveControllerProtocol,
    FinancialPromptControllerProtocol,
    Protocol,
):
    """Composed controller capability required by AddFinancialFrame."""


@runtime_checkable
class PlayerBufferSaveControllerProtocol(Protocol):
    """Controller capability for buffering and saving player attributes."""

    def buffer_player_attributes(
        self,
        data: PlayerAttributePayload,
        is_goalkeeper: bool,
        is_first_page: bool = True,
    ) -> None:
        """Stage player attributes for later persistence."""

    def buffer_player_signing(self, signing: PlayerSigningPayload | None) -> None:
        """Stage re-signing or loan-in details for the buffered player."""

    def buffer_player_id(self, player_id: int | None) -> None:
        """Stage which existing player the buffered attributes are for (None: new)."""

    def find_players_named(self, name: str) -> list[PlayerNameMatch]:
        """Return existing players, current or departed, with the given name."""

    def find_similar_players(self, name: str) -> list[PlayerNameMatch]:
        """Return existing players whose names nearly match the given name."""

    def find_identical_player(
        self, name: str, position: str | None, age: int | None, nationality: str | None
    ) -> PlayerNameMatch | None:
        """Return the player matching name, position, age and nationality, if any."""

    def save_player(self) -> PlayerChoice:
        """Persist the buffered player payload and return the saved player."""


@runtime_checkable
class LiveMatchRatingControllerProtocol(Protocol):
    """Controller capability for computing and displaying live match ratings."""

    def get_live_match_rating(
        self, performance: PlayerPerformancePayload
    ) -> float | None:
        """Compute and display a match rating based on current buffered data."""


@runtime_checkable
class PlayerFormControllerProtocol(Protocol):
    """Controller capability for reading player form scores."""

    def get_squad_form(self) -> dict[int, PlayerForm]:
        """Return current form for every player, keyed by player id."""

    def get_player_form(self, player_id: int) -> PlayerForm | None:
        """Return current form for one player, or None if the player is not found."""


@runtime_checkable
class AddGKFrameControllerProtocol(
    BaseViewControllerProtocol,
    PlayerDropdownControllerProtocol,
    PlayerBufferSaveControllerProtocol,
    FinancialPromptControllerProtocol,
    Protocol,
):
    """Composed controller capability required by AddGKFrame."""


@runtime_checkable
class AddInjuryFrameControllerProtocol(
    BaseViewControllerProtocol,
    PlayerDropdownControllerProtocol,
    InjuryRecordControllerProtocol,
    Protocol,
):
    """Composed controller capability required by AddInjuryFrame."""


@runtime_checkable
class AddSuspensionFrameControllerProtocol(
    BaseViewControllerProtocol,
    PlayerDropdownControllerProtocol,
    SuspensionRecordControllerProtocol,
    Protocol,
):
    """Composed controller capability required by AddSuspensionFrame."""


@runtime_checkable
class AddMatchFrameControllerProtocol(
    BaseViewControllerProtocol,
    CareerDetailsControllerProtocol,
    MatchOverviewControllerProtocol,
    Protocol,
):
    """Composed controller capability required by AddMatchFrame."""


@runtime_checkable
class AddOutfieldFrame1ControllerProtocol(
    BaseViewControllerProtocol,
    PlayerDropdownControllerProtocol,
    PlayerBufferSaveControllerProtocol,
    PlayerAttributeProcessorControllerProtocol,
    Protocol,
):
    """Composed controller capability required by AddOutfieldFrame1."""


@runtime_checkable
class AddOutfieldFrame2ControllerProtocol(
    BaseViewControllerProtocol,
    PlayerBufferSaveControllerProtocol,
    FinancialPromptControllerProtocol,
    Protocol,
):
    """Composed controller capability required by AddOutfieldFrame2."""


@runtime_checkable
class CareerConfigFrameControllerProtocol(
    BaseViewControllerProtocol,
    CareerDetailsControllerProtocol,
    CompetitionControllerProtocol,
    CareerMetadataControllerProtocol,
    Protocol,
):
    """Composed controller capability required by CareerConfigFrame."""


@runtime_checkable
class CareerSelectFrameControllerProtocol(
    BaseViewControllerProtocol,
    CareerSelectionControllerProtocol,
    Protocol,
):
    """Composed controller capability required by CareerSelectFrame."""


@runtime_checkable
class CreateCareerFrameControllerProtocol(
    BaseViewControllerProtocol,
    CareerCreationControllerProtocol,
    Protocol,
):
    """Composed controller capability required by CreateCareerFrame."""


@runtime_checkable
class MainMenuFrameControllerProtocol(
    BaseViewControllerProtocol,
    CareerDetailsControllerProtocol,
    Protocol,
):
    """Composed controller capability required by MainMenuFrame."""


@runtime_checkable
class LeftPlayerFrameControllerProtocol(
    BaseViewControllerProtocol,
    PlayerDropdownControllerProtocol,
    PlayerTransferControllerProtocol,
    Protocol,
):
    """Composed controller capability required by LeftPlayerFrame."""


@runtime_checkable
class MatchAddedFrameControllerProtocol(
    BaseViewControllerProtocol,
    Protocol,
):
    """Composed controller capability required by MatchAddedFrame."""


@runtime_checkable
class MatchReviewControllerProtocol(
    BaseViewControllerProtocol,
    Protocol,
):
    """Controller capability for match discrepancy review and correction flows."""

    def get_match_review_context(
        self,
    ) -> tuple[
        MatchOverviewPayload,
        list[PlayerPerformancePayload],
        dict[str, dict[str, int | float]],
    ]:
        """Return (match overview, player performances, discrepancies)."""

    def submit_match_corrections(
        self,
        updated_overview: dict[str, int],
        updated_performances: dict[int, dict[str, int]],
    ) -> None:
        """Accept corrected team and player stats for re-validation and saving."""

    def cancel_match_review(self) -> None:
        """Abort the review without applying changes and restore prior state."""


@runtime_checkable
class MatchStatsFrameControllerProtocol(
    BaseViewControllerProtocol,
    TeamNameSuggestionsControllerProtocol,
    Protocol,
):
    """Composed controller capability required by MatchStatsFrame."""

    def buffer_match_overview(self, overview_data: MatchOverviewPayload) -> None:
        """Stage global match overview statistics."""

    def process_player_stats(self, is_goalkeeper: bool = False) -> None:
        """Trigger OCR flow for player performance stats."""

    def save_buffered_match(self, force_save: bool = False) -> None:
        """Persist staged match data, optionally bypassing discrepancy checks."""


@runtime_checkable
class PlayerLibraryFrameControllerProtocol(
    BaseViewControllerProtocol,
    PlayerAttributeProcessorControllerProtocol,
    Protocol,
):
    """Composed controller capability required by PlayerLibraryFrame."""

    screenshot_delay: int


@runtime_checkable
class DropdownValuesWidgetProtocol(Protocol):
    """Widget capability for replacing dropdown value collections."""

    def set_values(self, values: list[str]) -> None:
        """Replace available dropdown values with the provided list."""


@runtime_checkable
class PlayerDropdownMixinHostProtocol(WarningDialogProtocol, Protocol):
    """Host object contract required by PlayerDropdownMixin methods."""

    controller: PlayerDropdownControllerProtocol
    player_dropdown: DropdownValuesWidgetProtocol
    player_ids_by_label: dict[str, int]

    def enforce_player_database(
        self,
        only_gk: bool = False,
        only_outfield: bool = False,
        remove_on_loan: bool = False,
    ) -> list[PlayerChoice]:
        """Validate and return players suitable for dropdown population."""


@runtime_checkable
class FinancialOfferControllerProtocol(
    NavigationControllerProtocol,
    FinancialPromptControllerProtocol,
    Protocol,
):
    """Composed controller capability required by FinancialPromptMixin."""


class FinancialPromptMixinHostProtocol(WarningDialogProtocol, Protocol):
    """Host object contract required by FinancialPromptMixin methods."""

    controller: FinancialOfferControllerProtocol


@runtime_checkable
class PlayerSigningMixinHostProtocol(WarningDialogProtocol, Protocol):
    """Host object contract required by PlayerSigningMixin methods."""

    controller: PlayerBufferSaveControllerProtocol
    fonts: dict[str, ctk.CTkFont]
    loan_in_var: ctk.BooleanVar
    signing_available: bool
    loan_check: ctk.CTkCheckBox
    loan_frame: ctk.CTkFrame
    loan_length_var: ctk.StringVar
    loan_terms_frame: ctk.CTkFrame
    loan_length_menu: ctk.CTkOptionMenu
    loan_wage_entry: ctk.CTkEntry

    def show_error(self, title: str, message: str) -> None:
        """Display a blocking error dialog."""

    def apply_loan_controls_state(self) -> None:
        """Enable or disable the loan detail inputs to match the loan checkbox."""

    def _find_name_candidates(
        self, player_name: str
    ) -> tuple[str, str, list[PlayerNameMatch]] | None:
        """Find existing players the typed name might refer to, with the prompt."""

    def _refuse_duplicate(
        self,
        player_name: str,
        position: str | None,
        age: int | None,
        nationality: str | None,
    ) -> bool:
        """Refuse a new player who duplicates an existing one, showing a popup."""

    def _read_loan_signing(
        self, is_existing_player: bool
    ) -> tuple[bool, PlayerSigningPayload | None]:
        """Read the loan inputs into a signing payload, reporting invalid input."""


@runtime_checkable
class PerformanceBufferControllerProtocol(Protocol):
    """Controller capability for staged player-performance sidebar actions."""

    def get_buffered_player_performances(
        self,
        display_keys: list[str],
        id_key: str = "player_id",
        default: str = "-",
    ) -> DisplayRows:
        """Return currently buffered player performances for display."""

    def remove_player_from_buffer(self, player_id: int) -> None:
        """Remove a single player from the staged performance buffer."""


@runtime_checkable
class GKStatsFrameControllerProtocol(
    BaseViewControllerProtocol,
    PlayerDropdownControllerProtocol,
    SidebarStateControllerProtocol,
    PlayerPerformanceControllerProtocol,
    SaveBufferedMatchControllerProtocol,
    PerformanceBufferControllerProtocol,
    LiveMatchRatingControllerProtocol,
    Protocol,
):
    """Composed controller capability required by GKStatsFrame."""


@runtime_checkable
class PlayerStatsFrameControllerProtocol(
    BaseViewControllerProtocol,
    PlayerDropdownControllerProtocol,
    SidebarStateControllerProtocol,
    PlayerPerformanceControllerProtocol,
    SaveBufferedMatchControllerProtocol,
    PerformanceBufferControllerProtocol,
    LiveMatchRatingControllerProtocol,
    Protocol,
):
    """Composed controller capability required by PlayerStatsFrame."""


@runtime_checkable
class SidebarPopulateWidgetProtocol(Protocol):
    """Sidebar widget capability for refreshing display rows."""

    def populate(self, rows: DisplayRows) -> None:
        """Populate the sidebar with display-ready rows."""


@runtime_checkable
class PerformanceSidebarMixinHostProtocol(Protocol):
    """Host object contract required by PerformanceSidebarMixin methods."""

    controller: PerformanceBufferControllerProtocol
    performance_sidebar: SidebarPopulateWidgetProtocol

    def refresh_performance_sidebar(self) -> None:
        """Refresh the sidebar from the current staged performance buffer."""


@runtime_checkable
class EntryFocusMixinHostProtocol(Protocol):
    """Host object contract required by EntryFocusMixin methods."""

    theme: BaseViewThemeProtocol

    def _theme_color(self, widget: str, key: str) -> str:
        """Resolve an appearance-aware CTk theme token."""

    def apply_focus_flourishes(self, parent_widget: ctk.CTkBaseClass) -> None:
        """Apply recursive entry focus effects to child widgets."""


@runtime_checkable
class PopupListMixinHostProtocol(Protocol):
    """Host object contract required by `PopupListMixin` methods."""

    dropdown_popup: ctk.CTkToplevel | None
    dropdown_height: int
    _outside_click_bind_id: str | None
    _popup_scroll: ctk.CTkScrollableFrame | None
    _popup_opening: bool

    def cget(self, param: str) -> object:
        """Return a widget configuration option's current value."""

    def winfo_toplevel(self) -> ctk.CTk:
        """Return this widget's top-level window."""

    def _popup_anchor(self) -> ctk.CTkBaseClass:
        """Return the widget the popup positions itself under and sizes to."""

    def _popup_values(self) -> list[str]:
        """Return the current list of option strings to render in the popup."""

    def _popup_option_style(self) -> dict[str, str]:
        """Return extra CTkButton kwargs applied to each rendered option."""

    def _popup_takes_focus(self) -> bool:
        """Return whether opening the popup should force keyboard focus onto it."""

    def _on_popup_select(self, name: str) -> None:
        """Handle a selection event originating from inside the popup."""

    def _ensure_popup_open(self) -> None:
        """Create and position the popup Toplevel window, if not already open."""

    def _render_popup_options(self) -> None:
        """Clear and repopulate the popup's option buttons."""

    def _close_popup(self) -> None:
        """Destroy the popup Toplevel window if it exists."""

    def _bind_outside_click_close(self) -> None:
        """Bind a click handler that closes the popup only on an outside click."""

    def _unbind_outside_click_close(self) -> None:
        """Unbind this widget's outside-click handler only."""

    def _on_global_click(self, event: tk.Event) -> None:
        """Close the popup only when a click lands outside the anchor/popup."""


@runtime_checkable
class SemanticStyleRefreshable(Protocol):
    """Frame protocol for semantic theme/style refresh hooks."""

    def refresh_semantic_styles(self) -> None:
        """Refresh frame semantic styles after theme or state changes."""


@runtime_checkable
class OnShowLifecycle(Protocol):
    """Frame protocol for on-show lifecycle hooks."""

    def on_show(self) -> None:
        """Run per-frame lifecycle logic when a frame is raised."""


@runtime_checkable
class StatsPopulatable(Protocol):
    """Frame protocol for OCR-driven stat population hooks."""

    def populate_stats(self, stats: OCRStatsPayload) -> None:
        """Populate the frame with OCR-detected values."""
