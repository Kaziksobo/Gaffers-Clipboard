"""Shared typed contracts used across services and UI buffering flows."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, NotRequired, Protocol, TypedDict

from src.schemas import (
    CareerDetail,
    CareerMetadata,
    DifficultyLevel,
    GKAttributeSnapshot,
    OutfieldAttributeSnapshot,
    PositionType,
)

# Generic aliases reused by service-layer contracts.
type JsonPrimitive = str | int | float | bool | None
type JsonValue = JsonPrimitive | list["JsonValue"] | dict[str, "JsonValue"]
type ReadRawJsonResult = tuple[Literal[False], None] | tuple[Literal[True], JsonValue]
type AttributeSnapshot = GKAttributeSnapshot | OutfieldAttributeSnapshot
type RawValue = JsonValue
type RawPayload = dict[str, RawValue]
type PlayerAttributePayload = RawPayload
type FinancialNumericInput = int | str
type DisplayRow = dict[str, str]
type DisplayRows = list[DisplayRow]
type OverlayCallback = Callable[[int, str], None]
type UIFlushCallback = Callable[[], None]
type OCRScalar = int | float | None
type OCRFlatStats = dict[str, OCRScalar]
type OCRTeamStats = dict[str, OCRFlatStats]
type OCRStatsResult = OCRFlatStats | OCRTeamStats
type ROIMap = dict[str, ROIBounds]


class SupportsId(Protocol):
    """Protocol for model instances carrying an integer id field."""

    id: int


@dataclass(frozen=True, slots=True)
class CareerCreationArtifacts:
    """Planned artifacts required for creating a new career.

    DataManager should persist these artifacts and only then mutate its own
    in-memory state.
    """

    career_folder_name: str
    career_path: Path
    players_path: Path
    matches_path: Path
    metadata: CareerMetadata
    new_detail: CareerDetail


@dataclass(frozen=True, slots=True)
class PlayerCoreFields:
    """Normalized core player identity and bio fields from UI payloads."""

    name: str
    country: str | None
    age: int | None
    height: str | None
    weight: int | None


class PlayerBioDict(TypedDict):
    """Bio snapshot of a player for UI display."""

    id: int
    name: str
    age: int
    height: str
    weight: int
    country: str
    positions: list[PositionType]


class PlayerSigningPayload(TypedDict):
    """How a player (re)joins the club, staged alongside their attributes.

    `kind` is "signed" for a permanent signing or re-signing, and "loaned_in"
    for a loan from another club, which also needs the loan terms.
    """

    kind: Literal["signed", "loaned_in"]
    loan_length_seasons: NotRequired[float]
    loan_wage_percentage: NotRequired[int]


class PlayerChoice(TypedDict):
    """A player offered in a dropdown: the identity (`id`) and its display label.

    The label is the player's name, with position (or age) added only when several
    listed players share that name.
    """

    id: int
    label: str


class PlayerClubStatus(TypedDict):
    """Where a player stands with the club, for the transfer and re-sign screens.

    `status` is "owned" (a permanent player at the club), "loaned_out" (on loan
    at another club), "loaned_in" (at the club on loan), or, for players who
    have left, "sold", "retired" or "loan_in_ended". `loan_end_date` is when the current
    loan is due to end, when known. `left_on` is when a departed player left.
    """

    status: Literal[
        "owned", "loaned_out", "loaned_in", "sold", "retired", "loan_in_ended"
    ]
    loan_end_date: datetime | None
    left_on: datetime | None


class PlayerNameMatch(TypedDict):
    """An existing player whose name matches a typed one, for the add-player prompt.

    `status` and `left_on` follow `PlayerClubStatus`; `label` is a display label
    that distinguishes the player from other matches.
    """

    id: int
    label: str
    status: Literal[
        "owned", "loaned_out", "loaned_in", "sold", "retired", "loan_in_ended"
    ]
    left_on: datetime | None


class PlayerAttributesBuffer(TypedDict, total=False):
    """Internal buffer shape for staged player attributes."""

    gk_attr: PlayerAttributePayload
    outfield_attr_1: PlayerAttributePayload
    outfield_attr_2: PlayerAttributePayload


class FinancialDataPayload(TypedDict):
    """Expected financial payload shape used by player finance mutations.

    `contract_expiry` is the resolved contract end date (30 June or 31 December),
    or None when no contract is recorded.
    """

    wage: FinancialNumericInput
    market_value: FinancialNumericInput
    contract_expiry: NotRequired[datetime | None]
    release_clause: NotRequired[FinancialNumericInput | None]
    sell_on_clause: NotRequired[FinancialNumericInput | None]


class FinancialEntryPayload(TypedDict):
    """Financial values as entered on the Add Financials form.

    Same as `FinancialDataPayload`, except the contract is the text the user typed
    (e.g. `2y 9m`; the app resolves it to an expiry date against the in-game date)
    and every field may be left blank (None or missing). For a player with an
    earlier financial entry a blank field takes that entry's value; see
    `FinancialCarryForward`. `contract_left` is ignored for a player on loan into
    the club, whose contract comes from the loan.
    """

    wage: NotRequired[FinancialNumericInput | None]
    market_value: NotRequired[FinancialNumericInput | None]
    contract_left: NotRequired[str | None]
    release_clause: NotRequired[FinancialNumericInput | None]
    sell_on_clause: NotRequired[FinancialNumericInput | None]


class CarriedFinancialField(TypedDict):
    """One blank field that will take its value from the player's last entry.

    `label` is the form's name for the field and `value` the value to be used,
    already formatted for display (e.g. `50,000` or `Expires 30 Jun 2029 (1y 8m
    left)`).
    """

    key: str
    label: str
    value: str


class FinancialCarryForward(TypedDict):
    """What a financial entry's blank fields resolve to, for the form's warning.

    `carried` lists the blank fields that will use the player's last entry, which
    was dated `from_date`. `missing` names the required fields that are blank and
    cannot be carried because the player has no earlier entry on or before the
    in-game date.
    """

    carried: list[CarriedFinancialField]
    missing: list[str]
    from_date: datetime | None


class ContractEntryState(TypedDict):
    """What the Add Financials form should show for a player's contract entry.

    `loan_locked` is True for a player on loan into the club: the contract is the
    loan, so there is nothing to type and `message` describes it. Otherwise
    `message` previews the expiry the typed text gives, or says why it was
    rejected (`valid` False). `expiry` is set whenever one could be worked out.
    `carried` is True when the entry was left blank and the player's previous
    contract is used.
    """

    loan_locked: bool
    valid: bool
    expiry: datetime | None
    message: str
    carried: bool


class InjuryDataPayload(TypedDict):
    """Expected injury payload shape used by player injury mutations."""

    in_game_date: str
    injury_detail: str
    time_out: int
    time_out_unit: Literal["Days", "Weeks", "Months"]


class SuspensionDataPayload(TypedDict):
    """Expected suspension payload shape used by player suspension mutations."""

    in_game_date: str
    reason: Literal["Red Card", "Accumulated Yellow Cards", "Other"]
    suspension_detail: NotRequired[str]
    matches_out: int


class CareerMetadataUpdate(TypedDict, total=False):
    """Partial metadata patch payload accepted by career metadata updates."""

    club_name: str
    manager_name: str
    starting_season: str
    half_length: int
    difficulty: DifficultyLevel
    league: str
    competitions: list[str]


class ROIBounds(TypedDict):
    """Single OCR region bounds in pixel coordinates."""

    x1: int
    y1: int
    x2: int
    y2: int


class MatchStatsPayload(TypedDict, total=False):
    """Match stats payload shape used before schema validation."""

    possession: int
    ball_recovery: int
    shots: int
    xg: float
    passes: int
    tackles: int
    tackles_won: int
    interceptions: int
    saves: int
    fouls_committed: int
    offsides: int
    corners: int
    free_kicks: int
    penalty_kicks: int
    yellow_cards: int


type MatchOverviewValue = str | int | float | None | MatchStatsPayload
type MatchOverviewPayload = dict[str, MatchOverviewValue]


class OutfieldPerformancePayload(TypedDict):
    """Raw outfield performance payload captured from UI/buffer flows."""

    player_id: int
    player_name: str
    performance_type: Literal["Outfield"]
    positions_played: list[PositionType]
    goals: int
    assists: int
    shots: int
    shot_accuracy: int
    passes: int
    pass_accuracy: int
    dribbles: int
    dribble_success_rate: int
    tackles: int
    tackle_success_rate: int
    offsides: int
    fouls_committed: int
    possession_won: int
    possession_lost: int
    minutes_played: int
    distance_covered: float
    distance_sprinted: float
    match_rating: NotRequired[float | None]


class GoalkeeperPerformancePayload(TypedDict):
    """Raw goalkeeper performance payload captured from UI/buffer flows."""

    player_id: int
    player_name: str
    performance_type: Literal["GK"]
    shots_against: int
    shots_on_target: int
    saves: int
    goals_conceded: int
    save_success_rate: int
    punch_saves: int
    rush_saves: int
    penalty_saves: int
    penalty_goals_conceded: int
    shoot_out_saves: int
    shoot_out_goals_conceded: int
    match_rating: NotRequired[float | None]


type PlayerPerformancePayload = (
    OutfieldPerformancePayload | GoalkeeperPerformancePayload
)
type PlayerPerformanceBuffer = list[PlayerPerformancePayload]


class PartialPlayerPerformancePayload(TypedDict, total=False):
    """Partial/patch payload for updating player performances.

    All fields are optional so callers can provide a subset of keys to update.
    This TypedDict covers both outfield and goalkeeper fields used in
    `PlayerPerformancePayload`.
    """

    player_id: int
    player_name: str
    performance_type: Literal["Outfield", "GK"]
    positions_played: list[PositionType]
    goals: int
    assists: int
    shots: int
    shot_accuracy: int
    passes: int
    pass_accuracy: int
    dribbles: int
    dribble_success_rate: int
    tackles: int
    tackle_success_rate: int
    offsides: int
    fouls_committed: int
    possession_won: int
    possession_lost: int
    minutes_played: int
    distance_covered: float
    distance_sprinted: float
    shots_against: int
    shots_on_target: int
    saves: int
    goals_conceded: int
    save_success_rate: int
    punch_saves: int
    rush_saves: int
    penalty_saves: int
    penalty_goals_conceded: int
    shoot_out_saves: int
    shoot_out_goals_conceded: int
    match_rating: float | None


@dataclass(frozen=True, slots=True)
class BufferedPlayer:
    """Normalized staged player payload ready for persistence.

    `player_id` is the existing player being updated or re-signed, or None when
    the staged player is new.
    """

    player_id: int | None
    player_name: str
    attributes: PlayerAttributePayload
    position: str
    in_game_date: str
    is_goalkeeper: bool
    signing: PlayerSigningPayload | None = None


@dataclass(frozen=True, slots=True)
class BufferedMatch:
    """Staged match payload ready for persistence."""

    match_overview: MatchOverviewPayload
    player_performances: PlayerPerformanceBuffer
