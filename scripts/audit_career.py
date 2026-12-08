"""Audit a career folder for saved data that looks wrong. Read-only.

Overview
--------
Runs every consistency check the app applies when data is entered, plus a few that
only make sense over the whole career, against a career folder as the app wrote it
(``data/<folder>/`` or ``datasets/careers/<folder>/``). It never writes anything.
Use it before importing a career into ``datasets/`` to see what needs fixing by hand.

The checks reuse the app's own functions (the stat rules, the availability and
injury rules, the name matching), so what is reported here is exactly what the app
would question.

Quick Start
-----------
    uv run python scripts/audit_career.py data/valencia_cf_1
    uv run python scripts/audit_career.py data/valencia_cf_1 data/arsenal_2 --quiet

Severity
--------
- ``IMPOSSIBLE``: cannot be true (a rule broken, a player who was not at the club
  playing, unreadable rows). The app would refuse to save these.
- ``CHECK``: unusual but possible (an own goal, an injury played through, a likely
  duplicate). Worth a look against the game.
- ``INFO``: only worth knowing (a large jump in value, teams seen once).

The exit code is 1 when anything is IMPOSSIBLE, otherwise 0.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal

from pydantic import TypeAdapter, ValidationError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.schemas import FinancialSnapshot, Match, Player  # noqa: E402
from src.services.app.financials_service import financial_entry_warnings  # noqa: E402
from src.utils import (  # noqa: E402
    find_near_names,
    find_similar_names,
    goalkeeper_pair_violations,
    is_possession_total_plausible,
    match_anomalies,
    match_impossible_issues,
    outfield_pair_violations,
    played_during_injury,
    rate_count_violations,
)

Severity = Literal["impossible", "check", "info"]
_SEVERITY_ORDER: tuple[Severity, ...] = ("impossible", "check", "info")
_SEVERITY_TITLES: dict[Severity, str] = {
    "impossible": "IMPOSSIBLE",
    "check": "CHECK",
    "info": "INFO",
}
_DEPARTURES = ("sold", "retired", "loaned_out", "loan_in_ended", "loan_return")


@dataclass(frozen=True)
class Finding:
    """One thing the audit found.

    Attributes:
        severity (Severity): `impossible`, `check` or `info`.
        category (str): Short name for the kind of finding, used for grouping.
        subject (str): What it is about, for example `match 56` or a player name.
        message (str): Sentence describing the problem.
    """

    severity: Severity
    category: str
    subject: str
    message: str


def _validate_rows[T](
    rows: object, model: type[T], file_name: str
) -> tuple[list[T], list[Finding]]:
    """Validate each row of a JSON list, keeping the valid ones and reporting the rest.

    Args:
        rows (object): The decoded JSON value, expected to be a list.
        model (type[T]): The model each row must satisfy.
        file_name (str): The file the rows came from, for messages.

    Returns:
        tuple: The valid models and a finding for every row that failed (or for the
        whole file when it is not a list).
    """
    if not isinstance(rows, list):
        return [], [
            Finding(
                "impossible",
                "unreadable",
                file_name,
                f"{file_name} does not contain a list of records.",
            )
        ]
    adapter = TypeAdapter(model)
    valid: list[T] = []
    findings: list[Finding] = []
    for position, row in enumerate(rows, start=1):
        try:
            valid.append(adapter.validate_python(row))
        except ValidationError as error:
            first = error.errors()[0] if error.errors() else {}
            where = ".".join(str(part) for part in first.get("loc", ()))
            label = (
                f"id {row['id']}"
                if isinstance(row, dict) and "id" in row
                else f"position {position}"
            )
            findings.append(
                Finding(
                    "impossible",
                    "unreadable",
                    f"{file_name} {label}",
                    f"Row cannot be read ({where}: {first.get('msg', 'invalid')}).",
                )
            )
    return valid, findings


def _name(players: dict[int, Player], player_id: int) -> str:
    """Return a player's display name, or a placeholder for an unknown id."""
    player = players.get(player_id)
    return player.name.title() if player else f"player id {player_id}"


