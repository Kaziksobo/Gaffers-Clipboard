"""Domain schemas and validation contracts for Gaffer's Clipboard.

This module defines the Pydantic models that represent persistent application
data and structured payloads exchanged between services and UI workflows. It
is the single source of truth for field constraints, normalization rules, and
cross-field business validation.

Model groups:
- Player timeline models for attribute snapshots, financial history, injuries,
    and core player identity fields.
- Match models for fixture context, team statistics, and polymorphic player
    performance records.
- Career metadata models for save configuration and lightweight listing views.

Validation strategy:
- Field constraints enforce numeric ranges, text patterns, and required
    structure.
- Date validators accept both UI-entered date strings and ISO timestamps for
    robust JSON round-tripping.
- Model validators enforce internal consistency between related fields.
- Discriminated unions keep polymorphic histories type-safe without losing
    strict validation guarantees.

Keeping these schemas centralized ensures consistent behavior across loading,
saving, and UI-driven service operations.
"""

import datetime as dt
import logging
from abc import ABC
from typing import Annotated, Any, Literal, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from src.utils import (
    capitalize_competition_name,
    is_contract_expiry_date,
    loan_end_date,
    loan_in_contract_expiry,
    outfield_pair_violations,
    parse_in_game_date_string,
    rate_count_violations,
)

logger = logging.getLogger(__name__)

# Enums and constants
DifficultyLevel = Literal[
    "Beginner",
    "Amateur",
    "Semi-Pro",
    "Professional",
    "World Class",
    "Legendary",
    "Ultimate",
]
PositionType = Literal[
    "GK",
    "LB",
    "RB",
    "CB",
    "LWB",
    "RWB",
    "CDM",
    "CM",
    "CAM",
    "LM",
    "RM",
    "LW",
    "RW",
    "ST",
]

# Shared numeric bounds
ATTRIBUTE_RATING_MIN = 1
ATTRIBUTE_RATING_MAX = 99

PLAYER_AGE_MIN = 13
PLAYER_AGE_MAX = 60
PLAYER_WEIGHT_MIN = 100
PLAYER_WEIGHT_MAX = 400

FINANCIAL_MIN_VALUE = 0
FINANCIAL_SELL_ON_CLAUSE_MIN = 0
FINANCIAL_SELL_ON_CLAUSE_MAX = 100

MATCH_YELLOW_CARDS_MIN = 0
MATCH_YELLOW_CARDS_MAX = 16

# Career metadata bounds
CAREER_HALF_LENGTH_MIN = 4
CAREER_HALF_LENGTH_MAX = 20


