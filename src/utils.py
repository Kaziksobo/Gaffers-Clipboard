"""Shared utility helpers for screen coordinates and value normalization."""

import calendar
import contextlib
import difflib
import logging
import re
import string
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import TypeGuard

import pyautogui

from src.contracts.coordinates import (
    NormalizedCoordinateNode,
    NormalizedCoordinates,
    NormalizedROIBounds,
    PixelCoordinateNode,
    PixelCoordinates,
)

logger = logging.getLogger(__name__)

COMPETITION_ACRONYMS = frozenset(["UEFA", "FIFA", "MLS", "EFL", "FA", "DFB", "DFL"])


# --------------- Screen-resolution helpers ---------------


def get_screen_resolution() -> tuple[int, int]:
    """Return the primary monitor's resolution in pixels as ``(width, height)``.

    Uses *pyautogui* which respects DPI scaling on Windows, so the value
    returned matches what ``pyautogui.screenshot()`` actually captures.

    Returns:
        Tuple[int, int]: ``(width, height)`` of the primary display.
    """
    size = pyautogui.size()
    logger.debug(f"Detected screen resolution: {size.width}x{size.height}")
    return (size.width, size.height)


def scale_coordinates(
    coordinates: NormalizedCoordinates,
    screen_width: int,
    screen_height: int,
) -> PixelCoordinates:
    """Scale normalised ROI coordinates to absolute pixel coordinates.

    The function walks the dictionary tree recursively. Any ``dict`` that
    contains all four keys ``x1``, ``y1``, ``x2``, ``y2`` (with float values
    between 0 and 1) is treated as an ROI and its values are multiplied by
    the screen dimensions. All other nodes are passed through unchanged.

    Args:
        coordinates: The full dictionary loaded from ``coordinates.json``
                     (values are 0-1 scale factors).
        screen_width:  Target screen width in pixels.
        screen_height: Target screen height in pixels.

    Returns:
        A **new** dictionary with all ROI values converted to absolute pixel
        coordinates.
    """
    logger.debug(f"Scaling normalised coordinates to {screen_width}x{screen_height}")

    roi_keys = ("x1", "y1", "x2", "y2")

    def _is_normalized_roi(
        node: NormalizedCoordinateNode,
    ) -> TypeGuard[NormalizedROIBounds]:
        """Return True when *node* is a leaf ROI with numeric coordinates."""
        if all(key in node for key in roi_keys):
            return all(isinstance(node[key], (float, int)) for key in roi_keys)
        return False

    def _is_coordinate_branch(
        node: NormalizedCoordinateNode,
    ) -> TypeGuard[dict[str, NormalizedCoordinateNode]]:
        """Return True when *node* is an intermediate tree branch."""
        return not _is_normalized_roi(node)

    def _scale_node(node: NormalizedCoordinateNode) -> PixelCoordinateNode:
        """Recursively scale a single coordinate node."""
        if _is_normalized_roi(node):
            return {
                "x1": round(node["x1"] * screen_width),
                "y1": round(node["y1"] * screen_height),
                "x2": round(node["x2"] * screen_width),
                "y2": round(node["y2"] * screen_height),
            }

        if _is_coordinate_branch(node):
            return {key: _scale_node(value) for key, value in node.items()}

        msg = "Unsupported coordinates node encountered while scaling."
        raise TypeError(msg)

    return {k: _scale_node(v) for k, v in coordinates.items()}


# --------------- Safe type-conversion helpers ---------------


def safe_int_conversion(value: str | int | float | None) -> int | None:
    """Safely converts a value to an integer, returning None if conversion fails.

    Args:
        value (Optional[Union[str, int, float]]): The value to convert.

    Returns:
        Optional[int]: The converted integer, or None if the input is
                       empty, invalid, or None.
    """
    if value is None:
        return None

    if isinstance(value, int):
        return value

    if isinstance(value, float):
        return int(value)

    if isinstance(value, str):
        stripped_value = value.strip()
        if not stripped_value:
            return None
        try:
            return int(stripped_value)
        except ValueError:
            return None

    return None


_MONEY_PATTERN = re.compile(r"^(\d+(?:\.\d+)?)([km]?)$", re.IGNORECASE)
_MONEY_MULTIPLIERS = {"": Decimal(1), "k": Decimal(1_000), "m": Decimal(1_000_000)}
_MONEY_NOISE = str.maketrans("", "", "£$€,% " + chr(0xA0))


