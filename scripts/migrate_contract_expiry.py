"""Migrate the live ``data/`` careers from ``contract_length`` to ``contract_expiry``.

Overview
--------
Financial snapshots used to store the contract as whole years, truncated (2y 9m was
stored as 2). They now store the date the contract ends on (30 June, or 31 December
for a six-month summer loan in), from which years and months left are derived for
any date. This script rewrites ``players.json`` once, so the files hold the new
field, and prints a review list a human should check first.

The app itself no longer converts: it refuses files that still hold
``contract_length``, so run this before opening a career saved with an older
version. All the legacy conversion logic lives here, and nowhere else.

This is for the app's live ``data/`` folder only. The controlled ``datasets/``
copies are refreshed afterwards from the migrated ``data/`` folders with
``scripts/import_career.py --update``; this script refuses to touch anything under
``datasets/``.

How each snapshot is converted
------------------------------
1. **On loan in:** the player's contract was the loan, so the expiry is the loan's
   (30 June, or 31 December for a six-month loan), provided the stored whole years
   agree with it.
2. **First day of the career:** on day one the game showed whole years (``3y 0m``),
   so the expiry is 30 June that many years after the season began. Not used when
   that date has already passed (a day-one ``0``), which is read as step 3.
3. **Otherwise:** the game truncated, so the expiry is the 30 June within one year
   after the stored years: unique, so exact.

Review list
-----------
The report prints what a human should look at before ``--apply``:

- day-one zeros (``0`` on the first day, which the day-one reading cannot explain);
- snapshots whose expiry is earlier than the same player's previous snapshot (a
  contract does not get shorter on its own), which points at a wrong value.

Safety
------
- Dry run by default: nothing is written, the report shows every change.
- ``--apply`` needs ``--backup-dir``; each ``players.json`` is copied there first
  and an existing backup is never overwritten.
- Every output player is validated against ``Player``, and every field other than
  the snapshots' contract must come out equal to what was read; otherwise the
  career is skipped and nothing is written for it.
- Players whose snapshots already use ``contract_expiry`` are left as they are, so
  the script can be re-run safely.
- Players must already have a ``movement_history`` (run
  ``scripts/migrate_player_movements.py`` first for older files).

Quick Start
-----------
Preview (writes nothing)::

        uv run python scripts/migrate_contract_expiry.py data/ipswich_3 data/arsenal_2

Apply, with a backup kept outside the repository::

        uv run python scripts/migrate_contract_expiry.py data/ipswich_3 --apply
                --backup-dir C:/path/to/backups

Flags
-----
careers
        One or more career folders under ``data/`` (each holding ``players.json``
        and ``metadata.json``), e.g. ``data/ipswich_3``.

--apply
        Write the migrated ``players.json`` files (requires ``--backup-dir``).

--backup-dir
        Where to copy the original ``players.json`` files before writing.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.schemas import (  # noqa: E402
    Player,
    PlayerMovement,
    replay_movements,
)
from src.services.data.json_service import JsonService  # noqa: E402
from src.utils import (  # noqa: E402
    add_months,
    contract_remaining_months,
    loan_in_contract_expiry,
    parse_in_game_date_string,
)

DATASETS_DIR = (PROJECT_ROOT / "datasets").resolve()
CONTRACT_KEYS = frozenset({"contract_length", "contract_expiry"})


@dataclass(frozen=True)
class LegacyContractConversion:
    """An old whole-years contract turned into an expiry date.

    `rule` says how: "loan" (the expiry of the loan the player was on),
    "career_start" (first-day-of-career reading) or "truncation" (the 30 June the
    truncated years point at).
    """

    expiry: datetime
    rule: Literal["loan", "career_start", "truncation"]


def career_start_date(starting_season: str) -> datetime | None:
    """Return 1 July of a career's first season, from a `26/27`-style season.

    Returns None when the text is not in that form.
    """
    match = re.fullmatch(r"(\d{2})/(\d{2})", starting_season.strip())
    if match is None:
        return None
    return datetime(2000 + int(match.group(1)), 7, 1)


def _june_30_between(low: datetime, high: datetime) -> datetime:
    """Return the 30 June with `low <= d < high` (unique for a one-year window)."""
    return next(
        candidate
        for year in range(low.year, high.year + 1)
        if low <= (candidate := datetime(year, 6, 30)) < high
    )


def legacy_contract_expiry(
    years: int,
    on_date: datetime,
    *,
    career_start: datetime | None = None,
    loan_expiry: datetime | None = None,
) -> LegacyContractConversion:
    """Convert an old whole-years `contract_length` to an expiry date.

    Rules, first match wins:

    1. The player was on loan in and the whole years agree with the loan's expiry:
       use the loan's expiry.
    2. The snapshot is from the first day of the career and reads as whole years
       (`3y 0m`): the 30 June that many years after the season began. Not used
       when that date has already passed (a day-one `0`).
    3. Otherwise the game truncated: the 30 June within `years` to `years + 1`
       years after `on_date`.

    Args:
        years (int): The stored whole years.
        on_date (datetime): The snapshot's in-game date.
        career_start (datetime | None): First day of the career, when known.
        loan_expiry (datetime | None): Expiry of the loan the player was on in at
            `on_date`, if any.
    """
    if (
        loan_expiry is not None
        and contract_remaining_months(loan_expiry, on_date) // 12 == years
    ):
        return LegacyContractConversion(loan_expiry, "loan")
    if career_start is not None and on_date == career_start:
        first_day_reading = datetime(on_date.year + years, 6, 30)
        if first_day_reading >= on_date:
            return LegacyContractConversion(first_day_reading, "career_start")
    low = add_months(on_date, 12 * years)
    high = add_months(on_date, 12 * (years + 1))
    return LegacyContractConversion(_june_30_between(low, high), "truncation")


def _loan_in_expiry_at(
    movements: list[PlayerMovement], on_date: datetime
) -> datetime | None:
    """Expiry of the loan-in the player was on at `on_date`, or None.

    A loan that ended or was bought on `on_date` itself still counts, because a
    snapshot taken that day may describe the loan contract just before it ended.
    """
    seen = [
        move
        for move in movements
        if move.in_game_date is None
        or move.in_game_date < on_date
        or (move.kind == "loaned_in" and move.in_game_date <= on_date)
    ]
    loan = replay_movements(seen).open_loan
    if (
        loan is None
        or loan.kind != "loaned_in"
        or loan.loan_terms is None
        or loan.in_game_date is None
    ):
        return None
    return loan_in_contract_expiry(loan.in_game_date, loan.loan_terms.length_seasons)


def _whole_years(value: object) -> int | None:
    """Read a stored `contract_length` (an int, or text like `1,0`) as an int."""
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
        return int(cleaned) if cleaned else None
    return None


def _upgrade_snapshot(
    snapshot: dict[str, Any],
    movements: list[PlayerMovement],
    career_start: datetime | None,
) -> tuple[dict[str, Any], LegacyContractConversion | None]:
    """Replace one raw snapshot's `contract_length`; returns (snapshot, how)."""
    if "contract_length" not in snapshot:
        return snapshot, None
    rest = {key: value for key, value in snapshot.items() if key != "contract_length"}
    raw_date = snapshot.get("in_game_date")
    on_date = (
        parse_in_game_date_string(raw_date) if isinstance(raw_date, str) else raw_date
    )
    years = _whole_years(snapshot["contract_length"])
    if isinstance(on_date, datetime):
        on_date = on_date.replace(hour=0, minute=0, second=0, microsecond=0)
    if (
        years is None
        or not isinstance(on_date, datetime)
        or snapshot.get("contract_expiry") is not None
    ):
        return rest, None
    conversion = legacy_contract_expiry(
        years,
        on_date,
        career_start=career_start,
        loan_expiry=_loan_in_expiry_at(movements, on_date),
    )
    return {**rest, "contract_expiry": conversion.expiry.isoformat()}, conversion