class BaseAttributeSnapshot(BaseModel, ABC):
    """Represent a base snapshot of a player's attributes at a specific time.

    Provides common timing and positional fields that are shared across all
    attribute snapshot types.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    datetime: dt.datetime
    in_game_date: dt.datetime
    position: str | None = Field(
        default=None, description="Specific position (e.g. ST, LB)"
    )

    @field_validator("in_game_date", mode="before")
    @classmethod
    def parse_in_game_date(cls, value: str | dt.datetime) -> dt.datetime:
        """Convert string in dd/mm/yy, dd/mm/yyyy or ISO format to datetime object."""
        if isinstance(value, dt.datetime):
            return value
        if isinstance(value, str):
            return parse_in_game_date_string(value)
        raise ValueError(
            f"in_game_date must be a string or datetime, got {type(value)}"
        )


class GKAttributeSnapshot(BaseAttributeSnapshot):
    """Represent a snapshot of a goalkeeper's core attributes at a specific time.

    Captures key goalkeeping skills used to track development and performance
    over a career.
    """

    position_type: Literal["GK"] = Field(
        default="GK", description="Discriminator for GK attributes"
    )
    diving: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    handling: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    kicking: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    reflexes: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    positioning: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)


class OutfieldAttributeSnapshot(BaseAttributeSnapshot):
    """Represent a snapshot of an outfield player's core attributes at a specific time.

    Captures key physical, mental, and technical skills used to track
    development and performance over a career.
    """

    position_type: Literal["Outfield"] = Field(
        default="Outfield", description="Discriminator for Outfield attributes"
    )
    # Physical
    acceleration: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    sprint_speed: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    agility: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    balance: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    jumping: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    stamina: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    strength: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)

    # Mental
    aggression: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    att_position: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    composure: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    interceptions: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    reactions: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    vision: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    defensive_awareness: int = Field(
        ge=ATTRIBUTE_RATING_MIN,
        le=ATTRIBUTE_RATING_MAX,
    )

    # Technical
    ball_control: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    crossing: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    curve: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    dribbling: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    fk_accuracy: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    finishing: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    heading_accuracy: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    long_pass: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    long_shots: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    penalties: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    short_pass: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    shot_power: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    slide_tackle: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    stand_tackle: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)
    volleys: int = Field(ge=ATTRIBUTE_RATING_MIN, le=ATTRIBUTE_RATING_MAX)


class FinancialSnapshot(BaseModel):
    """Represent a snapshot of a player's financial details at a specific time.

    Captures wage, market value, contract terms, and clauses used to track a
    player's financial history over a career.

    The contract is stored as `contract_expiry`: the date it ends on, which is
    always 30 June (31 December for a six-month summer loan in). `None` means no
    contract was recorded. Years and months left is derived from it and the
    snapshot's date (`contract_remaining_months` in `src.utils`). Files that
    still hold the old truncated `contract_length` are refused:
    `scripts/migrate_contract_expiry.py` converts them.
    """

    datetime: dt.datetime
    in_game_date: dt.datetime
    wage: int = Field(ge=FINANCIAL_MIN_VALUE)
    market_value: int = Field(ge=FINANCIAL_MIN_VALUE)
    contract_expiry: dt.datetime | None = None
    release_clause: int = Field(default=0, ge=FINANCIAL_MIN_VALUE)
    sell_on_clause: int = Field(
        default=0,
        ge=FINANCIAL_SELL_ON_CLAUSE_MIN,
        le=FINANCIAL_SELL_ON_CLAUSE_MAX,
    )

    @staticmethod
    def _parse_numeric_like(value: int | str | None) -> int | None:
        """Normalize integer-like UI values, including comma-formatted strings."""
        if isinstance(value, int):
            return value

        if isinstance(value, str):
            cleaned = value.replace(",", "").strip()
            if not cleaned:
                return None
            try:
                return int(cleaned)
            except ValueError as e:
                raise ValueError(
                    f"Expected an integer-like numeric value, got '{value}'"
                ) from e

        return value

    @field_validator("wage", "market_value", mode="before")
    @classmethod
    def parse_required_financial_numbers(cls, value: int | str | None) -> int:
        """Parse required money fields from int or formatted numeric strings."""
        parsed = cls._parse_numeric_like(value)
        if parsed is None:
            raise ValueError("Required financial value cannot be empty.")
        return parsed

    @field_validator("release_clause", "sell_on_clause", mode="before")
    @classmethod
    def parse_optional_financial_numbers(cls, value: int | str | None) -> int:
        """Parse optional money/term fields, defaulting empty values to 0."""
        parsed = cls._parse_numeric_like(value)
        return 0 if parsed is None else parsed

    @model_validator(mode="before")
    @classmethod
    def refuse_unmigrated_contract(cls, data: object) -> object:
        """Refuse a snapshot that still stores the old `contract_length`.

        Ignoring it would silently drop the recorded contract on the next save.
        """
        if isinstance(data, dict) and "contract_length" in data:
            raise ValueError(
                "This file stores contract_length, which is no longer read. Run "
                "scripts/migrate_contract_expiry.py to convert it to contract_expiry."
            )
        return data

    @field_validator("contract_expiry", mode="before")
    @classmethod
    def parse_contract_expiry(
        cls, value: str | dt.datetime | None
    ) -> dt.datetime | None:
        """Parse the expiry and require it to be a contract end date."""
        if value is None:
            return None
        if isinstance(value, str):
            value = parse_in_game_date_string(value)
        if not isinstance(value, dt.datetime):
            raise ValueError(
                f"contract_expiry must be a string or datetime, got {type(value)}"
            )
        if not is_contract_expiry_date(value):
            raise ValueError(
                f"contract_expiry must be 30 June or 31 December, got {value:%d/%m/%Y}"
            )
        return value

    @field_validator("in_game_date", mode="before")
    @classmethod
    def parse_in_game_date(cls, value: str | dt.datetime) -> dt.datetime:
        """Convert string in dd/mm/yy, dd/mm/yyyy or ISO format to datetime object."""
        if isinstance(value, dt.datetime):
            return value
        if isinstance(value, str):
            return parse_in_game_date_string(value)
        raise ValueError(
            f"in_game_date must be a string or datetime, got {type(value)}"
        )


class InjuryRecord(BaseModel):
    """Represent a single injury record for a player.

    Captures when the injury occurred, what happened, and how long the player
    is expected to be unavailable.
    """

    datetime: dt.datetime
    in_game_date: dt.datetime
    injury_detail: str
    time_out: int = Field(ge=0)
    time_out_unit: Literal["Days", "Weeks", "Months"]

    @field_validator("in_game_date", mode="before")
    @classmethod
    def parse_in_game_date(cls, value: str | dt.datetime) -> dt.datetime:
        """Convert string in dd/mm/yy, dd/mm/yyyy or ISO format to datetime object."""
        if isinstance(value, dt.datetime):
            return value
        if isinstance(value, str):
            return parse_in_game_date_string(value)
        raise ValueError(
            f"in_game_date must be a string or datetime, got {type(value)}"
        )


class SuspensionRecord(BaseModel):
    """Represent a single suspension record for a player.

    Captures when the suspension occurred, why it happened, and how many
    matches the player is banned for. Unlike injuries, suspensions in EA FC
    Career Mode are always match-count bans, never calendar-time based.
    """

    datetime: dt.datetime
    in_game_date: dt.datetime
    reason: Literal["Red Card", "Accumulated Yellow Cards", "Other"]
    suspension_detail: str = ""
    matches_out: int = Field(ge=1)

    @field_validator("in_game_date", mode="before")
    @classmethod
    def parse_in_game_date(cls, value: str | dt.datetime) -> dt.datetime:
        """Convert string in dd/mm/yy, dd/mm/yyyy or ISO format to datetime object."""
        if isinstance(value, dt.datetime):
            return value
        if isinstance(value, str):
            return parse_in_game_date_string(value)
        raise ValueError(
            f"in_game_date must be a string or datetime, got {type(value)}"
        )


MovementKind = Literal[
    "signed",
    "sold",
    "retired",
    "loaned_out",
    "loan_return",
    "loaned_in",
    "loan_in_ended",
    "loan_bought",
]

LOAN_LENGTH_SEASONS_OPTIONS: tuple[float, ...] = (0.5, 1.0, 2.0)
LOAN_WAGE_PERCENTAGE_MIN = 0
LOAN_WAGE_PERCENTAGE_MAX = 100


class LoanTerms(BaseModel):
    """Terms of a loan.

    Records how long the loan was agreed for (in seasons) and the share of the
    player's wage paid by the club the player is on loan *at*: the club itself
    for a loan in, the other club for a loan out. `wage_percentage` is optional
    in the schema only so a loan out saved without one still loads; new loans
    always record it.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    length_seasons: float
    wage_percentage: int | None = Field(
        default=None, ge=LOAN_WAGE_PERCENTAGE_MIN, le=LOAN_WAGE_PERCENTAGE_MAX
    )

    @field_validator("length_seasons")
    @classmethod
    def validate_length_seasons(cls, value: float) -> float:
        """Restrict loan length to the lengths the game offers."""
        if value not in LOAN_LENGTH_SEASONS_OPTIONS:
            options = ", ".join(str(option) for option in LOAN_LENGTH_SEASONS_OPTIONS)
            raise ValueError(f"length_seasons must be one of {options}, got {value}")
        return value