def parse_money(text: str | None) -> int | None:
    """Parse typed money such as `45,000`, `£45k`, `1.5m` or `2.5K` into an integer.

    Currency symbols, thousands separators, a percent sign and spaces are ignored.
    A trailing `k` or `m` (any case) multiplies by a thousand or a million, using
    exact decimal arithmetic so `1.1m` is exactly 1,100,000. Blank text, negative
    numbers, text with other characters and amounts that are not a whole number
    (e.g. `1.2345k`) are unreadable.

    Args:
        text (str | None): The text as typed.

    Returns:
        int | None: The amount, or None when the text is blank or unreadable.
    """
    if text is None:
        return None
    match = _MONEY_PATTERN.match(text.translate(_MONEY_NOISE))
    if match is None:
        return None
    number, suffix = match.groups()
    try:
        amount = Decimal(number) * _MONEY_MULTIPLIERS[suffix.lower()]
    except InvalidOperation:
        return None
    return int(amount) if amount == amount.to_integral_value() else None


def is_before_reference(candidate: datetime, reference: datetime | None) -> bool:
    """Return whether `candidate` falls strictly before `reference` (None never does).

    Used to spot a snapshot dated earlier than the player's previous one.
    """
    return reference is not None and candidate < reference


HEIGHT_FEET_MIN = 1
HEIGHT_FEET_MAX = 8
HEIGHT_INCHES_MAX = 11

# Feet then inches, e.g. 5'2  5'2"  5' 2"  5'2''  5ft 2in  5ft2in. The inches
# marker (closing quote, two single quotes or "in") is optional.
_HEIGHT_PATTERN = re.compile(
    r"""^(\d{1,2})\s*(?:'|ft)\s*(\d{1,2})\s*(?:"|''|in)?$""", re.IGNORECASE
)


def normalize_height(text: str) -> str | None:
    """Normalize a typed height to the stored feet-and-inches form `X'Y"`.

    Accepts feet and inches written as `5'2`, `5'2"`, `5' 2"`, `5'2''`,
    `5ft 2in` or `5ft2in` (spaces are optional and case is ignored). Feet must be
    1-8 and inches 0-11.

    Args:
        text (str): The height as typed.

    Returns:
        str | None: The height as `X'Y"` (for example `5'2"`), or None when the
        text is not a recognised height or is out of range.
    """
    match = _HEIGHT_PATTERN.match(text.strip())
    if match is None:
        return None
    feet, inches = int(match[1]), int(match[2])
    if not HEIGHT_FEET_MIN <= feet <= HEIGHT_FEET_MAX or inches > HEIGHT_INCHES_MAX:
        return None
    return f"{feet}'{inches}\""


def parse_in_game_date_string(value: str) -> datetime:
    """Parse an in-game date string into a datetime object.

    Accepts ISO format (for JSON round-tripping) or the UI-entered formats
    dd/mm/yy and dd/mm/yyyy.

    Args:
        value (str): The date string to parse.

    Raises:
        ValueError: If the string doesn't match any supported format.

    Returns:
        datetime: The parsed date.
    """
    value = value.strip()

    if "T" in value or "-" in value:
        with contextlib.suppress(ValueError):
            return datetime.fromisoformat(value)
    for date_format in ("%d/%m/%y", "%d/%m/%Y"):
        with contextlib.suppress(ValueError):
            return datetime.strptime(value, date_format)

    raise ValueError(
        f"Invalid date format. Expected dd/mm/yy, dd/mm/yyyy or ISO, got '{value}'"
    )


def derive_season(date_str: str) -> str:
    """Derive the football season string from a dd/mm/yy date.

    July (month 7) onward starts a new season.
    E.g. 01/07/29 -> '29/30', 15/01/30 -> '29/30'.
    """
    dt = datetime.strptime(date_str.strip(), "%d/%m/%y")
    year = dt.year % 100
    if dt.month >= 7:
        return f"{year:02d}/{(year + 1) % 100:02d}"
    return f"{(year - 1) % 100:02d}/{year:02d}"


def season_start_year(date: datetime) -> int:
    """Return the calendar year in which a date's football season started.

    July (month 7) onward starts a new season, matching ``derive_season``.
    E.g. 01/07/29 -> 2029, 15/01/30 -> 2029.
    """
    return date.year if date.month >= 7 else date.year - 1


MATCH_SAME_SEASON_MAX_DAYS_AFTER = 30
MATCH_CROSS_SEASON_MAX_DAYS_AFTER = 120


def max_days_after_latest_match(reference: datetime, new_date: datetime) -> int:
    """Return how many days after the latest match a new date may fall unwarned.

    Within one season matches are close together, so the allowance is tight.
    When the new date is in a later season the gap can include the off-season,
    so the allowance is wider.

    Args:
        reference (datetime): The latest recorded match date.
        new_date (datetime): The date being entered.

    Returns:
        int: The maximum plausible gap in days.
    """
    if season_start_year(new_date) == season_start_year(reference):
        return MATCH_SAME_SEASON_MAX_DAYS_AFTER
    return MATCH_CROSS_SEASON_MAX_DAYS_AFTER