def upgrade_legacy_contracts(
    data: dict[str, Any], career_start: datetime | None = None
) -> tuple[dict[str, Any], list[LegacyContractConversion | None]]:
    """Replace legacy `contract_length` values in a raw player with expiry dates.

    Works on the raw player dict (`movement_history` must already be in place). A
    snapshot that already has `contract_expiry` is left alone.

    Returns:
        tuple: A copy of `data` and, for each financial snapshot, how its contract
            was converted (None where nothing was converted).
    """
    history = data.get("financial_history") or []
    if not any("contract_length" in snapshot for snapshot in history):
        return data, [None] * len(history)
    movements = [
        PlayerMovement.model_validate(move) for move in data.get("movement_history", [])
    ]
    pairs = [
        _upgrade_snapshot(snapshot, movements, career_start) for snapshot in history
    ]
    upgraded = {**data, "financial_history": [snapshot for snapshot, _ in pairs]}
    return upgraded, [conversion for _, conversion in pairs]


@dataclass
class CareerResult:
    """Outcome of migrating one career's players."""

    players: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    review: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    changed: bool = False


def _contains(original: object, new: object) -> bool:
    """Return whether `new` holds everything in `original` (extra keys allowed)."""
    if isinstance(original, dict):
        return isinstance(new, dict) and all(
            k in new and _contains(v, new[k]) for k, v in original.items()
        )
    if isinstance(original, list):
        return (
            isinstance(new, list)
            and len(original) == len(new)
            and all(_contains(a, b) for a, b in zip(original, new, strict=True))
        )
    return original == new