class PlayerMovement(BaseModel):
    """A dated change in a player's relationship with the club.

    `in_game_date` is optional only because pre-history career data recorded a
    loan-out without a date; every other kind of movement requires one.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: MovementKind
    in_game_date: dt.datetime | None = None
    loan_terms: LoanTerms | None = None
    automatic: bool = Field(
        default=False,
        description="True when the app recorded this because a loan ran out",
    )
    datetime: dt.datetime | None = Field(
        default=None, description="When the record was entered, if known"
    )

    @field_validator("in_game_date", mode="before")
    @classmethod
    def parse_in_game_date(cls, value: str | dt.datetime | None) -> dt.datetime | None:
        """Convert string in dd/mm/yy, dd/mm/yyyy or ISO format to datetime object."""
        if value is None:
            return None
        if isinstance(value, dt.datetime):
            return value
        if isinstance(value, str):
            return parse_in_game_date_string(value)
        raise ValueError(
            f"in_game_date must be a string or datetime, got {type(value)}"
        )

    @model_validator(mode="after")
    def validate_movement(self) -> "PlayerMovement":
        """Check the date and loan terms each kind of movement needs."""
        if self.in_game_date is None and (
            self.kind != "loaned_out" or self.loan_terms is not None
        ):
            raise ValueError(f"in_game_date is required for '{self.kind}' movements")
        terms = self.loan_terms
        if self.kind == "loaned_in":
            if terms is None or terms.wage_percentage is None:
                raise ValueError(
                    "loan length and wage percentage are required for 'loaned_in'"
                )
        elif self.kind != "loaned_out" and terms is not None:
            raise ValueError(f"loan_terms are not valid for '{self.kind}' movements")
        return self


# Movements that put a player in the squad (or back in it) from their own day.
_ARRIVAL_KINDS: frozenset[str] = frozenset(
    {"signed", "loaned_in", "loan_return", "loan_bought"}
)


class _ClubStatus(BaseModel):
    """Club status obtained by replaying a movement history."""

    sold: bool = False
    date_sold: dt.datetime | None = None
    loaned_out: bool = False
    loan_in_terms: LoanTerms | None = None
    open_loan: PlayerMovement | None = None
    date_left: dt.datetime | None = None
    departed: bool = False
    retired: bool = False


def replay_movements(movements: list[PlayerMovement]) -> _ClubStatus:
    """Replay movements in order to derive a player's current club status."""
    status = _ClubStatus()
    for move in movements:
        match move.kind:
            case "signed":
                status = _ClubStatus()
            case "sold":
                status = _ClubStatus(
                    sold=True,
                    date_sold=move.in_game_date,
                    departed=True,
                )
            case "retired":
                status = _ClubStatus(
                    departed=True, retired=True, date_left=move.in_game_date
                )
            case "loaned_out":
                status.loaned_out = True
                status.open_loan = move
            case "loan_return":
                status.loaned_out = False
                status.open_loan = None
            case "loaned_in":
                status = _ClubStatus(loan_in_terms=move.loan_terms, open_loan=move)
            case "loan_in_ended":
                status = _ClubStatus(departed=True, date_left=move.in_game_date)
            case "loan_bought":
                status.loan_in_terms = None
                status.open_loan = None
    return status