def check_match_stats(
    matches: list[Match], players: dict[int, Player], club: str
) -> list[Finding]:
    """Check each match's stats, scoreline and availability.

    Covers the stat-pair and rate rules per player, the impossible and unusual
    match-level facts, a player who was not at the club on the match date, an
    injury played through, possession totals that do not add up, and a match in
    which neither team is the career's club.

    Args:
        matches (list[Match]): The career's matches.
        players (dict[int, Player]): Players keyed by id.
        club (str): The career's club name.

    Returns:
        list[Finding]: Everything found, in match order.
    """
    findings: list[Finding] = []
    for match in sorted(matches, key=lambda m: m.id):
        data = match.data
        subject = f"match {match.id} ({data.in_game_date:%d/%m/%y})"
        if not is_possession_total_plausible(
            data.home_stats.possession, data.away_stats.possession
        ):
            total = data.home_stats.possession + data.away_stats.possession
            findings.append(
                Finding(
                    "check",
                    "possession",
                    subject,
                    f"Possession adds up to {total}, not about 100 "
                    f"({data.home_stats.possession}/{data.away_stats.possession}).",
                )
            )
        outfield: list[dict[str, Any]] = []
        keepers: list[dict[str, Any]] = []
        for performance in match.player_performances:
            values = performance.model_dump()
            values["player_name"] = _name(players, performance.player_id)
            is_outfield = performance.performance_type == "Outfield"
            (outfield if is_outfield else keepers).append(values)
            rules = (
                outfield_pair_violations(values) + rate_count_violations(values)
                if is_outfield
                else goalkeeper_pair_violations(values)
            )
            findings += [
                Finding(
                    "impossible",
                    "stat rule",
                    f"{subject} {values['player_name']}",
                    text,
                )
                for text in rules
            ]
            findings += _check_player_in_match(
                match, players, performance.player_id, subject
            )

        if club not in (data.home_team_name, data.away_team_name):
            findings.append(
                Finding(
                    "check",
                    "club not in match",
                    subject,
                    f"Neither {data.home_team_name} nor {data.away_team_name} is "
                    f"{club}.",
                )
            )
            continue
        home = data.home_team_name == club
        club_score = data.home_score if home else data.away_score
        opponent_score = data.away_score if home else data.home_score
        findings += [
            Finding("impossible", "match facts", subject, issue.message)
            for issue in match_impossible_issues(club_score, outfield)
        ]
        if outfield:
            findings += [
                Finding("check", "match facts", subject, text)
                for text in match_anomalies(
                    club_score, opponent_score, outfield, keepers
                )
            ]
    return findings


def _check_player_in_match(
    match: Match, players: dict[int, Player], player_id: int, subject: str
) -> list[Finding]:
    """Check one performer: known, at the club that day, not mid-injury."""
    player = players.get(player_id)
    if player is None:
        return [
            Finding(
                "impossible",
                "unknown player",
                subject,
                f"Stats name player id {player_id}, who is not in players.json.",
            )
        ]
    played_on = match.data.in_game_date
    findings: list[Finding] = []
    if player.was_at_club_on(played_on) is False:
        note = player.club_status_note_on(played_on)
        findings.append(
            Finding(
                "impossible",
                "not at the club",
                f"{subject} {player.name.title()}",
                f"Played on {played_on:%d/%m/%y} but was not at the club"
                + (f" ({note})." if note else "."),
            )
        )
    for injury in player.injury_history:
        if played_during_injury(
            injury.in_game_date, injury.time_out, injury.time_out_unit, played_on
        ):
            findings.append(
                Finding(
                    "check",
                    "played through an injury",
                    f"{subject} {player.name.title()}",
                    f"Played on {played_on:%d/%m/%y}, soon after a "
                    f"{injury.injury_detail} ({injury.time_out} "
                    f"{injury.time_out_unit.lower()}) dated "
                    f"{injury.in_game_date:%d/%m/%y}.",
                )
            )
    return findings


def check_match_list(matches: list[Match]) -> list[Finding]:
    """Check the set of matches: duplicates and ids that are out of date order.

    Args:
        matches (list[Match]): The career's matches.

    Returns:
        list[Finding]: Duplicate matches and ids dated before an earlier id.
    """
    findings: list[Finding] = []
    seen: dict[tuple[object, ...], int] = {}
    latest_date = None
    for match in sorted(matches, key=lambda m: m.id):
        data = match.data
        key = (
            data.in_game_date.date(),
            data.home_team_name.casefold(),
            data.away_team_name.casefold(),
            data.home_score,
            data.away_score,
        )
        if key in seen:
            findings.append(
                Finding(
                    "check",
                    "duplicate match",
                    f"match {match.id}",
                    f"Same date, teams and score as match {seen[key]}.",
                )
            )
        seen.setdefault(key, match.id)
        if latest_date is not None and data.in_game_date < latest_date:
            findings.append(
                Finding(
                    "check",
                    "match out of order",
                    f"match {match.id}",
                    f"Dated {data.in_game_date:%d/%m/%y}, before an earlier "
                    f"match id ({latest_date:%d/%m/%y}).",
                )
            )
        latest_date = max(latest_date or data.in_game_date, data.in_game_date)
    return findings


