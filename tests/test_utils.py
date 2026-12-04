"""Tests for shared utility helpers in src/utils.py."""

from __future__ import annotations

import datetime as dt

import pytest

from src.utils import (
    blend_hex_colours,
    capitalize_competition_name,
    derive_season,
    form_score_to_colour,
    max_days_after_latest_match,
    normalize_team_name,
    safe_float_conversion,
    safe_int_conversion,
    safe_normalize_name,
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
