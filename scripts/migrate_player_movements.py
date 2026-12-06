"""Migrate the live ``data/`` careers to the movement-history schema.

Overview
--------
Before ``Player.movement_history`` existed, club status was a bare ``sold`` /
``date_sold`` / ``loaned`` set of fields. The app already upgrades such players
in memory when it loads them (a ``signed`` event at the first attribute snapshot,
a ``sold`` event at ``date_sold``, an undated loan-out when ``loaned``), but
nothing on disk changes until the next save. This script rewrites the files
once, so the stored data matches the new structure (history only: the old
``sold`` / ``date_sold`` / ``loaned`` keys are no longer written) and says what
actually happened.

This is for the app's live ``data/`` folder only. The controlled ``datasets/``
copies are refreshed afterwards from the migrated ``data/`` folders with
``scripts/import_career.py --update`` (or ``scripts/refit_config.py --import``),
which is the one supported way to change them; this script refuses to touch
anything under ``datasets/``.

What it changes
---------------
1. **Lost loans are cleared.** Every player flagged ``loaned`` whose loan is not
   described below simply stops being on loan, as if it had not happened (the old
   system recorded no dates, so the loans cannot be reconstructed).
2. **Known loans are written in full** (see ``CAREER_PLANS``): a dated loan-out
   or loan-in with its length and wage percentage.
3. **Duplicate players are merged** (see ``CAREER_PLANS``): the duplicate's
   attribute snapshots move onto the real player and the duplicate is removed.
4. **Everyone else keeps their record exactly**, gaining only the derived
   ``movement_history`` (signed, and sold with the old ``date_sold``).

Careers with no entry in ``CAREER_PLANS`` only get 1 and 4.

Safety
------
- Dry run by default: nothing is written, the report shows every change.
- ``--apply`` needs ``--backup-dir``; each ``players.json`` is copied there first
  and an existing backup is never overwritten.
- Every output player is validated against ``Player``, and every field other than
  the club-status ones (and the merged player's histories) must come out equal to
  what was read; otherwise the career is skipped and nothing is written for it.
- Players that already have a ``movement_history`` are left untouched, so the
  script can be re-run safely.
- Matches are only read (to check no match refers to a merged-away duplicate and
  that loan dates agree with appearances).

Quick Start
-----------
Preview (writes nothing)::

        uv run python scripts/migrate_player_movements.py data/ipswich_3 data/arsenal_2

Apply, with a backup kept outside the repository::

        uv run python scripts/migrate_player_movements.py data/ipswich_3 --apply
                --backup-dir C:/path/to/backups

Flags
-----
careers
        One or more career folders under ``data/`` (each holding
        ``players.json`` and ``matches.json``), e.g. ``data/ipswich_3``.

--apply
        Write the migrated ``players.json`` files (requires ``--backup-dir``).

--backup-dir
        Where to copy the original ``players.json`` files before writing.
"""

from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.schemas import Player  # noqa: E402
from src.services.data.json_service import JsonService  # noqa: E402

DATASETS_DIR = (PROJECT_ROOT / "datasets").resolve()
WAGE_PERCENTAGE = 50
STATUS_KEYS = frozenset({"sold", "date_sold", "loaned", "movement_history"})
MERGED_KEYS = frozenset(
    {
        "positions",
        "attribute_history",
        "financial_history",
        "injury_history",
        "suspension_history",
    }
)


@dataclass(frozen=True)
class Loan:
    """A loan whose details are known, to be written into a player's history."""

    name: str
    direction: Literal["in", "out"]
    start: str  # dd/mm/yy
    length_seasons: float
    wage_percentage: int = WAGE_PERCENTAGE


@dataclass(frozen=True)
class CareerPlan:
    """Known loans and duplicate players for one career folder."""

    loans: tuple[Loan, ...] = ()
    # (player to keep, duplicate to merge into it and remove)
    merges: tuple[tuple[str, str], ...] = ()


# Dates are the nearest dates inside the stated transfer window that agree with
# each player's own records (appearances, first attribute snapshot). They do not
# change any end date: end dates depend only on the window and the length.
CAREER_PLANS: dict[str, CareerPlan] = {
    "ipswich_3": CareerPlan(
        loans=(
            Loan("Cieran Slicker", "out", "31/08/26", 2),
            Loan("Henry Gray", "out", "31/08/26", 2),
            # Last appearance 25/08/26, so the summer loan came after that.
            Loan("Finley Barbrook", "out", "31/08/26", 1),
            # Last appearance 29/12/26; absent from every match from 02/01/27.
            Loan("Nathan Matthews", "out", "01/01/27", 0.5),
            Loan("Claudio Echeverri", "in", "31/08/26", 1),
            Loan("Dario Essugo", "in", "31/01/27", 0.5),
        ),
        # "Finley Farbrook" was a typo of "Finley Barbrook" made during an
        # attribute update; the typo record also picked up the loan flag.
        merges=(("Finley Barbrook", "Finley Farbrook"),),
    ),
}


