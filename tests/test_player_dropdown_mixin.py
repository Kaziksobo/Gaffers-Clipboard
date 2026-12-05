"""Tests for the player-id plumbing of the shared view mixins."""

from types import SimpleNamespace
from typing import Any

import pytest

from src.views.mixins import (
    FinancialPromptMixin,
    PerformanceSidebarMixin,
    PlayerDropdownMixin,
)

CHOICES = [
    {"id": 4, "label": "Sam Smith (CB, 30)"},
    {"id": 9, "label": "Sam Smith (ST, 19)"},
    {"id": 2, "label": "Bukayo Saka"},
]


def _host(choices: list[dict[str, Any]] | None = None) -> SimpleNamespace:
    """Build a stand-in dropdown host with a controller returning `choices`."""
    values: list[list[str]] = []
    shown: list[str] = []
    controller = SimpleNamespace(
        get_all_player_choices=lambda **_kwargs: choices if choices is not None else [],
        show_frame=lambda frame: shown.append(frame),
        get_frame_class=lambda name: name,
    )
    host = SimpleNamespace(
        controller=controller,
        player_dropdown=SimpleNamespace(set_values=values.append),
        show_warning=lambda **_kwargs: None,
        values=values,
        shown=shown,
    )
    host.enforce_player_database = lambda **kwargs: (
        PlayerDropdownMixin.enforce_player_database(host, **kwargs)
    )
    return host


def test_refreshing_the_dropdown_remembers_which_id_each_label_stands_for() -> None:
    """Same-name players have different labels, and each label maps to its id."""
    host = _host(CHOICES)

    PlayerDropdownMixin.refresh_player_dropdown(host)

    assert host.values == [["Sam Smith (CB, 30)", "Sam Smith (ST, 19)", "Bukayo Saka"]]
    assert host.player_ids_by_label == {
        "Sam Smith (CB, 30)": 4,
        "Sam Smith (ST, 19)": 9,
        "Bukayo Saka": 2,
    }


def test_resolving_a_label_returns_the_matching_player() -> None:
    """A label picks the right twin, ignoring surrounding whitespace."""
    host = _host(CHOICES)
    PlayerDropdownMixin.refresh_player_dropdown(host)

    assert PlayerDropdownMixin.resolve_selected_player(
        host, "  Sam Smith (ST, 19) "
    ) == {"id": 9, "label": "Sam Smith (ST, 19)"}


@pytest.mark.parametrize(
    "value", [None, "", "   ", "Click here to select player", "Sam Smith"]
)
def test_resolving_anything_else_returns_nobody(value: str | None) -> None:
    """Placeholders, blanks and labels that are not listed resolve to no player."""
    host = _host(CHOICES)
    PlayerDropdownMixin.refresh_player_dropdown(host)

    assert PlayerDropdownMixin.resolve_selected_player(host, value) is None


def test_resolving_before_the_dropdown_was_filled_returns_nobody() -> None:
    """With no dropdown refresh yet there is nothing to resolve against."""
    assert PlayerDropdownMixin.resolve_selected_player(_host(), "Bukayo Saka") is None


def test_an_empty_library_warns_and_returns_to_the_library() -> None:
    """With no players the required dropdown sends the user to the library."""
    host = _host([])

    PlayerDropdownMixin.refresh_player_dropdown(host)

    assert host.values == []
    assert host.shown == ["PlayerLibraryFrame"]


def test_the_optional_dropdown_tolerates_an_empty_library() -> None:
    """The optional dropdown (add-player forms) never redirects."""
    host = _host([])

    PlayerDropdownMixin.refresh_optional_player_dropdown(host)

    assert host.shown == []
    assert host.player_ids_by_label == {}


def test_sidebar_removal_passes_the_player_id_as_a_number() -> None:
    """Sidebar rows hand over the id as text; the controller gets an int."""
    removed: list[int] = []
    host = SimpleNamespace(
        controller=SimpleNamespace(remove_player_from_buffer=removed.append),
        refresh_performance_sidebar=lambda: None,
    )

    PerformanceSidebarMixin.remove_player_from_buffer(host, "12")

    assert removed == [12]


def test_financial_prompt_queues_the_player_by_id() -> None:
    """Accepting the prompt queues the player id for the financial page."""
    queued: list[Any] = []
    frames: list[Any] = []
    host = SimpleNamespace(
        controller=SimpleNamespace(
            player_has_financial_data=lambda _id: False,
            queue_financial_player=queued.append,
            show_frame=frames.append,
            get_frame_class=lambda name: name,
        ),
        show_warning=lambda **_kwargs: "Add financials now",
    )

    assert FinancialPromptMixin.offer_financial_entry(host, 12, "Sam Smith") is True
    assert queued == [12]
    assert frames == ["AddFinancialFrame"]


def test_players_who_share_a_label_resolve_to_the_first_of_them() -> None:
    """Players identical in every shown detail share a label; the first wins."""
    host = _host([{"id": 4, "label": "Sam Smith"}, {"id": 9, "label": "Sam Smith"}])

    PlayerDropdownMixin.refresh_player_dropdown(host)

    assert host.player_ids_by_label == {"Sam Smith": 4}