def check_players(players: dict[int, Player], matches: list[Match]) -> list[Finding]:
    """Check each player's history on its own and against their appearances.

    Covers players with no financial entry, snapshots dated before an earlier
    entry, the same screen saved twice, a sale, retirement or loan dated before the
    player's last match, and large jumps between financial entries.

    Args:
        players (dict[int, Player]): Players keyed by id.
        matches (list[Match]): The career's matches.

    Returns:
        list[Finding]: Everything found, in player id order.
    """
    last_played: dict[int, Any] = {}
    for match in matches:
        for performance in match.player_performances:
            when = match.data.in_game_date
            last_played[performance.player_id] = max(
                last_played.get(performance.player_id, when), when
            )

    findings: list[Finding] = []
    for player in sorted(players.values(), key=lambda p: p.id):
        who = player.name.title()
        if not player.financial_history:
            findings.append(
                Finding("check", "no financials", who, "Has no financial entry.")
            )
        findings += _check_snapshots(who, player)
        for movement in player.movement_history:
            last = last_played.get(player.id)
            if (
                movement.kind in _DEPARTURES
                and not movement.automatic
                and movement.in_game_date is not None
                and last is not None
                and movement.in_game_date < last
            ):
                findings.append(
                    Finding(
                        "check",
                        "transfer before a match",
                        who,
                        f"{movement.kind} dated {movement.in_game_date:%d/%m/%y}, "
                        f"before their last match ({last:%d/%m/%y}).",
                    )
                )
    return findings


def _check_snapshots(who: str, player: Player) -> list[Finding]:
    """Check one player's attribute and financial snapshots."""
    findings: list[Finding] = []
    for label, history in (
        ("attribute", player.attribute_history),
        ("financial", player.financial_history),
    ):
        entered = sorted(history, key=lambda s: s.datetime)
        for earlier, later in pairwise(entered):
            if later.in_game_date < earlier.in_game_date:
                findings.append(
                    Finding(
                        "check",
                        "snapshot out of order",
                        who,
                        f"A {label} update dated {later.in_game_date:%d/%m/%y} was "
                        f"entered after one dated {earlier.in_game_date:%d/%m/%y}.",
                    )
                )
            if (
                label == "attribute"
                and later.in_game_date == earlier.in_game_date
                and later.model_dump(exclude={"datetime"})
                == earlier.model_dump(exclude={"datetime"})
            ):
                findings.append(
                    Finding(
                        "check",
                        "duplicate snapshot",
                        who,
                        f"Two identical attribute updates dated "
                        f"{later.in_game_date:%d/%m/%y}.",
                    )
                )
    by_date = sorted(player.financial_history, key=lambda s: s.in_game_date)
    for previous, current in pairwise(by_date):
        findings += _financial_jump(who, previous, current)
    return findings


def _financial_jump(
    who: str, previous: FinancialSnapshot, current: FinancialSnapshot
) -> list[Finding]:
    """Report a big change between two financial entries, as the app would."""
    typed: Any = {
        "wage": current.wage,
        "market_value": current.market_value,
        "release_clause": current.release_clause or None,
    }
    return [
        Finding(
            "info", "financial change", who, f"{current.in_game_date:%d/%m/%y}: {t}"
        )
        for t in financial_entry_warnings(previous, typed)
    ]


def check_names(
    matches: list[Match], players: dict[int, Player], club: str
) -> list[Finding]:
    """Check team and player names for likely typos.

    Reports pairs of team names that are very similar, pairs of players with near
    names (a spelling variant or typo), and, as information, the teams that appear in
    only one match (a first-use typo has nothing similar to be caught against).

    Args:
        matches (list[Match]): The career's matches.
        players (dict[int, Player]): Players keyed by id.
        club (str): The career's club name.

    Returns:
        list[Finding]: Near-duplicate names and the single-match teams.
    """
    findings: list[Finding] = []
    teams = Counter(
        name
        for match in matches
        for name in (match.data.home_team_name, match.data.away_team_name)
        if name != club
    )
    reported: set[frozenset[str]] = set()
    for team in sorted(teams):
        for other in find_similar_names(team, [t for t in teams if t != team]):
            pair = frozenset((team, other))
            if pair not in reported:
                reported.add(pair)
                findings.append(
                    Finding(
                        "check",
                        "similar team names",
                        f"{team} / {other}",
                        "Very similar spellings; one may be a typo.",
                    )
                )
    once = sorted(team for team, count in teams.items() if count == 1)
    if once:
        findings.append(
            Finding(
                "info",
                "teams seen once",
                f"{len(once)} teams",
                "Appear in only one match, so a typo would not be caught: "
                + ", ".join(once)
                + ".",
            )
        )

    names = {player.id: player.name for player in players.values()}
    seen_pairs: set[frozenset[int]] = set()
    for player_id, name in sorted(names.items()):
        others = {pid: other for pid, other in names.items() if pid != player_id}
        for near in find_near_names(name, others.values()):
            for other_id, other_name in others.items():
                pair_ids = frozenset((player_id, other_id))
                if other_name == near and pair_ids not in seen_pairs:
                    seen_pairs.add(pair_ids)
                    findings.append(
                        Finding(
                            "check",
                            "similar player names",
                            f"{name.title()} / {other_name.title()}",
                            "Near-identical names; they may be the same player.",
                        )
                    )
    return findings