def _same_except_contract(original: object, new: object) -> bool:
    """Whether `new` keeps everything in `original` apart from the contract keys."""
    if not isinstance(original, dict):
        return original == new
    kept = {k: v for k, v in original.items() if k not in CONTRACT_KEYS}
    return _contains(kept, new)


def _check_nothing_else_changed(
    originals: dict[int, dict[str, Any]],
    dumped: list[dict[str, Any]],
    result: CareerResult,
) -> None:
    """Record an error for any field other than the snapshots' contract that moved."""
    for new in dumped:
        original = originals[new["id"]]
        for key, value in original.items():
            if key == "financial_history":
                old_history, new_history = value, new.get(key, [])
                if len(old_history) != len(new_history) or not all(
                    _same_except_contract(a, b)
                    for a, b in zip(old_history, new_history, strict=True)
                ):
                    result.errors.append(
                        f"Player '{new['name']}' financial history changed "
                        "beyond the contract."
                    )
            elif not _contains(value, new.get(key)):
                result.errors.append(
                    f"Player '{new['name']}' field '{key}' changed unexpectedly."
                )


def _review_lines(
    raw: dict[str, Any],
    conversions: list[LegacyContractConversion | None],
    career_start: datetime | None,
    result: CareerResult,
    counts: dict[str, int],
) -> None:
    """Add this player's review-list entries and tally the rules used."""
    history = raw["financial_history"]
    previous: tuple[datetime, str] | None = None
    ordered = sorted(
        (i for i, conversion in enumerate(conversions) if conversion is not None),
        key=lambda i: history[i]["in_game_date"],
    )
    for i in ordered:
        conversion = conversions[i]
        if conversion is None:
            continue
        snapshot = history[i]
        when = snapshot["in_game_date"][:10]
        years = snapshot["contract_length"]
        counts[conversion.rule] += 1
        if (
            career_start is not None
            and parse_in_game_date_string(snapshot["in_game_date"]) == career_start
            and years == 0
        ):
            result.review.append(
                f"{raw['name']}: {when} stored 0 on day one -> read as "
                f"{conversion.expiry:%d/%m/%Y} (the day-one reading can't explain 0)"
            )
        if previous is not None and conversion.expiry < previous[0]:
            result.review.append(
                f"{raw['name']}: {when} stored {years} -> "
                f"{conversion.expiry:%d/%m/%Y}, earlier than {previous[0]:%d/%m/%Y} "
                f"from {previous[1]}"
            )
        previous = (conversion.expiry, when)