def loan_end_date(
    start: datetime, length_seasons: float, *, loan_in: bool = False
) -> datetime:
    """Return the date a loan ends, from its start date and length in seasons.

    The loan is measured from the start of the transfer window it began in: the
    latest of 1 July / 1 January on or before the start date. A season is a
    year, so 0.5, 1 and 2 seasons add 6, 12 and 24 months to that anchor.
    E.g. a summer loan starting 15/08/24 for 1 season ends 01/07/25, and for 0.5
    seasons ends 01/01/25. A January loan for 0.5 seasons ends 01/07 that year.

    A loan *in* that ends in the summer ends on 02/07 rather than 01/07; every
    other end date is the 1st of the month.

    Args:
        start (datetime): In-game date the loan began.
        length_seasons (float): Agreed length: 0.5, 1 or 2 seasons.
        loan_in (bool): True for a loan into the club (see above).

    Returns:
        datetime: Midnight on the date the loan ends.
    """
    anchor_month = 1 if start.month < 7 else 7
    end_index = start.year * 12 + (anchor_month - 1) + round(length_seasons * 12)
    year, month_zero_based = divmod(end_index, 12)
    month = month_zero_based + 1
    return datetime(year, month, 2 if loan_in and month == 7 else 1)


# 30 June, then 31 December: the only dates a contract can end on.
_CONTRACT_END_DATES = ((6, 30), (12, 31))


def add_months(start: datetime, months: int) -> datetime:
    """Add whole calendar months, clamping the day to the target month's length."""
    index = start.year * 12 + (start.month - 1) + months
    year, month_zero_based = divmod(index, 12)
    month = month_zero_based + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return start.replace(year=year, month=month, day=day)


def is_contract_expiry_date(value: datetime) -> bool:
    """Whether `value` is a date a contract can end on (30 June or 31 December)."""
    return (value.month, value.day) in _CONTRACT_END_DATES


def contract_remaining_months(expiry: datetime, on_date: datetime) -> int:
    """Whole months left on a contract at `on_date`, as the game counts them.

    The largest `m` for which `on_date` plus `m` months is on or before the
    expiry; 0 once the contract has expired.
    """
    expiry = expiry.replace(hour=0, minute=0, second=0, microsecond=0)
    on_date = on_date.replace(hour=0, minute=0, second=0, microsecond=0)
    if expiry <= on_date:
        return 0
    months = (expiry.year - on_date.year) * 12 + expiry.month - on_date.month
    while months > 0 and add_months(on_date, months) > expiry:
        months -= 1
    while add_months(on_date, months + 1) <= expiry:
        months += 1
    return months


def format_contract_remaining(months: int) -> str:
    """Format a number of months the way the squad list does, e.g. `2y 9m`."""
    return f"{months // 12}y {months % 12}m"


def format_contract_expiry(expiry: datetime) -> str:
    """Format an expiry date for display, e.g. `30 Jun 2029`."""
    return f"{expiry.day} {expiry:%b %Y}"


def loan_in_contract_expiry(loan_start: datetime, length_seasons: float) -> datetime:
    """Return the contract expiry of a player on loan *into* the club.

    The loan contract ends the day before the player leaves the squad: 30 June
    (the player leaves on 02/07) or 31 December (a six-month loan, leaving 01/01).
    """
    end = loan_end_date(loan_start, length_seasons, loan_in=True)
    return datetime(end.year, end.month, 1) - timedelta(days=1)


def safe_float_conversion(value: str | int | float | None) -> float | None:
    """Safely converts a value to a float, returning None if conversion fails.

    Args:
        value (Optional[Union[str, int, float]]): The value to convert.

    Returns:
        Optional[float]: The converted float, or None if the input is
                         empty, invalid, or None.
    """
    if value is None:
        return None

    if isinstance(value, (float, int)):
        return float(value)

    if isinstance(value, str):
        stripped_value = value.strip()
        if not stripped_value:
            return None
        try:
            return float(stripped_value)
        except ValueError:
            return None

    return None


# --------------- Name normalization ---------------


