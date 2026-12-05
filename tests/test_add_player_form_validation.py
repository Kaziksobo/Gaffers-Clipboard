"""Tests that an invalid height or position shows only its own popup.

The add-player forms are driven through stand-in hosts (the view classes need a
Tk window), using the real validation methods so the popups that open are the
ones a user would see.
"""

from types import SimpleNamespace
from typing import Any

import pytest

from src.views.add_gk_frame import AddGKFrame
from src.views.add_outfield_frame_1 import AddOutfieldFrame1
from src.views.base_view_frame import BaseViewFrame

INVALID_FIELDS = ["Enter name here", "dd/mm/yy", "Height (ft'in\")", ""]


class _Entry:
    """Minimal stand-in for an entry or variable exposing `get()`."""

    def __init__(self, value: str) -> None:
        self._value = value

    def get(self) -> str:
        """Return the stored text."""
        return self._value


def _submit(frame: type, host: SimpleNamespace) -> None:
    """Press the form's submit button (the outfield page calls it Next Page)."""
    handler = "on_next_page" if frame is AddOutfieldFrame1 else "_on_done_button_press"
    getattr(frame, handler)(host)


def _host(frame: type, *, height: str = "", position: str = "") -> SimpleNamespace:
    """Build a stand-in host that records every popup the form opens."""
    popups: list[str] = []
    host = SimpleNamespace(
        popups=popups,
        height_entry=_Entry(height),
        position_entry=_Entry(position),
        name_entry=_Entry("New Player"),
        country_entry=_Entry("England"),
        in_game_date_entry=_Entry("01/08/24"),
        age_entry=_Entry("24"),
        weight_entry=_Entry("170"),
        player_dropdown_var=_Entry(""),
        attr_vars={},
        attr_definitions=[],
        attr_definitions_physical=[],
        attr_definitions_mental=[],
        show_warning=lambda title, *_a, **_k: popups.append(title),
        show_error=lambda title, *_a, **_k: popups.append(title),
        validate_attr_range=lambda *_a, **_k: True,
        resolve_selected_player=lambda _value: None,
        check_missing_fields=lambda *_a, **_k: popups.append("Missing Information"),
        _validate_required_fields=lambda *_a, **_k: (
            popups.append("Missing Information") or False
        ),
        validate_age=lambda *_a, **_k: True,
        validate_weight=lambda *_a, **_k: True,
    )
    host._read_age_and_weight = lambda data: frame._read_age_and_weight(host, data)
    host.validate_height = lambda text: BaseViewFrame.validate_height(host, text)
    host.validate_position = lambda text: BaseViewFrame.validate_position(host, text)
    host._get_height = lambda invalid: frame._get_height(host, invalid)
    if hasattr(frame, "_get_position"):
        host._get_position = lambda invalid: frame._get_position(host, invalid)
    return host


@pytest.mark.parametrize("frame", [AddGKFrame, AddOutfieldFrame1])
@pytest.mark.parametrize("height", ["5'12", "9'2", "tall", "5'"])
def test_an_invalid_height_shows_only_its_own_popup(frame: type, height: str) -> None:
    """The form stops after the height popup; it does not also report it missing."""
    host = _host(frame, height=height, position="CM")

    _submit(frame, host)

    assert host.popups == ["Invalid Height Format"]


@pytest.mark.parametrize("frame", [AddGKFrame, AddOutfieldFrame1])
@pytest.mark.parametrize("height", ["5'2", "5'2\"", "5' 2", "5ft 2in"])
def test_a_lenient_height_is_accepted_and_the_form_carries_on(
    frame: type, height: str
) -> None:
    """Valid heights raise no height popup, so the form goes on to its next check."""
    host = _host(frame, height=height, position="CM")

    _submit(frame, host)

    assert "Invalid Height Format" not in host.popups
    assert host.popups == ["Missing Information"]


def test_an_invalid_position_shows_only_its_own_popup() -> None:
    """An unrecognised position stops the outfield form after its own popup."""
    host = _host(AddOutfieldFrame1, height="5'2", position="XX")

    _submit(AddOutfieldFrame1, host)

    assert host.popups == ["Invalid Position"]


@pytest.mark.parametrize(
    ("frame", "extra"),
    [(AddGKFrame, {}), (AddOutfieldFrame1, {"position": "CM"})],
)
def test_the_height_helper_distinguishes_empty_from_invalid(
    frame: type, extra: dict[str, Any]
) -> None:
    """Empty and placeholder heights carry on, a bad one stops, a good one parses."""
    empty = _host(frame, height="", **extra)
    placeholder = _host(frame, height="Height (ft'in\")", **extra)
    bad = _host(frame, height="5'12", **extra)
    good = _host(frame, height="5'2", **extra)

    assert frame._get_height(empty, INVALID_FIELDS) == (True, None)
    assert frame._get_height(placeholder, INVALID_FIELDS) == (True, None)
    assert frame._get_height(bad, INVALID_FIELDS) == (False, None)
    assert frame._get_height(good, INVALID_FIELDS) == (True, "5'2\"")
    assert empty.popups == placeholder.popups == good.popups == []
    assert bad.popups == ["Invalid Height Format"]


def test_the_position_helper_distinguishes_empty_from_invalid() -> None:
    """Empty carries on, an unknown code stops, a known one is upper-cased."""
    frame = AddOutfieldFrame1
    empty = _host(frame, position="")
    bad = _host(frame, position="XX")
    good = _host(frame, position=" cam ")

    assert frame._get_position(empty, INVALID_FIELDS) == (True, None)
    assert frame._get_position(bad, INVALID_FIELDS) == (False, None)
    assert frame._get_position(good, INVALID_FIELDS) == (True, "CAM")
    assert bad.popups == ["Invalid Position"]
    assert empty.popups == good.popups == []