def _earliest_snapshot_date(snapshots: list[object]) -> dt.datetime | None:
    """Return the earliest in-game date among raw or parsed attribute snapshots."""
    dates: list[dt.datetime] = []
    for snapshot in snapshots:
        value = (
            cast("dict[str, object]", snapshot).get("in_game_date")
            if isinstance(snapshot, dict)
            else getattr(snapshot, "in_game_date", None)
        )
        try:
            if isinstance(value, str):
                dates.append(parse_in_game_date_string(value))
            elif isinstance(value, dt.datetime):
                dates.append(value)
        except ValueError:
            continue  # the snapshot's own validation reports a bad date
    return min(dates) if dates else None


def _legacy_date_sold(value: object) -> dt.datetime:
    """Parse a legacy `date_sold` value, which a sold player must have."""
    if value is None:
        raise ValueError("date_sold must be provided if player is sold")
    if isinstance(value, dt.datetime):
        return value
    if isinstance(value, str):
        return parse_in_game_date_string(value)
    raise ValueError(f"date_sold must be a string or datetime, got {type(value)}")


def _loan_in_expiry(loan: PlayerMovement | None) -> dt.datetime | None:
    """Contract expiry of an open loan-in movement, or None for anything else."""
    if (
        loan is None
        or loan.kind != "loaned_in"
        or loan.loan_terms is None
        or loan.in_game_date is None
    ):
        return None
    return loan_in_contract_expiry(loan.in_game_date, loan.loan_terms.length_seasons)


def _fold_legacy_status(data: dict[str, Any]) -> dict[str, Any]:
    """Fold the pre-history `sold` / `date_sold` / `loaned` keys into a history."""
    data = dict(data)
    sold = data.pop("sold", False)
    date_sold = data.pop("date_sold", None)
    loaned = data.pop("loaned", False)
    if data.get("movement_history"):
        return data

    history: list[dict[str, object]] = []
    first_seen = _earliest_snapshot_date(data.get("attribute_history") or [])
    if first_seen is not None:
        history.append({"kind": "signed", "in_game_date": first_seen})
    if sold:
        history.append({"kind": "sold", "in_game_date": _legacy_date_sold(date_sold)})
    elif loaned:
        history.append({"kind": "loaned_out"})
    data["movement_history"] = history
    return data