def normalize_team_name(target_name: str, reference_names: list[str]) -> str:
    """Normalize a team name by comparing it to a list of reference names.

    The function attempts to find a close match for *target_name* in
    *reference_names* by normalizing both the target and reference names
    (case-insensitive, whitespace-trimmed) and also stripping common football club
    prefixes/suffixes like "FC" and "CF". If a match is found, the original reference
    name is returned; otherwise, the original target name is returned unchanged.

    Args:
        target_name (str): The team name to normalize.
        reference_names (list[str]): A list of reference team names to compare against.

    Raises:
        ValueError: If the target name is empty or invalid.

    Returns:
        str: The normalized team name from the reference list if a match is found,
             or the original target name if no match is found.
    """
    for name in reference_names:
        # Safe normalise both, then strip FC/CF prefixes/suffixes and compare again
        current_normalized = safe_normalize_name(name)
        if not current_normalized:
            continue
        target_normalized = safe_normalize_name(target_name)
        if not target_normalized:
            raise ValueError("Target name must be a non-empty string")
        current_normalized = (
            current_normalized.removeprefix("fc ")
            .removesuffix(" fc")
            .removeprefix("cf ")
            .removesuffix(" cf")
        )
        target_normalized = (
            target_normalized.removeprefix("fc ")
            .removesuffix(" fc")
            .removeprefix("cf ")
            .removesuffix(" cf")
        )
        if current_normalized == target_normalized:
            return name
    return target_name


SIMILAR_NAME_CUTOFF = 0.85
_CLUB_TOKENS = frozenset({"fc", "cf"})


def _fold_name(name: str) -> str:
    """Reduce a name to a comparison key that ignores case, accents and FC/CF.

    Args:
        name (str): The raw team or competition name.

    Returns:
        str: Lowercase, accent-free, punctuation-free key with FC/CF tokens and
        repeated whitespace removed.
    """
    decomposed = unicodedata.normalize("NFKD", name)
    unaccented = "".join(c for c in decomposed if not unicodedata.combining(c))
    cleaned = "".join(c if c.isalnum() else " " for c in unaccented.casefold())
    return " ".join(token for token in cleaned.split() if token not in _CLUB_TOKENS)


def same_team_name(first: str, second: str) -> bool:
    """Say whether two team names are the same once case, accents and FC/CF are ignored.

    Args:
        first (str): One team name.
        second (str): Another team name.

    Returns:
        bool: True when both fold to the same non-empty key, so `valencia cf` and
        `Valencia CF` (or `Atletico` and `Atlético`) are the same team.
    """
    key = _fold_name(first)
    return bool(key) and key == _fold_name(second)


_SEASON_SHORT = re.compile(r"^(\d{2})/(\d{2})$")
_SEASON_LONG = re.compile(r"^\d{2}(\d{2})/\d{2}(\d{2})$")


def normalize_season(text: str) -> str | None:
    """Normalize a typed season to `YY/YY`, or None when it is not in that shape.

    Accepts the short form (`24/25`) and the long form (`2024/2025`, shortened to
    its last two digits). It only checks the shape, not that the years follow each
    other: see `is_consecutive_season`.

    Args:
        text (str): The season as typed.

    Returns:
        str | None: `YY/YY`, or None for anything else.
    """
    cleaned = text.strip()
    found = _SEASON_SHORT.match(cleaned) or _SEASON_LONG.match(cleaned)
    return f"{found.group(1)}/{found.group(2)}" if found else None


def is_consecutive_season(season: str) -> bool:
    """Say whether a `YY/YY` season ends the year after it starts (`24/25`, `99/00`).

    Args:
        season (str): A season in `YY/YY` form, as returned by `normalize_season`.

    Returns:
        bool: True when the end year is the start year plus one (modulo 100).
    """
    return int(season[3:5]) == (int(season[0:2]) + 1) % 100


def find_similar_names(
    candidate: str, known: Iterable[str], cutoff: float = SIMILAR_NAME_CUTOFF
) -> list[str]:
    """Find known names that look like a typo or variant of a candidate name.

    Names are compared after folding case, accents, punctuation and FC/CF. A
    candidate that folds to the same key as any known name is treated as that
    name (it already resolves to it), so nothing is suggested. Otherwise known
    names whose similarity ratio meets the cutoff are returned, best first.

    Args:
        candidate (str): The name the user typed.
        known (Iterable[str]): Names already in use.
        cutoff (float): Minimum similarity ratio from 0 to 1. Defaults to 0.85.

    Returns:
        list[str]: Similar known names, most similar first; empty if the
        candidate matches a known name exactly (once folded) or nothing is close.
    """
    candidate_key = _fold_name(candidate)
    if not candidate_key:
        return []

    scored: list[tuple[float, str]] = []
    for name in dict.fromkeys(known):
        key = _fold_name(name)
        if not key:
            continue
        if key == candidate_key:
            return []
        ratio = difflib.SequenceMatcher(None, candidate_key, key).ratio()
        if ratio >= cutoff:
            scored.append((ratio, name))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [name for _, name in scored]


