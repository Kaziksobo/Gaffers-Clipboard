"""Tests for shared utility helpers in src/utils.py."""

from __future__ import annotations

import datetime as dt

import pytest

from src.utils import (
    blend_hex_colours,
    capitalize_competition_name,
    derive_season,
    find_near_names,
    find_similar_names,
    form_score_to_colour,
    has_unprintable_characters,
    is_before_reference,
    is_consecutive_season,
    is_possession_total_plausible,
    max_days_after_latest_match,
    normalize_height,
    normalize_season,
    normalize_team_name,
    parse_money,
    safe_float_conversion,
    safe_int_conversion,
    safe_normalize_name,
    same_team_name,
    scale_coordinates,
    season_start_year,
)

# ---------------------------------------------------------------------------
# safe_int_conversion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("abc", None),
        ("42", 42),
        ("  7 ", 7),
        (5, 5),
        (3.9, 3),
        (0, 0),
    ],
)
def test_safe_int_conversion(value: object, expected: int | None) -> None:
    """safe_int_conversion returns the expected int or None for each input type."""
    assert safe_int_conversion(value) == expected  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# safe_float_conversion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("abc", None),
        ("3.14", 3.14),
        ("  2.0  ", 2.0),
        (5, 5.0),
        (1.5, 1.5),
        (0, 0.0),
    ],
)
def test_safe_float_conversion(value: object, expected: float | None) -> None:
    """safe_float_conversion returns the expected float or None for each input type."""
    assert safe_float_conversion(value) == expected  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# derive_season
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("date_str", "expected_season"),
    [
        ("01/07/24", "24/25"),
        ("31/08/24", "24/25"),
        ("01/06/24", "23/24"),
        ("15/01/25", "24/25"),
        ("30/06/25", "24/25"),
    ],
)
def test_derive_season(date_str: str, expected_season: str) -> None:
    """derive_season returns the correct football season string for a date."""
    assert derive_season(date_str) == expected_season


# ---------------------------------------------------------------------------
# season_start_year
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("date", "expected_year"),
    [
        (dt.datetime(2029, 6, 30), 2028),
        (dt.datetime(2029, 7, 1), 2029),
        (dt.datetime(2029, 12, 31), 2029),
        (dt.datetime(2030, 1, 15), 2029),
        (dt.datetime(2030, 6, 30), 2029),
        (dt.datetime(2030, 7, 1), 2030),
    ],
)
def test_season_start_year(date: dt.datetime, expected_year: int) -> None:
    """season_start_year returns the calendar year in which the season started."""
    assert season_start_year(date) == expected_year


@pytest.mark.parametrize(
    "date_str",
    ["01/07/24", "31/08/24", "01/06/24", "15/01/25", "30/06/25"],
)
def test_season_start_year_agrees_with_derive_season(date_str: str) -> None:
    """season_start_year and derive_season place every date in the same season."""
    date = dt.datetime.strptime(date_str, "%d/%m/%y")
    expected_prefix = f"{season_start_year(date) % 100:02d}/"

    assert derive_season(date_str).startswith(expected_prefix)


# ---------------------------------------------------------------------------
# safe_normalize_name
# ---------------------------------------------------------------------------


def test_safe_normalize_name_returns_casefolded_stripped_string() -> None:
    """safe_normalize_name casefolds and strips a valid name string."""
    assert safe_normalize_name("  Valencia CF  ") == "valencia cf"


def test_safe_normalize_name_returns_none_for_empty_string() -> None:
    """safe_normalize_name returns None for empty or whitespace-only input."""
    assert safe_normalize_name("   ") is None
    assert safe_normalize_name("") is None


def test_safe_normalize_name_returns_none_for_non_string() -> None:
    """safe_normalize_name returns None for non-string inputs."""
    assert safe_normalize_name(123) is None  # type: ignore[arg-type]
    assert safe_normalize_name(None) is None  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# capitalize_competition_name
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("la liga", "La Liga"),
        ("uefa champions league", "UEFA Champions League"),
        ("FA cup", "FA Cup"),
        ("dfl supercup", "DFL Supercup"),
        ("efl championship", "EFL Championship"),
        ("copa del rey (copa)", "Copa Del Rey Copa"),
        ("", ""),
    ],
)
def test_capitalize_competition_name(raw: str, expected: str) -> None:
    """capitalize_competition_name title-cases words and uppercases known acronyms."""
    assert capitalize_competition_name(raw) == expected