class Player(BaseModel):
    """Represent a player within a career save.

    Stores core biographical data, position information, and time-ordered
    histories of attributes, finances, and injuries.

    `movement_history` is the only stored record of the player's club status
    (signed, sold, loaned out and in). `sold`, `date_sold` and `loaned` are
    derived from it. Career files written before the history existed carry
    `sold` / `date_sold` / `loaned` keys instead: those are read once when the
    player loads, turned into a history (a signing at the first attribute
    snapshot, a sale at `date_sold`, an undated loan-out when `loaned`), and are
    never written back.
    """

    id: int
    name: str
    nationality: str
    age: int = Field(ge=PLAYER_AGE_MIN, le=PLAYER_AGE_MAX)
    height: str = Field(
        pattern=r'^\d{1,2}\'\d{1,2}"$',
        description="Height in format X'Y\" (e.g., 6'2\")",
    )
    weight: int = Field(
        description="Weight in pounds",
        ge=PLAYER_WEIGHT_MIN,
        le=PLAYER_WEIGHT_MAX,
    )
    positions: list[PositionType]

    # Polymorphic List: Can store either GK or Outfield snapshots
    attribute_history: list[
        Annotated[
            GKAttributeSnapshot | OutfieldAttributeSnapshot,
            Field(discriminator="position_type"),
        ]
    ] = Field(default_factory=list)

    financial_history: list[FinancialSnapshot] = Field(default_factory=list)
    injury_history: list[InjuryRecord] = Field(default_factory=list)
    suspension_history: list[SuspensionRecord] = Field(default_factory=list)

    movement_history: list[PlayerMovement] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def upgrade_legacy_status(cls, data: object) -> object:
        """Fold the pre-history `sold` / `date_sold` / `loaned` keys into a history.

        When no `movement_history` is given, one is built from what the old
        record knew: a signing at the earliest attribute snapshot, a sale at
        `date_sold` for a sold player, otherwise an undated loan-out when
        `loaned` is set. When a history is given it wins and the legacy keys are
        ignored. The legacy keys never reach the model, so they are never saved.

        Raises:
            ValueError: If `sold` is set without a usable `date_sold`.
        """
        if not isinstance(data, dict):
            return data
        return _fold_legacy_status(cast("dict[str, Any]", data))

    @property
    def sold(self) -> bool:
        """Whether the player has been sold."""
        return replay_movements(self.movement_history).sold

    @property
    def date_sold(self) -> dt.datetime | None:
        """In-game date the player was sold, or None."""
        return replay_movements(self.movement_history).date_sold

    @property
    def loaned(self) -> bool:
        """Whether the player is currently on loan at another club."""
        return replay_movements(self.movement_history).loaned_out

    @property
    def is_active_at_club(self) -> bool:
        """Whether the player is currently part of the club (sold or loan ended: no)."""
        return not replay_movements(self.movement_history).departed

    def was_at_club_on(self, on_date: dt.datetime) -> bool | None:
        """Whether the player was available to the club's squad on a given date.

        Replays the movement history up to the date. A signing, loan-in, loan
        return or loan purchase counts from its own day (a player can play the day
        they arrive); a sale, retirement, ended loan-in or loan-out only counts
        from the following day (a player can play the day they are sold, which is
        usually recorded after the match).

        Args:
            on_date (dt.datetime): The in-game date to check, e.g. a match date.

        Returns:
            bool | None: True when at the club and not out on loan, False when not
            (before arriving, after leaving, or on loan elsewhere), and None when
            it cannot be told because there is no history or a movement is undated
            (loan-outs recorded before dates existed).
        """
        if not self.movement_history or any(
            movement.in_game_date is None for movement in self.movement_history
        ):
            return None
        applied = self._movements_applied_on(on_date)
        if not applied:
            return False
        status = replay_movements(applied)
        return not status.departed and not status.loaned_out

    def _movements_applied_on(self, on_date: dt.datetime) -> list[PlayerMovement]:
        """Return the movements that had taken effect on a date, in order.

        See `was_at_club_on` for the rule about movements on the day itself.
        """
        return [
            movement
            for movement in self.movement_history
            if movement.in_game_date is not None
            and (
                movement.in_game_date < on_date
                or (
                    movement.in_game_date.date() == on_date.date()
                    and movement.kind in _ARRIVAL_KINDS
                )
            )
        ]

    def club_status_note_on(self, on_date: dt.datetime) -> str:
        """Describe, in a few words, why the player was or was not at the club.

        Used to explain an availability problem, e.g. `joined on 31/08/26` or
        `sold on 05/01/27`. Returns an empty string when it cannot be told.

        Args:
            on_date (dt.datetime): The in-game date being explained.
        """
        applied = self._movements_applied_on(on_date)
        if not applied:
            dated = [m.in_game_date for m in self.movement_history if m.in_game_date]
            return f"first at the club on {min(dated):%d/%m/%y}" if dated else ""
        last = applied[-1]
        if last.in_game_date is None:
            return ""
        words = {
            "sold": "sold",
            "retired": "retired",
            "loan_in_ended": "loan ended",
            "loaned_out": "out on loan since",
        }.get(last.kind)
        if words is None:
            return ""
        joiner = " " if words.endswith("since") else " on "
        return f"{words}{joiner}{last.in_game_date:%d/%m/%y}"

    @property
    def is_loaned_in(self) -> bool:
        """Whether the player is currently at the club on a loan from another club."""
        return replay_movements(self.movement_history).loan_in_terms is not None

    @property
    def current_loan_terms(self) -> LoanTerms | None:
        """Terms of the current loan-in, or None when not loaned in."""
        return replay_movements(self.movement_history).loan_in_terms

    @property
    def scheduled_loan_end(self) -> dt.datetime | None:
        """When the current loan (in or out) is due to end, if that is known.

        None when there is no open loan, or when it has no recorded length or
        start date (a loan-out recorded before durations existed), in which case
        it can only be ended manually.
        """
        loan = replay_movements(self.movement_history).open_loan
        if loan is None or loan.loan_terms is None or loan.in_game_date is None:
            return None
        return loan_end_date(
            loan.in_game_date,
            loan.loan_terms.length_seasons,
            loan_in=loan.kind == "loaned_in",
        )

    @property
    def loan_in_contract_expiry(self) -> dt.datetime | None:
        """Contract expiry of the current loan-in, or None when not loaned in.

        The loan is the player's contract, so it ends the day before they leave
        the squad (30 June, or 31 December for a six-month loan).
        """
        return _loan_in_expiry(replay_movements(self.movement_history).open_loan)

    @property
    def club_status(
        self,
    ) -> Literal[
        "owned", "loaned_out", "loaned_in", "sold", "retired", "loan_in_ended"
    ]:
        """Where the player currently stands with the club."""
        departure = self.departure_kind
        if departure is not None:
            return departure
        status = replay_movements(self.movement_history)
        if status.loan_in_terms is not None:
            return "loaned_in"
        return "loaned_out" if status.loaned_out else "owned"

    @property
    def date_left(self) -> dt.datetime | None:
        """In-game date a loan-in ended or the player retired, or None."""
        return replay_movements(self.movement_history).date_left

    @property
    def departure_kind(self) -> Literal["sold", "retired", "loan_in_ended"] | None:
        """How the player left the club, or None while still at the club."""
        status = replay_movements(self.movement_history)
        if not status.departed:
            return None
        if status.sold:
            return "sold"
        return "retired" if status.retired else "loan_in_ended"

    @property
    def is_goalkeeper(self) -> bool:
        """Determines if the player is a goalkeeper based on their positions list."""
        return "GK" in self.positions

    @property
    def current_attributes(
        self,
    ) -> GKAttributeSnapshot | OutfieldAttributeSnapshot | None:
        """Returns the most recent attribute snapshot for the player."""
        if not self.attribute_history:
            return None
        return sorted(self.attribute_history, key=lambda x: x.datetime)[-1]

    @property
    def first_attribute_snapshot(
        self,
    ) -> GKAttributeSnapshot | OutfieldAttributeSnapshot | None:
        """Returns the earliest attribute snapshot for the player."""
        if not self.attribute_history:
            return None
        return sorted(self.attribute_history, key=lambda x: x.datetime)[0]

    @property
    def current_financials(self) -> FinancialSnapshot | None:
        """Returns the most recent financial snapshot for the player."""
        if not self.financial_history:
            return None
        return sorted(self.financial_history, key=lambda x: x.in_game_date)[-1]

    @property
    def most_recent_injury(self) -> InjuryRecord | None:
        """Returns the most recent injury record for the player."""
        if not self.injury_history:
            return None
        return sorted(self.injury_history, key=lambda x: x.in_game_date)[-1]

    @property
    def most_recent_suspension(self) -> SuspensionRecord | None:
        """Returns the most recent suspension record for the player."""
        if not self.suspension_history:
            return None
        return sorted(self.suspension_history, key=lambda x: x.in_game_date)[-1]