def find_near_names(
    candidate: str, known: Iterable[str], cutoff: float = SIMILAR_NAME_CUTOFF
) -> list[str]:
    """Find known names that are the same as a candidate apart from small typos.

    Unlike `find_similar_names` this also returns names that differ only by case,
    accents or punctuation ("Mbappe" for "Mbappé"), listed first, followed by the
    names whose similarity ratio meets the cutoff, best first. It is meant for
    people, where a spelling variant is as likely to be the same person as a typo.
    A name identical to the candidate apart from case and surrounding spaces is not
    returned: that is an exact match, handled elsewhere.

    Args:
        candidate (str): The name the user typed.
        known (Iterable[str]): Names already in use.
        cutoff (float): Minimum similarity ratio from 0 to 1. Defaults to 0.85.

    Returns:
        list[str]: Near names, folded-equal ones first and then the most similar.
    """
    candidate_key = _fold_name(candidate)
    if not candidate_key:
        return []
    exact = candidate.strip().casefold()

    same_when_folded: list[str] = []
    scored: list[tuple[float, str]] = []
    for name in dict.fromkeys(known):
        if name.strip().casefold() == exact:
            continue
        key = _fold_name(name)
        if not key:
            continue
        if key == candidate_key:
            same_when_folded.append(name)
            continue
        ratio = difflib.SequenceMatcher(None, candidate_key, key).ratio()
        if ratio >= cutoff:
            scored.append((ratio, name))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [*same_when_folded, *(name for _, name in scored)]


def has_unprintable_characters(text: str) -> bool:
    """Report whether text holds a replacement character or non-printable one.

    Args:
        text (str): The text to inspect.

    Returns:
        bool: True if any character is U+FFFD or not printable.
    """
    return any(ch == "�" or not ch.isprintable() for ch in text)


POSSESSION_SUM_TOLERANCE = 2

# The team's pass total includes passes by the goalkeeper, which are not recorded
# per player, so the players' sum is normally a little below the team total.
PASSES_MAX_UNRECORDED = 20


def stat_total_is_acceptable(
    stat: str, team_total: int | float, player_sum: int | float
) -> bool:
    """Say whether the players' sum of a stat agrees with the team total.

    Stats must match exactly, except passes: the goalkeeper's passes are in the
    team total but not recorded for any player, so the players' sum may fall short
    of the team total by up to `PASSES_MAX_UNRECORDED` (and never exceed it).

    Args:
        stat (str): The stat key, such as `shots` or `passes`.
        team_total (int | float): The team's total for the stat.
        player_sum (int | float): The sum of the outfield players' values.

    Returns:
        bool: True when the totals agree, or for passes are within the tolerance.
    """
    if stat == "passes":
        return 0 <= team_total - player_sum <= PASSES_MAX_UNRECORDED
    return team_total == player_sum


def is_possession_total_plausible(
    home: int | float,
    away: int | float,
    tolerance: int | float = POSSESSION_SUM_TOLERANCE,
) -> bool:
    """Check that two possession percentages add up to about 100.

    Args:
        home (int | float): Home possession percentage.
        away (int | float): Away possession percentage.
        tolerance (int | float): Allowed distance from 100, which covers each
            side being rounded. Defaults to 2.

    Returns:
        bool: True when the total is within the tolerance of 100.
    """
    return abs(home + away - 100) <= tolerance


def capitalize_competition_name(competition: str) -> str:
    """Normalize competition names with special handling for known acronyms.

    This helper capitalizes known competition acronyms fully while title-casing
    all other words to produce consistent display and storage formatting.

    Parentheses are treated as invalid formatting noise for competition labels
    and removed during normalization.

    Args:
        competition (str): The raw competition name to normalize.

    Returns:
        str: The normalized competition name with acronyms uppercased and
                remaining words title-cased.
    """
    sanitized = competition.replace("(", " ").replace(")", " ").strip()
    if not sanitized:
        return ""

    words = sanitized.split()
    capitalized_words = [
        word.upper() if word.upper() in COMPETITION_ACRONYMS else string.capwords(word)
        for word in words
    ]
    return " ".join(capitalized_words)


# --------------- Misc helpers ---------------


def safe_normalize_name(name: str) -> str | None:
    """Safely normalises a loosely-typed name value into a comparable string.

    Non-string or empty/whitespace-only input is treated as missing and returns None.

    Args:
        name: The value to normalise, typically a name-like string.

    Returns:
        A case-insensitive, whitespace-stripped representation of the name, or
        None if the input is not a string or is empty after stripping.
    """
    if not isinstance(name, str):
        return None
    stripped = name.strip()
    return stripped.casefold() if stripped else None


