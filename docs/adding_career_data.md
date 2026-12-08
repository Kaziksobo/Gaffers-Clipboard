# Adding career data and refitting the config

How to take new matches from a career (for example 20 more Ipswich matches) through to a refreshed rating
config. Everything runs from the repository root. Nothing here reads or writes the app's live `data/` folder:
you work from a **copy** of a career folder.

## What you need

A full export of the career folder, copied somewhere outside the repo, containing:

- `matches.json`: **all** matches, including the ones already in the repo (not only the new ones);
- `players.json`;
- `metadata.json` (its `folder_name` names the career, e.g. `ipswich_3`).

For an update, the matches already in `datasets/careers/<career>/` must be unchanged and come first. The import
checks this (ignoring stored `match_rating`, which is stripped anyway).

## Steps

### 0. Audit the export (optional but worth it)

```powershell
uv run python scripts/audit_career.py "C:\path\to\ipswich_3"
```

Read-only. Lists everything the app would question: stats that break a rule, players who were not at the club
or were injured when they played, goals that do not match the scoreline, duplicates, near-identical names and
more, grouped as IMPOSSIBLE, CHECK and INFO. It exits with 1 when anything is IMPOSSIBLE, so fix those in the
export before importing; CHECK items are worth a look against the game.

### 1. Dry-run the import (optional but cheap)

```powershell
uv run python scripts/import_career.py "C:\path\to\ipswich_3" --update --dry-run
```

Validates every file against the Pydantic models and the prefix rule above, and reports what would change.
Nothing is written.

### 2. Import and preview the refit

```powershell
uv run python scripts/refit_config.py --import "C:\path\to\ipswich_3"
```

- The **import is real**: it overwrites `datasets/careers/ipswich_3/*`, updates the match count in
  `datasets/careers.toml`, and strips stale stored ratings. `git diff` shows it.
- The **refit is a preview**: it fits every position on all matches of all careers into
  `workshop/calibration/candidates/latest/` and prints a report. `config/` is not touched.

### 3. Read the report

| Section | Look for |
|---|---|
| Fitted on | the career's range now ends at the new last match |
| Rows per position | wide midfielder, CAM and wing-back rows: from 85 rows a derived position starts blending in its own fit (and your philosophies in `fit.DIRECT_SPECS`) |
| Rare-event stats at the floor | stats still held at the std floor; the floor relaxes as events accumulate |
| Movement vs live config | weights, means (in live stds) and std ratios per section; large jumps deserve a look |
| Effect on ratings | mean and share of ratings that change, by career and position |

### 4. Promote

```powershell
uv run python scripts/refit_config.py --promote
```

Backs up the old config to `workshop/calibration/candidates/previous_<hash>/`, writes the new
`config/performance_weights.json`, `performance_means_stds.json` and `fit_manifest.json`, regenerates the golden
anchors (`tests/fixtures/golden/rating_anchors.json`, it prints how many changed) and writes a record to
`workshop/calibration/records/`.

Steps 2 to 5 in one command (import, promote, re-run the validation notebooks):

```powershell
uv run python scripts/refit_config.py --import "C:\path\to\ipswich_3" --promote --validate
```

### 5. Run the tests

```powershell
uv run pytest
```

Warnings to expect: sklearn's "covariance matrix is not full rank" (constant stats; harmless) and the OCR fixture
mismatch. Two warnings you should act on:

- "config is behind the datasets": a career has matches the config was not fitted on (promote, or run the refit).
- "validation notebook is stale": run step 6.

### 6. Refresh the validation notebooks

```powershell
uv run python scripts/run_validation.py          # about 8 to 10 minutes
uv run python scripts/run_validation.py --only 01 03   # or a subset
```

Each notebook starts with a header giving the config hash and data it ran on, and its narrative is computed from
the results, so nothing from the old config survives.

### 7. Commit

Suggested split:

1. the dataset files (`datasets/careers/<career>/*`, `datasets/careers.toml`);
2. the config (`config/*`, `tests/fixtures/golden/rating_anchors.json`, the new record in
   `workshop/calibration/records/`);