# ---------------------------------------------------------------------------
# normalize_team_name
# ---------------------------------------------------------------------------


def test_normalize_team_name_returns_reference_on_exact_match() -> None:
    """normalize_team_name returns the reference name on a case-insensitive match."""
    references = ["Valencia CF", "Real Madrid"]
    assert normalize_team_name("Valencia CF", references) == "Valencia CF"


def test_normalize_team_name_strips_fc_suffix_for_match() -> None:
    """normalize_team_name matches across FC/CF prefix and suffix differences."""
    references = ["Valencia CF", "FC Barcelona"]
    assert normalize_team_name("Valencia", references) == "Valencia CF"
    assert normalize_team_name("Barcelona", references) == "FC Barcelona"


def test_normalize_team_name_is_case_insensitive() -> None:
    """normalize_team_name comparison ignores case differences."""
    references = ["Real Madrid"]
    assert normalize_team_name("real madrid", references) == "Real Madrid"


def test_normalize_team_name_returns_original_when_no_match() -> None:
    """normalize_team_name returns the original target when no reference matches."""
    references = ["Valencia CF", "Real Madrid"]
    assert normalize_team_name("Atletico Madrid", references) == "Atletico Madrid"


def test_normalize_team_name_raises_for_empty_target() -> None:
    """normalize_team_name raises ValueError when the target name is empty."""
    with pytest.raises(ValueError, match="Target name must be a non-empty string"):
        normalize_team_name("", ["Valencia CF"])


# ---------------------------------------------------------------------------
# scale_coordinates
# ---------------------------------------------------------------------------


def test_scale_coordinates_scales_leaf_roi() -> None:
    """scale_coordinates converts normalised ROI values to pixel coordinates."""
    coords = {"scoreboard": {"score": {"x1": 0.5, "y1": 0.25, "x2": 0.75, "y2": 0.5}}}
    result = scale_coordinates(coords, 1920, 1080)
    assert result["scoreboard"]["score"] == {
        "x1": 960,
        "y1": 270,
        "x2": 1440,
        "y2": 540,
    }


def test_scale_coordinates_handles_nested_structure() -> None:
    """scale_coordinates recursively descends into nested coordinate branches."""
    coords = {
        "match": {
            "home": {"x1": 0.0, "y1": 0.0, "x2": 0.5, "y2": 1.0},
            "away": {"x1": 0.5, "y1": 0.0, "x2": 1.0, "y2": 1.0},
        }
    }
    result = scale_coordinates(coords, 1000, 500)
    assert result["match"]["home"] == {"x1": 0, "y1": 0, "x2": 500, "y2": 500}
    assert result["match"]["away"] == {"x1": 500, "y1": 0, "x2": 1000, "y2": 500}


# ---------------------------------------------------------------------------
# blend_hex_colours
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("t", "expected"),
    [
        (0.0, "#000000"),
        (1.0, "#ffffff"),
        (0.5, "#808080"),
        (-1.0, "#000000"),
        (2.0, "#ffffff"),
    ],
)
def test_blend_hex_colours_interpolates_and_clamps(t: float, expected: str) -> None:
    """blend_hex_colours interpolates linearly and clamps t to the 0-1 range."""
    assert blend_hex_colours("#000000", "#ffffff", t) == expected


def test_blend_hex_colours_blends_each_channel_independently() -> None:
    """blend_hex_colours interpolates the red, green, and blue channels separately."""
    assert blend_hex_colours("#ff0000", "#0000ff", 0.5) == "#800080"


@pytest.mark.parametrize("bad", ["ff4c4c", "#fff", "#ff4c4cff", "", "#gg0000"])
def test_blend_hex_colours_raises_for_invalid_start(bad: str) -> None:
    """blend_hex_colours raises ValueError when the start colour is malformed."""
    with pytest.raises(ValueError):
        blend_hex_colours(bad, "#ffffff", 0.5)