# --------------- Colour helpers ---------------


def _hex_to_rgb(colour: str) -> tuple[int, int, int]:
    """Parse a ``#rrggbb`` colour string into an (r, g, b) tuple.

    Args:
        colour: The colour to parse, e.g. ``"#ff4c4c"``.

    Returns:
        The red, green, and blue channel values, each from 0 to 255.

    Raises:
        ValueError: If the colour is not a valid ``#rrggbb`` string.
    """
    if len(colour) != 7 or colour[0] != "#":
        raise ValueError(f"Expected a '#rrggbb' colour, got {colour!r}.")
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)


def blend_hex_colours(start: str, end: str, t: float) -> str:
    """Linearly blends two ``#rrggbb`` colours.

    Args:
        start: The colour returned when ``t`` is 0.
        end: The colour returned when ``t`` is 1.
        t: The blend factor. Values outside 0 to 1 are clamped.

    Returns:
        The blended colour as a lowercase ``#rrggbb`` string.

    Raises:
        ValueError: If either colour is not a valid ``#rrggbb`` string.
    """
    t = max(0.0, min(1.0, t))
    red, green, blue = (
        round(a + (b - a) * t)
        for a, b in zip(_hex_to_rgb(start), _hex_to_rgb(end), strict=True)
    )
    return f"#{red:02x}{green:02x}{blue:02x}"


def form_score_to_colour(
    score: float, negative: str, neutral: str, positive: str
) -> str:
    """Map a -1 to 1 form score onto a negative-neutral-positive colour gradient.

    The neutral colour is a true midpoint stop: scores below 0 blend from neutral
    towards the negative colour, and scores above 0 blend towards the positive
    colour. Scores outside -1 to 1 saturate at the end colours.

    Args:
        score: The form score, where -1 is the worst, 0 is average, and 1 is the best.
        negative: The ``#rrggbb`` colour at a score of -1.
        neutral: The ``#rrggbb`` colour at a score of 0.
        positive: The ``#rrggbb`` colour at a score of 1.

    Returns:
        The interpolated colour as a lowercase ``#rrggbb`` string.
    """
    if score >= 0:
        return blend_hex_colours(neutral, positive, score)
    return blend_hex_colours(neutral, negative, -score)


# --------------- Stat consistency rules ---------------
#
# Pure rules about how a player's and a match's recorded stats can relate. The
# entry forms, the match review screen and the match save all call the same
# rules, so a value rejected on one screen cannot slip through on another.
#
# There are two strengths of rule:
# - Impossible: it cannot be true in the game (a player scored more goals than
#   the club, or more goals than shots). The save path refuses these even when
#   the user chooses to force-save.
# - Implausible: unusual but possible (an own goal, a missing second keeper).
#   The user is told and may save anyway.

type StatMapping = Mapping[str, object]

# (smaller key, its label, larger key, its label): the first must not exceed the
# second.
type PairRule = tuple[str, str, str, str]

OUTFIELD_PAIR_RULES: tuple[PairRule, ...] = (
    ("goals", "Goals", "shots", "Shots"),
    ("assists", "Assists", "passes", "Passes"),
    ("distance_sprinted", "Distance Sprinted", "distance_covered", "Distance Covered"),
)

GOALKEEPER_PAIR_RULES: tuple[PairRule, ...] = (
    ("saves", "Saves", "shots_on_target", "Shots On Target"),
    ("shots_on_target", "Shots On Target", "shots_against", "Shots Against"),
)

# (rate key, its label, count key, its label): with a count of 0 the rate is 0.
type RateRule = tuple[str, str, str, str]

RATE_COUNT_RULES: tuple[RateRule, ...] = (
    ("tackle_success_rate", "Tackle Success", "tackles", "Tackles"),
    ("shot_accuracy", "Shot Accuracy", "shots", "Shots"),
    ("pass_accuracy", "Pass Accuracy", "passes", "Passes"),
    ("dribble_success_rate", "Dribble Success", "dribbles", "Dribbles"),
)


@dataclass(frozen=True)
class RuleIssue:
    """A problem found by a rule, with the stats a user would edit to fix it.

    Attributes:
        message (str): Sentence describing the problem.
        stats (tuple[str, ...]): Review-screen stat keys involved (for example
            `("goals", "shots")`), so the review grid can show those rows.
    """

    message: str
    stats: tuple[str, ...] = ()