@dataclass
class CareerResult:
    """Outcome of migrating one career's players."""

    players: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    changed: bool = False


def _find(players: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    key = name.strip().lower()
    return next((p for p in players if p["name"].strip().lower() == key), None)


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


def _iso(date: str) -> str:
    return datetime.strptime(date, "%d/%m/%y").isoformat()


def _appearance_dates(matches: list[dict[str, Any]], player_id: int) -> list[str]:
    return sorted(
        m["data"]["in_game_date"][:10]
        for m in matches
        for perf in m["player_performances"]
        if perf["player_id"] == player_id
    )


def _merge_duplicate(
    players: list[dict[str, Any]],
    matches: list[dict[str, Any]],
    keep_name: str,
    drop_name: str,
    result: CareerResult,
) -> int | None:
    """Merge `drop_name` into `keep_name`; return the kept player's id if merged."""
    keep = _find(players, keep_name)
    drop = _find(players, drop_name)
    if drop is None:
        return None
    if keep is None:
        result.errors.append(f"Cannot merge '{drop_name}': '{keep_name}' not found.")
        return None
    if _appearance_dates(matches, drop["id"]):
        result.errors.append(f"'{drop_name}' has match appearances; not merging.")
        return None

    keep["positions"] += [p for p in drop["positions"] if p not in keep["positions"]]
    keep["attribute_history"] = sorted(
        keep["attribute_history"] + drop["attribute_history"],
        key=lambda s: (s["in_game_date"], s["datetime"]),
    )
    for history in ("financial_history", "injury_history", "suspension_history"):
        keep[history] = sorted(
            keep[history] + drop[history], key=lambda r: r["in_game_date"]
        )
    players.remove(drop)
    result.notes.append(
        f"Merged '{drop_name}' (id {drop['id']}) into '{keep_name}' (id {keep['id']}): "
        f"moved {len(drop['attribute_history'])} attribute snapshot(s), removed id "
        f"{drop['id']}."
    )
    return keep["id"]


def _apply_loan(
    raw: dict[str, Any],
    loan: Loan,
    matches: list[dict[str, Any]],
    result: CareerResult,
) -> None:
    if raw.get("sold"):
        result.errors.append(f"'{loan.name}' is sold; cannot add a loan.")
        return
    start_iso = _iso(loan.start)
    start_day = start_iso[:10]
    apps = _appearance_dates(matches, raw["id"])
    if loan.direction == "out" and apps and apps[-1] > start_day:
        result.errors.append(
            f"'{loan.name}' played on {apps[-1]}, after the loan-out date {start_day}."
        )
    if loan.direction == "in" and apps and apps[0] < start_day:
        result.errors.append(
            f"'{loan.name}' played on {apps[0]}, before the loan-in date {start_day}."
        )

    base = Player.model_validate(
        {**_without_finances(raw), "loaned": False, "movement_history": []}
    )
    history = [m.model_dump(mode="json") for m in base.movement_history]
    terms = {
        "length_seasons": loan.length_seasons,
        "wage_percentage": loan.wage_percentage,
    }
    movement: dict[str, Any] = {
        "kind": "loaned_out" if loan.direction == "out" else "loaned_in",
        "in_game_date": start_iso,
        "loan_terms": terms,
    }
    if loan.direction == "out":
        history.append(movement)
        raw["loaned"] = True
    else:
        # A loaned-in player never "signed": the loan is how they arrived.
        history = [movement]
        raw["loaned"] = False
    raw["movement_history"] = history


def _without_finances(raw: dict[str, Any]) -> dict[str, Any]:
    """Return `raw` minus its financial history, which this script never changes.

    Older files may still hold `contract_length`, which `Player` refuses; contracts
    are converted afterwards by ``scripts/migrate_contract_expiry.py``.
    """
    return {**raw, "financial_history": []}


def migrate_players(
    raw_players: list[dict[str, Any]],
    matches: list[dict[str, Any]],
    career_name: str,
) -> CareerResult:
    """Return the migrated players for one career, plus a report of the changes.

    Pure: reads nothing from disk and writes nothing. `raw_players` and `matches`
    are the parsed JSON lists. The input list is not modified.
    """
    result = CareerResult()
    originals = {p["id"]: copy.deepcopy(p) for p in raw_players}
    players = copy.deepcopy(raw_players)
    plan = CAREER_PLANS.get(career_name, CareerPlan())

    merged_ids: set[int] = set()
    for keep_name, drop_name in plan.merges:
        kept_id = _merge_duplicate(players, matches, keep_name, drop_name, result)
        if kept_id is not None:
            merged_ids.add(kept_id)

    _apply_plan(players, matches, plan, result)

    try:
        models = [Player.model_validate(_without_finances(p)) for p in players]
    except ValidationError as error:
        result.errors.append(f"Migrated players fail validation: {error}")
        return result

    dumped = [m.model_dump(mode="json") for m in models]
    # Contracts are migrated by scripts/migrate_contract_expiry.py, which knows the
    # career's first day; keep each player's financial history exactly as read.
    for new, raw in zip(dumped, players, strict=True):
        new["financial_history"] = raw["financial_history"]
    _check_nothing_else_changed(originals, dumped, merged_ids, result)

    result.players = dumped
    result.changed = dumped != raw_players
    result.notes.extend(_loan_report(models, plan))
    return result


def _apply_plan(
    players: list[dict[str, Any]],
    matches: list[dict[str, Any]],
    plan: CareerPlan,
    result: CareerResult,
) -> None:
    """Write the known loans and clear every other (lost) loan, in place."""
    planned = {loan.name.strip().lower(): loan for loan in plan.loans}
    cleared: list[str] = []
    for raw in players:
        if raw.get("movement_history"):
            continue
        loan = planned.get(raw["name"].strip().lower())
        if loan is not None:
            _apply_loan(raw, loan, matches, result)
        elif raw.get("loaned") and not raw.get("sold"):
            raw["loaned"] = False
            cleared.append(raw["name"])
    result.notes.extend(
        f"Loan for '{name}' skipped: not in this export."
        for name in planned
        if _find(players, name) is None
    )
    if cleared:
        result.notes.append(
            f"Cleared {len(cleared)} lost loan(s) (treated as never happened): "
            + ", ".join(cleared)
        )


def _check_nothing_else_changed(
    originals: dict[int, dict[str, Any]],
    dumped: list[dict[str, Any]],
    merged_ids: set[int],
    result: CareerResult,
) -> None:
    """Record an error for any field, other than club status, that changed."""
    for new in dumped:
        original = originals.get(new["id"])
        if original is None:
            continue
        ignore = STATUS_KEYS | (MERGED_KEYS if new["id"] in merged_ids else set())
        for key, value in original.items():
            if key not in ignore and not _contains(value, new.get(key)):
                result.errors.append(
                    f"Player '{new['name']}' field '{key}' changed unexpectedly."
                )


def _loan_report(models: list[Player], plan: CareerPlan) -> list[str]:
    """Describe each planned loan as it now reads, including its scheduled end."""
    lines = []
    for loan in plan.loans:
        player = next((m for m in models if m.name.lower() == loan.name.lower()), None)
        if player is None:
            continue
        end = player.scheduled_loan_end
        end_text = f"{end:%d/%m/%y}" if end else "none"
        lines.append(
            f"Loan {loan.direction}: {player.name} (id {player.id}) from {loan.start}, "
            f"{loan.length_seasons} season(s), {loan.wage_percentage}% -> status "
            f"{player.club_status}, scheduled end {end_text}"
        )
    return lines


def _migrate_folder(folder: Path, apply: bool, backup_dir: Path | None) -> bool:
    if DATASETS_DIR in folder.resolve().parents:
        print(
            f"ERROR: {folder} is under datasets/, which is managed by "
            "scripts/import_career.py. Migrate data/ and import from there."
        )
        return False
    players_path = folder / "players.json"
    matches_path = folder / "matches.json"
    for path in (players_path, matches_path):
        if not path.exists():
            print(f"ERROR: {path} not found.")
            return False

    raw_players = json.loads(players_path.read_text(encoding="utf-8"))
    matches = json.loads(matches_path.read_text(encoding="utf-8"))
    result = migrate_players(raw_players, matches, folder.name)

    print(f"\n=== {folder}")
    print(f"players read: {len(raw_players)}   players written: {len(result.players)}")
    for note in result.notes:
        print(f"  - {note}")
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