def test_blend_hex_colours_raises_for_invalid_end() -> None:
    """blend_hex_colours raises ValueError when the end colour is malformed."""
    with pytest.raises(ValueError):
        blend_hex_colours("#000000", "ffffff", 0.5)


# ---------------------------------------------------------------------------
# form_score_to_colour
# ---------------------------------------------------------------------------

_RED = "#ff4c4c"
_AMBER = "#ffcc00"
_GREEN = "#4caf50"


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0.0, _AMBER),
        (1.0, _GREEN),
        (-1.0, _RED),
        (2.5, _GREEN),
        (-2.5, _RED),
    ],
)
def test_form_score_to_colour_hits_stops_and_saturates(
    score: float, expected: str
) -> None:
    """The gradient returns the exact stop colours and saturates beyond +/-1."""
    assert form_score_to_colour(score, _RED, _AMBER, _GREEN) == expected


def test_form_score_to_colour_blends_toward_positive_above_zero() -> None:
    """A positive score blends from amber toward green."""
    assert form_score_to_colour(0.5, _RED, _AMBER, _GREEN) == "#a6be28"


def test_form_score_to_colour_blends_toward_negative_below_zero() -> None:
    """A negative score blends from amber toward red, not through green."""
    assert form_score_to_colour(-0.5, _RED, _AMBER, _GREEN) == "#ff8c26"


# ---------------------------------------------------------------------------
# max_days_after_latest_match
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reference", "new_date", "expected"),
    [
        # Same season: tight limit (the 66-day Sep -> Nov gap must exceed it)
        (dt.datetime(2027, 9, 18), dt.datetime(2027, 11, 23), 30),
        (dt.datetime(2027, 1, 10), dt.datetime(2027, 5, 1), 30),
        # Next season: off-season allowance
        (dt.datetime(2027, 5, 23), dt.datetime(2027, 8, 14), 120),
        # Season boundary: 30 June and 1 July are different seasons
        (dt.datetime(2027, 6, 30), dt.datetime(2027, 7, 1), 120),
    ],
)
def test_max_days_after_latest_match(
    reference: dt.datetime, new_date: dt.datetime, expected: int
) -> None:
    """The allowance is tight within a season and wider across seasons."""
    assert max_days_after_latest_match(reference, new_date) == expected


# ---------------------------------------------------------------------------
# is_possession_total_plausible
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("home", "away", "expected"),
    [
        (62, 38, True),
        (55, 46, True),  # each side is rounded, so 101 is fine
        (100, 0, True),
        (62, 1, False),  # Valencia match 68: a digit lost on one side
        (8, 60, False),  # Valencia match 110
        (43, 8, False),  # Valencia match 157
        (60, 45, False),  # over 100
    ],
)
def test_is_possession_total_plausible(home: int, away: int, expected: bool) -> None:
    """Possession must add up to about 100, in either direction."""
    assert is_possession_total_plausible(home, away) is expected


def test_is_possession_total_plausible_respects_custom_tolerance() -> None:
    """A wider tolerance accepts a total that the default rejects."""
    assert is_possession_total_plausible(60, 37) is False
    assert is_possession_total_plausible(60, 37, tolerance=3) is True


# ---------------------------------------------------------------------------
# find_similar_names
# ---------------------------------------------------------------------------


def test_find_similar_names_suggests_the_correctly_spelled_team() -> None:
    """A one-letter typo is matched to the existing spelling."""
    known = ["Villarreal CF", "Valencia CF"]
    assert find_similar_names("Villareal CF", known) == ["Villarreal CF"]


def test_find_similar_names_returns_best_match_first() -> None:
    """The closest known name comes before a weaker one."""
    known = ["Real Madrid B", "Real Madrid"]
    assert find_similar_names("Real Madrd", known) == ["Real Madrid", "Real Madrid B"]


