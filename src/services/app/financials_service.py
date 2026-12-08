"""
FinancialsService - controller-facing financial-entry workflow.

This module defines FinancialsService, a thin service layer over DataManager for
recording a player's financial snapshot (wage, market value, contract and
clauses) and for the read-only lookups the Add Financials form needs.

The contract is typed the way the squad list shows it (`2y 9m`) and stored as an
expiry date. This module holds the parsing and validation of that text: an entry
is accepted only if it ends on 30 June or 31 December, and a rejection says what
was probably meant. A player on loan into the club has no typed contract: it is
the loan, so the form shows it read-only.

Responsibilities:
- Parse and validate typed contract text against the in-game date.
- Describe a contract for the form's live preview.
- Validate required context before saving, then delegate to DataManager.
- Surface consistent error boundaries with IncompleteDataError,
    ContractEntryError and DataPersistenceError.
"""

import logging
import re
from datetime import datetime, timedelta
from typing import cast

from src.contracts.backend import (
    CarriedFinancialField,
    ContractEntryState,
    FinancialCarryForward,
    FinancialDataPayload,
    FinancialEntryPayload,
)
from src.data_manager import DataManager
from src.exceptions import (
    ContractEntryError,
    DataPersistenceError,
    IncompleteDataError,
)
from src.schemas import FinancialSnapshot, Player
from src.utils import (
    add_months,
    contract_remaining_months,
    format_contract_expiry,
    format_contract_remaining,
    parse_in_game_date_string,
    parse_money,
)

logger = logging.getLogger(__name__)

CONTRACT_MAX_YEARS = 15
CONTRACT_MAX_MONTHS = 11

# 30 June, then 31 December: the only dates a contract can end on.
_JUNE_END = (6, 30)
_DECEMBER_END = (12, 31)

# Typed forms, e.g. "2y 9m", "2y9m", "2 9", "2y 9", "2 9m", "2y" and "2".
_ENTRY_PATTERN = re.compile(r"^(\d+)\s*y?\s*(?:(\d{1,2})\s*m?)?$", re.IGNORECASE)

_EDGE_SLACK = timedelta(days=2)
_DAY = timedelta(days=1)
_NO_DAYS = timedelta(0)


def _midnight(value: datetime) -> datetime:
    return value.replace(hour=0, minute=0, second=0, microsecond=0)


def _candidates(low: datetime, high: datetime, *, december: bool) -> list[datetime]:
    """Contract end dates `d` with `low <= d < high`, earliest first."""
    ends = (_JUNE_END, _DECEMBER_END) if december else (_JUNE_END,)
    found = [
        candidate
        for year in range(low.year - 1, high.year + 1)
        for month, day in ends
        if low <= (candidate := datetime(year, month, day)) < high
    ]
    return sorted(found)


def parse_contract_entry(text: str) -> tuple[int, int | None] | None:
    """Split typed contract text into (years, months).

    Months is None when only years were typed. Accepts forms like `2y 9m`, `2y9m`,
    `2 9`, `2y 9`, `2 9m`, `2y` and `2`; blank text means no contract (None).

    Raises:
        ContractEntryError: If the text is not one of those forms, the years
            exceed `CONTRACT_MAX_YEARS` or the months exceed `CONTRACT_MAX_MONTHS`.
    """
    cleaned = text.strip()
    if not cleaned:
        return None
    match = _ENTRY_PATTERN.match(cleaned)
    if match is None:
        raise ContractEntryError(
            f"Couldn't read '{cleaned}'. Enter the contract like 2y 9m."
        )
    years = int(match.group(1))
    months = int(match.group(2)) if match.group(2) is not None else None
    if years > CONTRACT_MAX_YEARS:
        raise ContractEntryError(
            f"Years must be between 0 and {CONTRACT_MAX_YEARS}, got {years}."
        )
    if months is not None and months > CONTRACT_MAX_MONTHS:
        raise ContractEntryError(
            f"Months must be between 0 and {CONTRACT_MAX_MONTHS}, got {months}."
        )
    return years, months


