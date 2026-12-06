"""Shared utility helpers for screen coordinates and value normalization."""

import calendar
import contextlib
import difflib
import logging
import re
import string
import unicodedata
from collections.abc import Iterable
from datetime import datetime, timedelta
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


def has_unprintable_characters(text: str) -> bool:
    """Report whether text holds a replacement character or non-printable one.

    Args:
        text (str): The text to inspect.

    Returns:
        bool: True if any character is U+FFFD or not printable.
    """
    return any(ch == "�" or not ch.isprintable() for ch in text)


POSSESSION_SUM_TOLERANCE = 2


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