def migrate_players(
    raw_players: list[dict[str, Any]], career_start: datetime | None
) -> CareerResult:
    """Return the migrated players for one career, plus the review report.

    Pure: reads nothing from disk and writes nothing. `raw_players` is the parsed
    ``players.json``; it is not modified.
    """
    result = CareerResult()
    originals = {p["id"]: p for p in raw_players}
    counts = {"loan": 0, "career_start": 0, "truncation": 0}

    for raw in raw_players:
        if not raw.get("movement_history") and ("sold" in raw or "loaned" in raw):
            result.errors.append(
                f"Player '{raw['name']}' has no movement_history; run "
                "scripts/migrate_player_movements.py first."
            )
    if result.errors:
        return result

    upgraded: list[dict[str, Any]] = []
    try:
        for raw in raw_players:
            new, conversions = upgrade_legacy_contracts(raw, career_start)
            upgraded.append(new)
            _review_lines(raw, conversions, career_start, result, counts)
        models = [Player.model_validate(p) for p in upgraded]
    except ValueError as error:
        result.errors.append(f"Migrated players fail validation: {error}")
        return result

    dumped = [m.model_dump(mode="json") for m in models]
    _check_nothing_else_changed(originals, dumped, result)

    converted = sum(counts.values())
    result.notes.append(
        f"Converted {converted} snapshot(s): {counts['loan']} from a loan, "
        f"{counts['career_start']} read as the career's first day, "
        f"{counts['truncation']} by truncation."
    )
    result.players = dumped
    result.changed = converted > 0 or any(
        "contract_length" in snapshot
        for raw in raw_players
        for snapshot in raw.get("financial_history", [])
    )
    return result


def _check_folder(folder: Path) -> bool:
    """Whether `folder` is a career folder this script may migrate."""
    if DATASETS_DIR in folder.resolve().parents:
        print(
            f"ERROR: {folder} is under datasets/, which is managed by "
            "scripts/import_career.py. Migrate data/ and import from there."
        )
        return False
    for path in (folder / "players.json", folder / "metadata.json"):
        if not path.exists():
            print(f"ERROR: {path} not found.")
            return False
    return True


def _migrate_folder(folder: Path, apply: bool, backup_dir: Path | None) -> bool:
    if not _check_folder(folder):
        return False
    players_path = folder / "players.json"
    raw_players = json.loads(players_path.read_text(encoding="utf-8"))
    metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    career_start = career_start_date(str(metadata.get("starting_season", "")))
    result = migrate_players(raw_players, career_start)

    start_text = f"{career_start:%d/%m/%Y}" if career_start else "unknown"
    print(f"\n=== {folder}  (career started {start_text})")
    print(f"players read: {len(raw_players)}   players written: {len(result.players)}")
    for note in result.notes:
        print(f"  - {note}")
    if result.review:
        print("  Review before applying:")
        for line in result.review:
            print(f"    * {line}")
    if result.errors:
        for error in result.errors:
            print(f"  ERROR: {error}")
        print("  Skipped: nothing written for this career.")
        return False
    if not result.changed:
        print("  Already migrated; nothing to do.")
        return True
    if not apply:
        print("  (dry run: nothing written)")
        return True

    return _write_with_backup(folder, result.players, backup_dir)


def _write_with_backup(
    folder: Path, players: list[dict[str, Any]], backup_dir: Path | None
) -> bool:
    """Copy the original players.json aside, then write the migrated players."""
    if backup_dir is None:
        print("  ERROR: --backup-dir is required to apply.")
        return False
    players_path = folder / "players.json"
    backup_path = backup_dir / f"{folder.parent.name}_{folder.name}" / "players.json"
    if backup_path.exists():
        print(f"  ERROR: backup {backup_path} already exists; refusing to overwrite.")
        return False
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(players_path, backup_path)
    JsonService().save_json_atomic_or_raise(players_path, players)
    print(f"  Backed up to {backup_path}\n  Wrote {players_path}")
    return True


def main() -> int:
    """Run the migration over the given career folders."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("careers", nargs="+", type=Path, help="career folders")
    parser.add_argument("--apply", action="store_true", help="write the changes")
    parser.add_argument("--backup-dir", type=Path, help="where to back up originals")
    args = parser.parse_args()

    if args.apply and args.backup_dir is None:
        print("ERROR: --apply requires --backup-dir.")
        return 2

    ok = all(
        [
            _migrate_folder(folder, args.apply, args.backup_dir)
            for folder in args.careers
        ]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