@pytest.mark.parametrize(
    ("candidate", "known"),
    [
        ("villarreal cf", ["Villarreal CF"]),  # case only
        ("Villarreal", ["Villarreal CF"]),  # missing CF
        ("FC Barcelona", ["Barcelona"]),  # FC prefix
        ("Atlético Madrid", ["Atletico Madrid"]),  # accent only
        ("Copa Del Rey", ["Copa del Rey"]),
    ],
)
def test_find_similar_names_ignores_names_that_already_resolve(
    candidate: str, known: list[str]
) -> None:
    """A name that folds to a known name needs no suggestion."""
    assert find_similar_names(candidate, known) == []


@pytest.mark.parametrize(
    ("candidate", "known"),
    [
        ("Manchester City", ["Manchester United"]),
        ("UEFA Europa Conference League", ["UEFA Europa League"]),
        ("EFL Trophy", ["EFL Cup"]),
        ("Athletic Club", ["Atletico Madrid"]),
    ],
)
def test_find_similar_names_leaves_distinct_names_alone(
    candidate: str, known: list[str]
) -> None:
    """Genuinely different teams and competitions are not suggested."""
    assert find_similar_names(candidate, known) == []


def test_find_similar_names_handles_competition_typos() -> None:
    """A misspelled competition is matched to the one already in the career."""
    known = ["Premier League", "FA Cup"]
    assert find_similar_names("Premier Leauge", known) == ["Premier League"]


def test_find_similar_names_with_empty_input_or_known() -> None:
    """Empty candidates and empty known lists give no suggestions."""
    assert find_similar_names("", ["Arsenal"]) == []
    assert find_similar_names("   ", ["Arsenal"]) == []
    assert find_similar_names("Arsenal", []) == []


# ---------------------------------------------------------------------------
# has_unprintable_characters
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Premier League", False),
        ("Supercopa De España", False),  # a real n-tilde is fine
        ("Supercopa De Espa�a", True),  # replacement character
        ("Premier\tLeague", True),
        ("Premier\x00League", True),
    ],
)
def test_has_unprintable_characters(text: str, expected: bool) -> None:
    """Replacement and control characters are flagged; accents are not."""
    assert has_unprintable_characters(text) is expected


# ---------------------------------------------------------------------------
# normalize_height
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("5'2", "5'2\""),
        ("5'2\"", "5'2\""),
        ("5' 2", "5'2\""),
        ("5' 2\"", "5'2\""),
        ("5'2''", "5'2\""),
        ("5ft 2in", "5'2\""),
        ("5ft2in", "5'2\""),
        ("5FT 2IN", "5'2\""),
        ("  6'11  ", "6'11\""),
        ("6'0", "6'0\""),
        ("1'0", "1'0\""),
        ("8'11", "8'11\""),
        ("08'02", "8'2\""),
    ],
)
def test_normalize_height_accepts_feet_and_inches(text: str, expected: str) -> None:
    """Closing quote and spaces are optional; the result is always feet'inches."""
    assert normalize_height(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "5'",
        "'2",
        "5'12",
        "9'2",
        "0'5",
        "5'2\"x",
        "five two",
        "5.2",
        "182cm",
        "5 2",
        "-5'2",
    ],
)
def test_normalize_height_rejects_unrecognised_or_out_of_range(text: str) -> None:
    """Anything that is not feet and inches in range is rejected."""
    assert normalize_height(text) is None


# ---------------------------------------------------------------------------
# parse_money
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("45,000", 45_000),
        ("£45k", 45_000),
        ("$45K", 45_000),
        ("€2m", 2_000_000),
        ("1.5m", 1_500_000),
        ("2.5K", 2_500),
        ("1.1M", 1_100_000),
        ("1m", 1_000_000),
        ("10", 10),
        ("10%", 10),
        (" 125,000,000 ", 125_000_000),
        ("0", 0),
        ("0.5m", 500_000),
    ],
)
def test_parse_money_reads_typed_amounts(text: str, expected: int) -> None:
    """Symbols, commas, spaces and a k or m suffix of either case are understood."""
    assert parse_money(text) == expected


@pytest.mark.parametrize(
    "text",
    ["", "   ", "abc", "k", "m", "1.2.3m", "-5", "12x", "1.2345k", "5km", None],
)
def test_parse_money_rejects_blank_and_unreadable_text(text: str | None) -> None:
    """Blank text and anything that is not an exact whole amount is None."""
    assert parse_money(text) is None