# --- Match Models ---


class MatchStats(BaseModel):
    """Represent key team statistics recorded for a match.

    Captures possession, attacking, defensive, and disciplinary metrics used to
    summarise a team's performance.
    """

    model_config = ConfigDict(extra="forbid")

    possession: int = Field(ge=0, le=100)
    ball_recovery: int = Field(ge=0)
    shots: int = Field(ge=0)
    xg: float = Field(ge=0)
    passes: int = Field(ge=0)
    tackles: int = Field(ge=0)
    tackles_won: int = Field(ge=0)
    interceptions: int = Field(ge=0)
    saves: int = Field(ge=0)
    fouls_committed: int = Field(ge=0)
    offsides: int = Field(ge=0)
    corners: int = Field(ge=0)
    free_kicks: int = Field(ge=0)
    penalty_kicks: int = Field(ge=0)
    yellow_cards: int = Field(
        ge=MATCH_YELLOW_CARDS_MIN,
        le=MATCH_YELLOW_CARDS_MAX,
    )

    @model_validator(mode="after")
    def validate_tackles(self) -> "MatchStats":
        """Validate the relationship between total tackles and tackles won.

        Ensures that the number of tackles won cannot exceed the total number
        of tackles attempted.
        """
        if self.tackles_won > self.tackles:
            raise ValueError(
                f"tackles_won ({self.tackles_won}) cannot exceed "
                f"tackles ({self.tackles})"
            )
        return self