3. the refreshed notebooks in `workshop/validation/`.

## A player was merged or removed in the live data

`--update` normally rejects an export in which an existing player id has gone, because ids are meant to be
stable. If you deliberately removed a duplicate (merging it into the real player), name the id:

```powershell
uv run python scripts/refit_config.py --import "C:\path\to\ipswich_3" --allow-removed-ids 35
# or, without refitting:
uv run python scripts/import_career.py "C:\path\to\ipswich_3" --update --allow-removed-ids 35
```

A player being removed must have no performances in any match; any other missing player is still an error,
and so is naming an id that is still in the export. Repeating the import after the removal was applied is
harmless, so the same command can be re-run (for example to add `--promote`).

## Migrating the live `data/` folder to a new player schema

`scripts/migrate_player_movements.py` rewrites the app's live `data/` careers (dry run by default, backup
required to apply) and refuses anything under `datasets/`. Afterwards refresh the controlled datasets from the
migrated folders with `import_career.py --update` (players only for careers whose matches did not change).

`scripts/migrate_contract_expiry.py` does the same for contracts: it replaces each financial snapshot's old
whole-years `contract_length` with a `contract_expiry` date. The app no longer converts old files itself: it
refuses any `players.json` that still holds `contract_length`, so run the script on `data/` (dry run first)
before opening a career saved by an older version, and **before** importing an export into `datasets/`
(`import_career.py` rejects unmigrated players too). All the conversion rules live in the script alone. The
dry run prints a review list (day-one zeros, any player whose contract would get shorter) to check before
`--apply --backup-dir <folder>`. Players need a `movement_history`, so run `migrate_player_movements.py`
first on older files.

## A match was corrected in the live data

`--update` also rejects an export in which an existing match differs from the one in `datasets/`, because the
datasets copy is meant to be an unchanged prefix of the live data. If you deliberately fixed a match (for
example a mistyped possession total) name the ids:

```powershell
uv run python scripts/refit_config.py --import "C:\path\to\valencia_cf_1" --allow-changed-ids 68 71 110
# or, without refitting:
uv run python scripts/import_career.py "C:\path\to\valencia_cf_1" --update --allow-changed-ids 68 71 110
```

The corrected match replaces the old one and every changed value in it is printed, so check the list is what
you meant (stored ratings are ignored). Only the named matches may differ. Naming a match that did not change is
harmless, so the command can be re-run; naming an id that is not an existing match is an error. A correction
changes the data the config was fitted on, so refit afterwards.

## Rolling back

Copy `performance_weights.json`, `performance_means_stds.json` and `fit_manifest.json` from the
`previous_<hash>` backup over `config/` (or `git checkout` them), then:

```powershell
uv run python scripts/regen_rating_anchors.py
```

The dataset change is separate: `git checkout datasets/` undoes the import.

## A brand-new career

Leave out `--update`; the import detects a new `folder_name` and adds it with tags `ood` and `pool`
(override with `--tags`). Tags: `calibration` fits weights and anchors, `ood` is for out-of-distribution
checks, `pool` is eligible for the pooled fit. A career needs `pool` to be included in the refit.

## If the import fails

| Message | Meaning |
|---|---|
| a model validation error | the export doesn't match the app's schemas (wrong version or hand-edited) |
| existing matches differ | the first N matches of the export aren't the ones already in the repo; check you exported the same save |
| career exists | you left out `--update` (`refit_config.py --import` adds it for you) |

## Reference

| Script | Does |
|---|---|
| `scripts/import_career.py` | validate and import or update a career in `datasets/` |
| `scripts/migrate_contract_expiry.py` | convert a live `data/` career's contracts to expiry dates |
| `scripts/refit_config.py` | import (optional), refit, report, promote |
| `scripts/regen_rating_anchors.py` | regenerate the golden anchors from the live config |
| `scripts/run_validation.py` | execute the validation notebooks |

More on how the fit works: `workshop/README.md`.