def contract_expiry_from_entry(text: str, on_date: datetime) -> datetime | None:
    """Turn typed contract text into an expiry date, rejecting anything invalid.

    With years and months (`2y 9m`) the game hides the days beyond the month, so
    the real expiry is in the month starting `2y 9m` after `on_date`. It is
    accepted only if a contract end date (30 June or 31 December) falls in that
    month. On 1 July, whole years (`3y 0m`) also accept the 30 June a day earlier:
    that is how the game shows contracts on the first day of a career.

    With years only (`2y`, `2`) the game truncated, so the expiry is the 30 June
    in the following twelve months. It is rejected when that is not clear-cut
    (within two days of a year boundary, e.g. on 01/07), because the answer could
    be either of two years.

    Returns:
        datetime | None: The expiry, or None for blank text (no contract known).

    Raises:
        ContractEntryError: With a message saying what is wrong and, where it can,
            what was probably meant.
    """
    parsed = parse_contract_entry(text)
    if parsed is None:
        return None
    on_date = _midnight(on_date)
    years, months = parsed
    if months is None:
        return _expiry_from_years(years, on_date, text.strip())
    return _expiry_from_years_and_months(years, months, on_date, text.strip())


def _expiry_from_years(years: int, on_date: datetime, text: str) -> datetime:
    low = add_months(on_date, 12 * years)
    high = add_months(on_date, 12 * (years + 1))
    strict = _candidates(low, high, december=False)
    loose = _candidates(low - _EDGE_SLACK, high + _EDGE_SLACK, december=False)
    if len(strict) != 1 or len(loose) != 1:
        raise ContractEntryError(
            f"'{text}' is unclear on this date. Enter years and months, e.g. 3y 0m."
        )
    return strict[0]


def _expiry_from_years_and_months(
    years: int, months: int, on_date: datetime, text: str
) -> datetime:
    total = 12 * years + months
    low = add_months(on_date, total)
    high = add_months(on_date, total + 1)
    # The first-day reading (`3y 0m` on 01/07 for 30 June) is a day early
    slack = _DAY if (on_date.month, on_date.day) == (7, 1) and months == 0 else _NO_DAYS
    found = _candidates(low - slack, high, december=True)
    if not found:
        raise ContractEntryError(_mismatch_message(text, on_date, low, high))
    if found[0] < on_date:
        raise ContractEntryError(f"'{text}' has already ended.")
    return found[0]


def _mismatch_message(
    text: str, on_date: datetime, low: datetime, high: datetime
) -> str:
    """Explain why years and months don't land on a contract end date."""
    nearby = [
        candidate
        for candidate in _candidates(
            add_months(low, -12), add_months(high, 12), december=True
        )
        if candidate >= on_date
    ]
    message = f"{text} doesn't end on 30 June or 31 December."
    if not nearby:
        return message + " Check the date and contract."
    closest = min(nearby, key=lambda candidate: abs(candidate - low))
    left = format_contract_remaining(contract_remaining_months(closest, on_date))
    return f"{message} Did you mean {left}?"


def describe_contract(expiry: datetime, on_date: datetime) -> str:
    """Describe a contract in full, e.g. `Expires 30 Jun 2029 (2y 9m left)`."""
    left = format_contract_remaining(contract_remaining_months(expiry, on_date))
    return f"Expires {format_contract_expiry(expiry)} ({left} left)"


# Money and clause fields that a blank entry carries forward from the last snapshot,
# in form order, with the form's name for each. Wage and market value are required
# when there is nothing to carry.
_CARRIED_FIELDS = (
    ("wage", "Wage"),
    ("market_value", "Market Value"),
    ("release_clause", "Release Clause"),
    ("sell_on_clause", "Sell On Clause (%)"),
)
_REQUIRED_FIELDS = frozenset({"wage", "market_value"})


# A typed wage or market value this many times above or below the last entry is
# more likely a stray or missing zero than real growth.
FINANCIAL_JUMP_FACTOR = 5
_JUMP_FIELDS = (("wage", "Wage"), ("market_value", "Market Value"))


def _typed_amount(value: object) -> int | None:
    """Read a typed amount as a positive whole number; blank, zero or junk is None."""
    amount = parse_money(value) if isinstance(value, str) else value
    return amount if isinstance(amount, int) and amount > 0 else None