def _number(stats: StatMapping, key: str) -> int | float | None:
    """Return a stat as a number, or None when it is missing or not numeric."""
    value = stats.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _shown(value: int | float) -> str:
    """Format a stat for a message: whole numbers without a decimal point."""
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def _pair_violations(stats: StatMapping, rules: Sequence[PairRule]) -> list[str]:
    """List the pairs where the first stat is above the second."""
    violations: list[str] = []
    for key_a, label_a, key_b, label_b in rules:
        value_a = _number(stats, key_a)
        value_b = _number(stats, key_b)
        if value_a is not None and value_b is not None and value_a > value_b:
            violations.append(
                f"{label_a} ({_shown(value_a)}) should not be greater than "
                f"{label_b} ({_shown(value_b)})"
            )
    return violations


def outfield_pair_violations(stats: StatMapping) -> list[str]:
    """Return the outfield stat pairs that cannot be true.

    Goals cannot exceed shots, assists cannot exceed passes and sprinted distance
    cannot exceed distance covered. Missing values are skipped.

    Args:
        stats (StatMapping): One outfield player's stats, keyed by stat name.

    Returns:
        list[str]: One sentence per violated pair; empty when all are fine.
    """
    return _pair_violations(stats, OUTFIELD_PAIR_RULES)


def goalkeeper_pair_violations(stats: StatMapping) -> list[str]:
    """Return the goalkeeper stat pairs that cannot be true.

    Saves cannot exceed shots on target, and shots on target cannot exceed shots
    against. Missing values are skipped.

    Args:
        stats (StatMapping): One goalkeeper's stats, keyed by stat name.

    Returns:
        list[str]: One sentence per violated pair; empty when all are fine.
    """
    return _pair_violations(stats, GOALKEEPER_PAIR_RULES)


def rate_count_violations(stats: StatMapping) -> list[str]:
    """Return the rates that are above 0 although their count is 0.

    A player with no tackles has a tackle success of 0, and likewise for shot
    accuracy, pass accuracy and dribble success. A non-zero rate next to a zero
    count usually means the count was misread, so the message points at it.

    Args:
        stats (StatMapping): One outfield player's stats, keyed by stat name.

    Returns:
        list[str]: One sentence per offending rate; empty when all are fine.
    """
    violations: list[str] = []
    for rate_key, rate_label, count_key, count_label in RATE_COUNT_RULES:
        rate = _number(stats, rate_key)
        count = _number(stats, count_key)
        if rate is not None and count is not None and count == 0 and rate > 0:
            violations.append(
                f"{rate_label} is {_shown(rate)}% but {count_label} is 0. With no "
                f"{count_label.lower()} the rate must be 0, so check the "
                f"{count_label.lower()} count"
            )
    return violations


def zero_rates_for_empty_counts(stats: StatMapping) -> dict[str, int]:
    """Return the updates that set a rate to 0 wherever its count is 0.

    Used after a count is corrected to 0 on a screen that cannot edit the rate, so
    the stored rate stays consistent with the count.

    Args:
        stats (StatMapping): One outfield player's stats, keyed by stat name.

    Returns:
        dict[str, int]: Rate keys that are above 0 mapped to 0; empty if none.
    """
    updates: dict[str, int] = {}
    for rate_key, _rate_label, count_key, _count_label in RATE_COUNT_RULES:
        rate = _number(stats, rate_key)
        count = _number(stats, count_key)
        if rate is not None and count is not None and count == 0 and rate > 0:
            updates[rate_key] = 0
    return updates


def _name(performance: StatMapping) -> str:
    """Return a performance's player name for messages."""
    name = performance.get("player_name")
    return name if isinstance(name, str) and name else "A player"


def _total(performances: Sequence[StatMapping], key: str) -> int:
    """Sum a stat across performances, treating missing values as 0."""
    return sum(int(_number(p, key) or 0) for p in performances)


def match_impossible_issues(
    club_score: int, outfield: Sequence[StatMapping]
) -> list[RuleIssue]:
    """Return the match-level facts that cannot be true.

    - The players' goals add up to more than the club scored.
    - A player has more goals than shots.

    These need only the club's own score and the outfield players, and each names
    the review-screen stats a user would edit to fix it.

    Args:
        club_score (int): Goals the user's club scored in the match.
        outfield (Sequence[StatMapping]): The outfield players' performances.

    Returns:
        list[RuleIssue]: The impossible facts; empty when there are none.
    """
    issues: list[RuleIssue] = []
    goals = _total(outfield, "goals")
    if goals > club_score:
        issues.append(
            RuleIssue(
                f"The players' goals ({goals}) are more than the club scored "
                f"({club_score}).",
                ("goals",),
            )
        )
    for performance in outfield:
        player_goals = _number(performance, "goals")
        player_shots = _number(performance, "shots")
        if (
            player_goals is not None
            and player_shots is not None
            and player_goals > player_shots
        ):
            issues.append(
                RuleIssue(
                    f"{_name(performance)}: goals ({_shown(player_goals)}) are more "
                    f"than shots ({_shown(player_shots)}).",
                    ("goals", "shots"),
                )
            )
    return issues