# ---------------------------------------------------------------------------
# is_before_reference
# ---------------------------------------------------------------------------


def test_is_before_reference_is_strict_and_ignores_missing_reference() -> None:
    """Only a strictly earlier date counts; no reference never does."""
    reference = dt.datetime(2030, 7, 1)
    assert is_before_reference(dt.datetime(2030, 6, 30), reference)
    assert not is_before_reference(reference, reference)
    assert not is_before_reference(dt.datetime(2030, 7, 2), reference)
    assert not is_before_reference(dt.datetime(2020, 1, 1), None)


# ---------------------------------------------------------------------------
# find_near_names (people: spelling variants count as near, not just typos)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "known", "expected"),
    [
        ("Mbappe", ["Mbappé", "Saka"], ["Mbappé"]),  # accent only
        ("jon smith", ["John Smith", "Jane Doe"], ["John Smith"]),  # typo
        ("Declan  Rice", ["Declan Rice"], ["Declan Rice"]),  # extra space inside
        ("Rice, Declan", ["Declan Rice"], []),  # reordered names are not near
        ("Saka", ["Sako", "Rice"], []),  # too short to be sure
        ("Pedro Neto", ["Pedro Porro"], []),  # different people
    ],
)
def test_find_near_names_finds_accent_and_typo_variants(
    typed: str, known: list[str], expected: list[str]
) -> None:
    """Accent-only and one-letter variants are near; different people are not."""
    assert find_near_names(typed, known) == expected


def test_find_near_names_skips_an_exact_match_apart_from_case_and_spaces() -> None:
    """A name that is the same apart from case or edges is an exact match."""
    assert find_near_names("  john smith ", ["John Smith"]) == []


def test_find_near_names_lists_accent_variants_before_typos() -> None:
    """Folded-equal names come first (in the order given), then the closest typos."""
    known = ["Joze Silva", "José Silva", "Jose Silva"]
    assert find_near_names("Jose  silva", known) == [
        "José Silva",
        "Jose Silva",
        "Joze Silva",
    ]


def test_find_near_names_ignores_blank_input_and_blank_known_names() -> None:
    """Nothing is suggested for an empty name."""
    assert find_near_names("", ["John Smith"]) == []
    assert find_near_names("John Smith", ["", "   "]) == []


# ---------------------------------------------------------------------------
# normalize_season / is_consecutive_season
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("24/25", "24/25"),
        ("  24/25 ", "24/25"),
        ("2024/2025", "24/25"),  # the long form keeps its last two digits
        ("1999/2000", "99/00"),
        ("2024/25", None),
        ("24-25", None),
        ("24/5", None),
        ("", None),
        ("abcd", None),
    ],
)
def test_normalize_season_accepts_short_and_long_forms(
    typed: str, expected: str | None
) -> None:
    """Both forms normalise to YY/YY; anything else is not a season shape."""
    assert normalize_season(typed) == expected


@pytest.mark.parametrize(
    ("season", "expected"),
    [
        ("24/25", True),
        ("99/00", True),  # rolls over the century
        ("09/10", True),
        ("24/30", False),
        ("24/24", False),
        ("25/24", False),
        ("00/99", False),
    ],
)
def test_a_season_must_end_the_year_after_it_starts(
    season: str, expected: bool
) -> None:
    """The second year is the first plus one, modulo 100."""
    assert is_consecutive_season(season) is expected


# ---------------------------------------------------------------------------
# same_team_name
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        ("Valencia CF", "valencia cf", True),
        ("Valencia CF", "Valencia", True),  # FC/CF is ignored
        ("Atlético Madrid", "Atletico Madrid", True),
        ("Real Madrid", "Real Betis", False),
        ("", "", False),  # nothing is not a match
        ("FC", "CF", False),
    ],
)
def test_same_team_name_ignores_case_accents_and_club_suffixes(
    first: str, second: str, expected: bool
) -> None:
    """Team names are the same when they fold to the same non-empty key."""
    assert same_team_name(first, second) is expected