def financial_entry_warnings(
    previous: FinancialSnapshot | None, financial_data: FinancialEntryPayload
) -> list[str]:
    """List the typed values that look wrong next to the player's last entry.

    Only typed fields are compared: a blank field takes the last entry's value, so
    it cannot jump. Pure: no I/O.

    - A typed wage or market value more than `FINANCIAL_JUMP_FACTOR` times above
      or below the previous entry's (usually an extra or missing zero).
    - A typed release clause below the market value, which the game allows but is
      unusual. The market value is the typed one, else the previous entry's.

    Args:
        previous (FinancialSnapshot | None): The player's last entry on or before
            the in-game date, if any.
        financial_data (FinancialEntryPayload): The entry as typed.

    Returns:
        list[str]: One sentence per concern; empty when nothing looks wrong.
    """
    warnings: list[str] = []
    if previous is not None:
        for key, label in _JUMP_FIELDS:
            typed = _typed_amount(financial_data.get(key))
            before = cast("int", getattr(previous, key))
            if typed is None or before <= 0:
                continue
            if typed > before * FINANCIAL_JUMP_FACTOR:
                warnings.append(
                    f"{label} {typed:,} is {typed / before:.1f}x the last entry "
                    f"({before:,})."
                )
            elif typed * FINANCIAL_JUMP_FACTOR < before:
                warnings.append(
                    f"{label} {typed:,} is {before / typed:.1f}x lower than the "
                    f"last entry ({before:,})."
                )

    release = _typed_amount(financial_data.get("release_clause"))
    market_value = _typed_amount(financial_data.get("market_value"))
    if market_value is None and previous is not None:
        market_value = previous.market_value
    if release is not None and market_value is not None and release < market_value:
        warnings.append(
            f"Release Clause {release:,} is below the Market Value "
            f"({market_value:,}). The game allows this, but it is unusual."
        )
    return warnings


def _contract_state(
    *,
    valid: bool = True,
    expiry: datetime | None = None,
    message: str = "",
    loan_locked: bool = False,
    carried: bool = False,
) -> ContractEntryState:
    """Build a `ContractEntryState`, defaulting to a valid, uncarried, empty one."""
    return {
        "loan_locked": loan_locked,
        "valid": valid,
        "expiry": expiry,
        "message": message,
        "carried": carried,
    }


def _is_blank(value: object) -> bool:
    """Whether a typed financial value is blank (a typed `0` is a value)."""
    return value is None or (isinstance(value, str) and not value.strip())


def _display_value(key: str, value: int) -> str:
    """Format a carried number for the warning, e.g. `50,000` or `10%`."""
    return f"{value}%" if key == "sell_on_clause" else f"{value:,}"