class MatchData(BaseModel):
    """Represent the core data and statistics for a single match.

    Stores match context, scoreline, and team statistics needed to analyse or
    display a fixture.
    """

    in_game_date: dt.datetime
    half_length: int = Field(
        ge=CAREER_HALF_LENGTH_MIN,
        le=CAREER_HALF_LENGTH_MAX,
        description="IRL length of each half in minutes for this specific match",
    )
    competition: str
    home_team_name: str
    away_team_name: str
    home_score: int
    away_score: int
    home_stats: MatchStats
    away_stats: MatchStats

    @field_validator("in_game_date", mode="before")
    @classmethod
    def parse_in_game_date(cls, value: str | dt.datetime) -> dt.datetime:
        """Convert string in dd/mm/yy, dd/mm/yyyy or ISO format to datetime object."""
        if isinstance(value, dt.datetime):
            return value
        if isinstance(value, str):
            return parse_in_game_date_string(value)
        raise ValueError(
            f"in_game_date must be a string or datetime, got {type(value)}"
        )


class OutfieldPlayerPerformance(BaseModel):
    """Represent the performance of an outfield player in a match.

    Captures positional, attacking, defensive, and physical metrics used to
    evaluate an individual outfield display.
    """

    performance_type: Literal["Outfield"] = Field(
        default="Outfield", description="Discriminator for Outfield performance"
    )
    positions_played: list[PositionType] = Field(min_length=1)
    goals: int = Field(ge=0)
    assists: int = Field(ge=0)
    shots: int = Field(ge=0)
    shot_accuracy: int = Field(ge=0, le=100)
    passes: int = Field(ge=0)
    pass_accuracy: int = Field(ge=0, le=100)
    dribbles: int = Field(ge=0)
    dribble_success_rate: int = Field(ge=0, le=100)
    tackles: int = Field(ge=0)
    tackle_success_rate: int = Field(ge=0, le=100)
    offsides: int = Field(ge=0)
    fouls_committed: int = Field(ge=0)
    possession_won: int = Field(ge=0)
    possession_lost: int = Field(ge=0)
    minutes_played: int = Field(ge=0)
    distance_covered: float = Field(ge=0)
    distance_sprinted: float = Field(ge=0)
    match_rating: float | None = Field(
        default=None,
        ge=0,
        le=10,
        description="The custom analytics rating calculated post-match.",
    )
    player_id: int

    @model_validator(mode="after")
    def validate_distances(self) -> "OutfieldPlayerPerformance":
        """Validate total distance covered versus sprinted distance.

        Ensures that the recorded sprinting distance does not exceed the
        overall distance covered by the player.
        """
        if self.distance_sprinted > self.distance_covered:
            raise ValueError(
                f"distance_sprinted ({self.distance_sprinted}) cannot exceed "
                f"distance_covered ({self.distance_covered})"
            )
        return self

    @model_validator(mode="after")
    def validate_goals_and_rates(self) -> "OutfieldPlayerPerformance":
        """Validate goals against shots, and each rate against its count.

        A player cannot score more goals than they had shots, and with no tackles,
        shots, passes or dribbles the success rate or accuracy is 0. These are the
        same rules (`src.utils`) the entry forms and the match save apply, so no
        code path can store a row that breaks them.
        """
        problems = outfield_pair_violations(
            {"goals": self.goals, "shots": self.shots}
        ) + rate_count_violations(
            {
                "tackles": self.tackles,
                "tackle_success_rate": self.tackle_success_rate,
                "shots": self.shots,
                "shot_accuracy": self.shot_accuracy,
                "passes": self.passes,
                "pass_accuracy": self.pass_accuracy,
                "dribbles": self.dribbles,
                "dribble_success_rate": self.dribble_success_rate,
            }
        )
        if problems:
            raise ValueError("; ".join(problems))
        return self