def audit_records(club: str, player_rows: object, match_rows: object) -> list[Finding]:
    """Audit a career from its decoded JSON records.

    Args:
        club (str): The career's club name.
        player_rows (object): The decoded `players.json`.
        match_rows (object): The decoded `matches.json`.

    Returns:
        list[Finding]: Every finding, unsorted.
    """
    players, findings = _validate_rows(player_rows, Player, "players.json")
    matches, match_findings = _validate_rows(match_rows, Match, "matches.json")
    findings += match_findings
    by_id = {player.id: player for player in players}
    findings += check_match_stats(matches, by_id, club)
    findings += check_match_list(matches)
    findings += check_players(by_id, matches)
    findings += check_names(matches, by_id, club)
    return findings


def audit_folder(folder: Path) -> tuple[str, int, int, list[Finding]]:
    """Read a career folder and audit it. Never writes.

    Args:
        folder (Path): A career folder holding `metadata.json`, `players.json` and
            `matches.json`.

    Returns:
        tuple: The club name, the number of player rows, the number of match rows,
        and the findings.

    Raises:
        FileNotFoundError: If one of the three files is missing.
        ValueError: If a file is not valid JSON.
    """
    loaded: dict[str, object] = {}
    for name in ("metadata", "players", "matches"):
        path = folder / f"{name}.json"
        if not path.is_file():
            raise FileNotFoundError(f"{path} is missing.")
        try:
            loaded[name] = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(f"{path} is not valid JSON: {error}") from error
    metadata = loaded["metadata"]
    club = str(metadata.get("club_name", "")) if isinstance(metadata, dict) else ""
    players = loaded["players"]
    matches = loaded["matches"]
    findings = audit_records(club, players, matches)
    return (
        club,
        len(players) if isinstance(players, list) else 0,
        len(matches) if isinstance(matches, list) else 0,
        findings,
    )


def format_report(
    folder: Path,
    club: str,
    player_count: int,
    match_count: int,
    findings: list[Finding],
    *,
    quiet: bool = False,
) -> str:
    """Format findings as a grouped, readable report.

    Args:
        folder (Path): The audited folder.
        club (str): The career's club name.
        player_count (int): Number of player rows.
        match_count (int): Number of match rows.
        findings (list[Finding]): The findings to show.
        quiet (bool): List only IMPOSSIBLE findings and the totals.

    Returns:
        str: The report text.
    """
    lines = [f"== {folder} ({club}): {player_count} players, {match_count} matches"]
    counts = Counter(finding.severity for finding in findings)
    for severity in _SEVERITY_ORDER:
        group = [f for f in findings if f.severity == severity]
        lines.append(f"{_SEVERITY_TITLES[severity]} ({len(group)})")
        if quiet and severity != "impossible":
            continue
        by_category: dict[str, list[Finding]] = {}
        for finding in group:
            by_category.setdefault(finding.category, []).append(finding)
        for category in sorted(by_category):
            lines.append(f"  {category}:")
            lines += [f"    {f.subject}: {f.message}" for f in by_category[category]]
    lines.append(
        f"Result: {counts['impossible']} impossible, {counts['check']} to check, "
        f"{counts['info']} for information."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Audit the career folders named on the command line.

    Args:
        argv (list[str] | None): Command-line arguments; defaults to `sys.argv`.

    Returns:
        int: 0 when nothing is impossible, 1 when something is, 2 on a bad folder.
    """
    parser = argparse.ArgumentParser(description="Audit career folders. Read-only.")
    parser.add_argument("folders", nargs="+", type=Path, help="Career folder(s).")
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="List only IMPOSSIBLE findings, with the totals.",
    )
    args = parser.parse_args(argv)

    exit_code = 0
    for folder in args.folders:
        try:
            club, players, matches, findings = audit_folder(folder)
        except (FileNotFoundError, ValueError) as error:
            print(f"ERROR: {error}")
            exit_code = max(exit_code, 2)
            continue
        print(format_report(folder, club, players, matches, findings, quiet=args.quiet))
        if any(f.severity == "impossible" for f in findings):
            exit_code = max(exit_code, 1)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