def match_anomalies(
    club_score: int,
    opponent_score: int,
    outfield: Sequence[StatMapping],
    goalkeepers: Sequence[StatMapping],
) -> list[str]:
    """Return the match-level facts that are unusual but possible.

    - The players' goals add up to fewer than the club scored (an own goal, or a
      scorer left out).
    - The players' assists add up to more than the club scored.
    - The goalkeepers' goals conceded, penalties included, differ from the
      opponent's score (an own goal, or a goalkeeper not recorded). Shoot-out
      goals are not part of the score and are not counted.

    Args:
        club_score (int): Goals the user's club scored.
        opponent_score (int): Goals the opponent scored.
        outfield (Sequence[StatMapping]): The outfield players' performances.
        goalkeepers (Sequence[StatMapping]): The goalkeepers' performances.

    Returns:
        list[str]: One sentence per unusual fact; empty when there are none.
    """
    anomalies: list[str] = []
    goals = _total(outfield, "goals")
    if outfield and goals < club_score:
        anomalies.append(
            f"The players' goals ({goals}) are fewer than the club scored "
            f"({club_score}): an own goal, or a scorer is missing."
        )
    assists = _total(outfield, "assists")
    if assists > club_score:
        anomalies.append(
            f"The players' assists ({assists}) are more than the club scored "
            f"({club_score})."
        )
    if goalkeepers:
        conceded = _total(goalkeepers, "goals_conceded") + _total(
            goalkeepers, "penalty_goals_conceded"
        )
        if conceded > opponent_score:
            anomalies.append(
                f"The goalkeeper conceded {conceded} (penalties included) but the "
                f"opponent scored {opponent_score}."
            )
        elif conceded < opponent_score:
            anomalies.append(
                f"The goalkeeper conceded {conceded} (penalties included) but the "
                f"opponent scored {opponent_score}: an own goal, or a goalkeeper "
                "is missing."
            )
    return anomalies


# --------------- Injury timing ---------------

INJURY_UNIT_DAYS: dict[str, int] = {"Days": 1, "Weeks": 7, "Months": 30}

# A player who plays before this share of the stated time out has almost
# certainly been entered with the wrong date or length: injuries heal a little
# early in the game (the data shows players back at 75-89% of the stated time),
# but not within days of a three-month injury.
INJURY_MIN_RECOVERY_SHARE = 0.6


def injury_length_days(time_out: int, unit: str) -> int | None:
    """Return an injury's stated length in days, or None for an unknown unit.

    Args:
        time_out (int): The stated time out, in `unit`s.
        unit (str): `Days`, `Weeks` or `Months` (a month counts as 30 days).

    Returns:
        int | None: The length in days.
    """
    per_unit = INJURY_UNIT_DAYS.get(unit)
    return None if per_unit is None else time_out * per_unit


def injury_return_date(start: datetime, time_out: int, unit: str) -> datetime | None:
    """Return the date an injury is stated to end, or None for an unknown unit.

    Args:
        start (datetime): The in-game date of the injury.
        time_out (int): The stated time out, in `unit`s.
        unit (str): `Days`, `Weeks` or `Months`.

    Returns:
        datetime | None: `start` plus the stated length.
    """
    days = injury_length_days(time_out, unit)
    return None if days is None else start + timedelta(days=days)


def played_during_injury(
    injury_start: datetime, time_out: int, unit: str, match_date: datetime
) -> bool:
    """Say whether a match is implausibly soon after an injury began.

    True when the match is on a later day than the injury and before
    `INJURY_MIN_RECOVERY_SHARE` of the stated time out has passed. Injuries are
    usually entered on the day of the match they happened in, so that day is
    never counted. Pure, no I/O.

    Args:
        injury_start (datetime): The in-game date of the injury.
        time_out (int): The stated time out, in `unit`s.
        unit (str): `Days`, `Weeks` or `Months`.
        match_date (datetime): The date of the match the player appeared in.

    Returns:
        bool: True when the player played too soon for the stated time out.
    """
    length = injury_length_days(time_out, unit)
    if length is None or length <= 0:
        return False
    elapsed = (match_date.date() - injury_start.date()).days
    return 0 < elapsed < length * INJURY_MIN_RECOVERY_SHARE