class GoalkeeperPerformance(BaseModel):
    """Represent the performance of a goalkeeper in a match.

    Captures shot, save, and penalty statistics used to evaluate an individual
    goalkeeping display.
    """

    performance_type: Literal["GK"] = Field(
        default="GK", description="Discriminator for GK performance"
    )
    shots_against: int = Field(ge=0)
    shots_on_target: int = Field(ge=0)
    saves: int = Field(ge=0)
    goals_conceded: int = Field(ge=0)
    save_success_rate: int = Field(ge=0, le=100)
    punch_saves: int = Field(ge=0)
    rush_saves: int = Field(ge=0)
    penalty_saves: int = Field(ge=0)
    penalty_goals_conceded: int = Field(ge=0)
    shoot_out_saves: int = Field(ge=0)
    shoot_out_goals_conceded: int = Field(ge=0)
    match_rating: float | None = Field(
        default=None,
        ge=0,
        le=10,
        description="The custom analytics rating calculated post-match.",
    )
    player_id: int

    @model_validator(mode="after")
    def validate_goalkeeper_performance(self) -> "GoalkeeperPerformance":
        """Validate the internal consistency of goalkeeper shot and save statistics.

        Ensures that shots on target do not exceed total shots against and that
        saves do not exceed shots on target.
        """
        if self.shots_on_target > self.shots_against:
            raise ValueError(
                f"shots_on_target ({self.shots_on_target}) "
                f"cannot exceed shots_against ({self.shots_against})"
            )
        if self.saves > self.shots_on_target:
            raise ValueError(
                f"saves ({self.saves}) cannot exceed shots_on_target "
                f"({self.shots_on_target})"
            )
        return self


class Match(BaseModel):
    """Represent a recorded match and its associated player performances.

    Links core match data with the individual outfield and goalkeeper
    performances for analysis and tracking.
    """

    id: int
    datetime: dt.datetime
    data: MatchData
    player_performances: list[
        Annotated[
            OutfieldPlayerPerformance | GoalkeeperPerformance,
            Field(discriminator="performance_type"),
        ]
    ] = Field(default_factory=list)


# --- Metadata Models ---


class CareerMetadata(BaseModel):
    """Represent core metadata for a single career save.

    Stores club, manager, configuration, and competition details used to
    identify and describe the career.
    """

    career_id: int
    club_name: str
    folder_name: str
    manager_name: str
    created_at: dt.datetime
    starting_season: str = Field(
        pattern=r"^\d{2}/\d{2}$", description="Season in format yy/yy (e.g., 23/24)"
    )
    half_length: int = Field(
        ge=CAREER_HALF_LENGTH_MIN,
        le=CAREER_HALF_LENGTH_MAX,
        description="IRL length of each half in minutes",
    )
    difficulty: DifficultyLevel
    # League name chosen at career creation. Required for new careers.
    # Existing on-disk metadata without this field will need migration.
    league: str
    # The active competition list for this career. Seeded from config defaults
    # for preset
    # leagues at career creation time; can be modified by the user per-career.
    competitions: list[str] = Field(
        default_factory=list, description="Career-specific active competitions"
    )

    @field_validator("league", mode="before")
    @classmethod
    def ensure_league_title_case(cls, value: str) -> str:
        """Ensure the league value is a title-cased string before validation."""
        if not isinstance(value, str):
            raise ValueError("league must be a string")
        if v := value.strip():
            return capitalize_competition_name(v)
        else:
            raise ValueError("league must not be empty")

    @field_validator("competitions", mode="before")
    @classmethod
    def ensure_competitions_title_case(cls, value: list[str]) -> list[str]:
        """Ensure all competitions are title-cased strings before validation."""
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("competitions must be a list of strings")
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("each competition must be a string")
            if s := item.strip():
                cleaned.append(capitalize_competition_name(s))
        return cleaned


class CareerDetail(BaseModel):
    """Represent a lightweight view of a career save for listing and selection.

    Provides just enough information to identify and locate a specific career on disk.
    """

    id: int
    club_name: str
    folder_name: str