class FinancialsService:
    """Coordinator for financial snapshots and their contract entry.

    Provides validation, error handling, and routing between the UI layer and
    the underlying data manager for player financial data.
    """

    def __init__(self, data_manager: DataManager) -> None:
        """Initialize the financials service with a shared DataManager instance.

        Args:
            data_manager (DataManager): Persistence layer used for player reads
                and financial writes.
        """
        self._data_manager = data_manager

    def get_contract_entry_state(
        self, player_id: int, contract_left: str, in_game_date: str
    ) -> ContractEntryState:
        """Work out what the financials form should show for the contract entry.

        A player on loan into the club has no entry: the contract is the loan, so
        the state is locked and describes when it ends. For anyone else the typed
        text is checked against the in-game date: the state previews the expiry it
        gives, or carries the reason it was rejected. A blank entry uses the
        player's previous contract, if it is still running on that date. Nothing is
        saved.

        Args:
            player_id (int): Id of the selected player.
            contract_left (str): Contract text as typed (e.g. `2y 9m`); may be blank.
            in_game_date (str): The in-game date as typed; may be blank or invalid.

        Returns:
            ContractEntryState: The preview, rejection or loan description.
        """
        player = self._data_manager.find_player_by_id(player_id)
        on_date = self._try_parse_date(in_game_date)
        loan_expiry = player.loan_in_contract_expiry if player is not None else None
        if loan_expiry is not None:
            return self._loan_state(loan_expiry, on_date)

        if not contract_left.strip():
            return self._blank_contract_state(player, on_date)
        if on_date is None:
            return _contract_state(
                message="Enter the in-game date to check the contract."
            )
        try:
            expiry = contract_expiry_from_entry(contract_left, on_date)
        except ContractEntryError as error:
            return _contract_state(valid=False, message=str(error))
        message = "" if expiry is None else describe_contract(expiry, on_date)
        return _contract_state(expiry=expiry, message=message)

    @staticmethod
    def _loan_state(
        loan_expiry: datetime, on_date: datetime | None
    ) -> ContractEntryState:
        """Describe the read-only contract of a player on loan into the club."""
        text = f"On loan: contract ends {format_contract_expiry(loan_expiry)}"
        if on_date is not None:
            left = format_contract_remaining(
                contract_remaining_months(loan_expiry, on_date)
            )
            text += f" ({left} left)"
        return _contract_state(expiry=loan_expiry, message=text, loan_locked=True)

    def _blank_contract_state(
        self, player: Player | None, on_date: datetime | None
    ) -> ContractEntryState:
        """State for a blank contract entry: the previous contract, or none."""
        previous = self._previous_snapshot(player, on_date)
        if on_date is None and player is not None and player.financial_history:
            return _contract_state(
                message="Enter the in-game date to see which contract is used."
            )
        expiry = None if previous is None else previous.contract_expiry
        if on_date is None or expiry is None:
            return _contract_state(message="No contract will be recorded.")
        if expiry < on_date:
            return _contract_state(
                valid=False,
                message=(
                    f"The previous contract ended on {format_contract_expiry(expiry)}. "
                    "Enter the new contract."
                ),
            )
        return _contract_state(
            expiry=expiry,
            carried=True,
            message=(
                "Blank: using the previous contract. "
                f"{describe_contract(expiry, on_date)}"
            ),
        )

    @staticmethod
    def _previous_snapshot(
        player: Player | None, on_date: datetime | None
    ) -> FinancialSnapshot | None:
        """Return the latest financial snapshot on or before `on_date`, or None.

        Never a later one: carrying a future value into the past would be wrong.
        """
        if player is None or on_date is None:
            return None
        earlier = [s for s in player.financial_history if s.in_game_date <= on_date]
        return max(earlier, key=lambda snapshot: snapshot.in_game_date, default=None)

    def get_financial_carry_forward(
        self, player_id: int, financial_data: FinancialEntryPayload, in_game_date: str
    ) -> FinancialCarryForward:
        """List the blank fields that will take the player's last entry's values.

        Args:
            player_id (int): Id of the selected player.
            financial_data (FinancialEntryPayload): The entry as typed; blank
                fields are None, missing or empty text.
            in_game_date (str): The in-game date as typed.

        Returns:
            FinancialCarryForward: The fields that will be carried (with display
                values), the required fields that cannot be, and the date of the
                entry being carried from.
        """
        player = self._data_manager.find_player_by_id(player_id)
        previous = self._previous_snapshot(player, self._try_parse_date(in_game_date))
        _, carried, missing = self._resolve_blanks(previous, financial_data)

        state = self.get_contract_entry_state(
            player_id, financial_data.get("contract_left") or "", in_game_date
        )
        on_date = self._try_parse_date(in_game_date)
        if state["carried"] and state["expiry"] is not None and on_date is not None:
            carried.append(
                {
                    "key": "contract_left",
                    "label": "Contract",
                    "value": describe_contract(state["expiry"], on_date),
                }
            )
        return {
            "carried": carried,
            "missing": missing,
            "from_date": previous.in_game_date if previous is not None else None,
        }

    def get_financial_entry_warnings(
        self, player_id: int, financial_data: FinancialEntryPayload, in_game_date: str
    ) -> list[str]:
        """List concerns about the typed values, compared with the last entry.

        Args:
            player_id (int): Id of the selected player.
            financial_data (FinancialEntryPayload): The entry as typed.
            in_game_date (str): The in-game date as typed.

        Returns:
            list[str]: Sentences describing values that look wrong; empty if none.
        """
        player = self._data_manager.find_player_by_id(player_id)
        previous = self._previous_snapshot(player, self._try_parse_date(in_game_date))
        return financial_entry_warnings(previous, financial_data)

    @staticmethod
    def _resolve_blanks(
        previous: FinancialSnapshot | None, financial_data: FinancialEntryPayload
    ) -> tuple[dict[str, int | str], list[CarriedFinancialField], list[str]]:
        """Split an entry into typed values, carried fields and missing required ones.

        Returns:
            tuple: The values to save (typed ones, plus carried ones from
                `previous`), the carried fields for display, and the labels of
                required fields that are blank with nothing to carry.
        """
        values: dict[str, int | str] = {}
        carried: list[CarriedFinancialField] = []
        missing: list[str] = []
        for key, label in _CARRIED_FIELDS:
            typed = financial_data.get(key)
            if not _is_blank(typed):
                values[key] = cast("int | str", typed)
            elif previous is not None:
                value = cast("int", getattr(previous, key))
                values[key] = value
                carried.append(
                    {"key": key, "label": label, "value": _display_value(key, value)}
                )
            elif key in _REQUIRED_FIELDS:
                missing.append(label)
        return values, carried, missing

    @staticmethod
    def _try_parse_date(text: str) -> datetime | None:
        """Parse an in-game date typed by the user, or None if blank or invalid."""
        if not text or not text.strip():
            return None
        try:
            return parse_in_game_date_string(text.strip())
        except ValueError:
            return None

    def save_financial_data(
        self,
        player_id: int,
        financial_data: FinancialEntryPayload,
        in_game_date: str,
    ) -> None:
        """Validate and persist financial details for a specific player.

        Ensures core context fields are present, fills any blank field from the
        player's last entry, resolves the typed contract to an expiry date (or, for
        a player on loan into the club, takes the loan's), then delegates financial
        data storage to the DataManager while wrapping backend failures for the UI.

        Args:
            player_id (int): Id of the player whose financial data is being saved.
            financial_data (FinancialEntryPayload): Dictionary of financial
                fields captured from the UI (e.g., wage, value, contract left as
                typed).
            in_game_date (str): In-game date associated with this financial snapshot.

        Raises:
            IncompleteDataError: If the financial data or in-game date is missing,
                blank, or empty, or a required field is blank for a player with no
                earlier entry to take it from.
            ContractEntryError: If the typed contract does not end on 30 June or
                31 December for that in-game date, or the previous contract used
                for a blank entry has already ended.
            DataPersistenceError: If the backend fails to validate or persist the
                financial data payload.
        """
        # Validate critical context before hitting the DataManager
        if not financial_data:
            logger.error(
                "Financial save aborted: No data provided for player %s.",
                player_id,
            )
            raise IncompleteDataError("Cannot save: Financial data fields are empty.")

        if not in_game_date or not in_game_date.strip():
            logger.error("Financial save aborted: In-game date is missing.")
            raise IncompleteDataError("Cannot save: In-game date is required.")

        state = self.get_contract_entry_state(
            player_id, financial_data.get("contract_left") or "", in_game_date
        )
        if not state["valid"]:
            raise ContractEntryError(state["message"])
        player = self._data_manager.find_player_by_id(player_id)
        previous = self._previous_snapshot(player, self._try_parse_date(in_game_date))
        values, _, missing = self._resolve_blanks(previous, financial_data)
        if missing:
            raise IncompleteDataError(
                f"Cannot save: {', '.join(missing)} must be entered "
                "(this player has no earlier financial entry to use)."
            )
        payload = cast(
            "FinancialDataPayload", {**values, "contract_expiry": state["expiry"]}
        )

        logger.info("Initiating financial save for player %s", player_id)
        try:
            self._data_manager.add_financial_data(
                player_id,
                payload,
                in_game_date,
            )
        except Exception as e:
            logger.error(
                "Failed to persist financial data for player %s: %s",
                player_id,
                e,
                exc_info=True,
            )
            raise DataPersistenceError(
                f"Backend failed to save financial data: {e}"
            ) from e

    def has_financial_data(self, player_id: int) -> bool:
        """Return whether a player has at least one financial snapshot.

        Args:
            player_id (int): Id of the player to look up.

        Returns:
            bool: True if the player has financial history; False if they have
            none or do not exist.
        """
        player = self._data_manager.find_player_by_id(player_id)
        return player is not None and player.current_financials is not None

    def get_last_financial_reference_date(self, player_id: int) -> datetime | None:
        """Return the best available reference date for a new financial snapshot.

        Prefers the player's most recent financial snapshot date. Falls back to
        their most recent attribute snapshot date if no financial history
        exists yet, since a player can't have financial data before they
        existed in the save.

        Args:
            player_id (int): Id of the player to look up.

        Returns:
            datetime | None: The reference in-game date, or None if the player
            doesn't exist or has neither financial nor attribute history yet.
        """
        player = self._data_manager.find_player_by_id(player_id)
        if player is None:
            return None
        if player.current_financials is not None:
            return player.current_financials.in_game_date
        if player.current_attributes is not None:
            return player.current_attributes.in_game_date
        return None
