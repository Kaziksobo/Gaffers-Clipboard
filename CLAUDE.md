# Gaffer's Clipboard — Project Context for Claude Code

## What This Project Is

Gaffer's Clipboard is a desktop companion app for EA FC / FIFA Career Mode. It uses a custom OpenCV KNN-based OCR engine to extract match and player statistics directly from game screenshots, storing them in a strictly validated, JSON-backed local database. The end goal (Phase 9) is a distributable standalone `.exe` for non-technical gamers.

**Current status: Phase 8 — Analytics Engine & Squad Hub.** The core data capture, validation, persistence, and UI are complete. The focus now is building analytics features on top of the accumulated data.

---

## Architecture: Three-Controller MVC with Interface-Driven Design

This is a **strict MVC application** built around three controllers, each owning a distinct domain. The separation is non-negotiable and must be maintained in all new code.

```
Views (src/views/)
    ↓ only interact with
App (src/app.py)                    ← sole view interactor, sole orchestrator
    ├─ delegates persistence to
    │   DataManager (src/data_manager.py)
    │       └─ delegates to Data Services (src/services/data/)
    │              CareerService · JSONService · MatchService · PlayerService
    ├─ delegates analytics to
    │   AnalyticsEngine (src/analytics_engine.py)
    │       └─ delegates to Analytics Services (src/services/analytics/)
    │              MatchRatingsService · [future services]
    └─ delegates app logic to App Services (src/services/app/)
           BufferService · CareerService · FinancialsService
           MatchService · OCRService · PlayerService · ScreenshotService
```

### Controller Ownership Rules

**`src/app.py`** is the sole orchestrator and the only class views may call.
- Owns a `DataManager` instance (`self._data_manager`) — never accessed directly by services or views
- Owns an `AnalyticsEngine` instance (`self._analytics_engine`) — never accessed directly by services or views
- Owns seven App Services that handle business logic; many `app.py` public methods are intentional thin wrappers around these
- `App.PROJECT_ROOT = Path(__file__).parent.parent` is the canonical project root

**`src/data_manager.py`** is the sole disk I/O layer.
- All JSON reads and writes of career data go through DataManager — no exceptions (the only carve-out is `AnalyticsEngine` reading static `config/` files; see golden rule 2)
- Delegates its internals to four Data Services in `src/services/data/`
- Data Services may only be called by DataManager, not by App Services or app.py directly

**`src/analytics_engine.py`** is the sole analytics orchestrator.
- Lazy-loads static config from `config/` on first use via a shared `_load_config()` helper (one JSON file per service; currently `performance_weights.json` and `performance_means_stds.json`)
- Delegates to Analytics Services in `src/services/analytics/`
- Analytics Services may only be called by AnalyticsEngine, not by app.py or DataManager directly
- Services so far: `MatchRatingsService`, `FormScoresService`, `ReliableRatingService`. New analytics features add new services here.

### The Five Golden Rules

1. **Views only call `app.py`.** `src/views/` contains pure CustomTkinter UI. No business logic, no data manipulation, no service calls of any kind. Views receive data from the controller and emit user actions to it. Preliminary UI-layer validation (e.g. disabling a button when a field is empty) is acceptable.

2. **Only DataManager reads and writes disk.** No service, view, utility, or controller may open a file directly except DataManager. If new analytics features need to persist data, that goes through DataManager. **One exception:** static, read-only files in `config/` (weights, centroids, coefficients) are loaded by `AnalyticsEngine` through its shared `_load_config()` helper. Nothing else reads or writes disk outside DataManager.

3. **Only AnalyticsEngine calls Analytics Services.** `app.py` calls `analytics_engine.calculate_match_rating()` etc. It never imports or instantiates `MatchRatingsService` directly.

4. **Data Services are internal to DataManager.** App Services and app.py never call `src/services/data/` directly.

5. **Contracts define boundaries.** `src/contracts/` contains Protocol and TypedDict definitions for all cross-layer interactions. When adding a new payload shape between layers, it goes in contracts, not inline.

---

## Public Interfaces

### `App` (`src/app.py`) — what views call

**UI navigation:**
- `show_frame(page_class)` — navigate to a registered frame
- `get_frame_class(name)` — look up a frame class by string name
- `get_sidebar_collapse_state(sidebar_id)` / `set_sidebar_collapse_state(sidebar_id, collapsed)`
- `has_unsaved_work()` → `bool`
- `clear_session_buffers()`

**Career management:**
- `get_all_career_names()` → `list[str]`
- `save_new_career(...)` — create and persist a new career
- `activate_career(career_name)` — load an existing career into session
- `get_current_career_details()` → `CareerMetadata | None`
- `update_career_metadata(updates: CareerMetadataUpdate)`
- `add_competition(competition)` / `remove_competition(competition)`

**Player management:**
- `get_all_player_choices(...)` → `list[PlayerChoice]` — active players as `{id, label}`; the label is the name; when several listed players share a name it becomes `Name (POS)`, `Name (age)` for those who also share a position, then `Name (Nationality)`, then just the name (the id is never shown)
- `find_identical_player(name, position, age, nationality)` → `PlayerNameMatch | None` — an existing player (current or departed) matching on all four; a "different player" who duplicates one is refused, in the add forms and again in `add_or_update_player`
- `find_players_named(name)` → `list[PlayerNameMatch]` — existing players, current or departed, with that name (drives the add-player "already exists" prompt)
- `describe_matching_career(club_name, starting_season)` → `str | None` — an existing career with the same club (ignoring case, accents, FC/CF) and starting season, so the create-career form can ask before making a duplicate
- `find_similar_players(name)` → `list[PlayerNameMatch]` — existing players (departed included) whose names nearly match a typed name (an accent or spelling variant, or a typo); the add-player forms ask whether it is the same player when nobody has exactly that name
- `get_load_problems()` → `list[str]` — sentences describing saved data of the active career that could not be read (shown by `BaseViewFrame.report_load_problems` after a career is chosen)
- `get_player_bio(player_id)` → `PlayerBioDict | None`
- `process_player_attributes(...)` — OCR + prefill attributes
- `buffer_player_attributes(...)` — stage attributes for save
- `buffer_player_id(player_id)` — stage which existing player the attributes are for (`None` = a new player)
- `save_player()` → `PlayerChoice` — persist buffered player, returning the saved player's id and name
- `save_financial_data(player_id, financial_data: FinancialEntryPayload, in_game_date)` — persist a financial snapshot; the contract arrives as the text typed (`contract_left`, e.g. `2y 9m`) and is resolved to an expiry date here (raises `ContractEntryError` if invalid); blank fields are filled from the player's last snapshot here too (raises `IncompleteDataError` if a required one has nothing to carry)
- `get_contract_entry_state(player_id, contract_left, in_game_date)` → `ContractEntryState` — what the Add Financials form shows for the contract: a preview (`Expires 30 Jun 2029 (2y 9m left)`), the reason an entry was rejected, or, for a player loaned in, a locked read-only line (the contract is the loan, so nothing is typed)
- `get_financial_carry_forward(player_id, financial_data: FinancialEntryPayload, in_game_date)` → `FinancialCarryForward` — every field of a financial entry may be left blank; for a player with an earlier snapshot on or before the date, a blank field (wage, market value, release clause, sell-on clause, contract) takes that snapshot's value and this lists them (display values) so the form can warn before saving, while `missing` names required fields (wage, market value) that are blank with nothing to carry. A typed `0` is a value. A blank contract carries the previous *expiry* unless it has ended by the date (then it is rejected); a first entry keeps the old behaviour
- `add_injury_record(...)` — persist injury record
- `loan_out_player(player_id, in_game_date, length_seasons, wage_percentage)` / `return_loan_player(player_id, in_game_date)` / `sell_player(player_id, in_game_date)` / `retire_player(player_id, in_game_date)`
- `end_loan_in_player(player_id, in_game_date)` / `buy_loaned_player(player_id, in_game_date)` — end a loan *into* the club, or buy a loaned-in player permanently
- `buffer_player_signing(signing)` — stage a confirmed re-signing or loan-in (length in seasons + wage %) for the buffered player
- `get_player_club_status(player_id)` → `PlayerClubStatus | None` — owned / loaned_out / loaned_in / sold / retired / loan_in_ended, with the scheduled loan end and departure date; drives the Sell/Loan page buttons and the re-sign confirmation
- `check_early_loan_end(player_id, in_game_date)` → `datetime | None` — the scheduled loan end if the given date is before it (for the early-end warning)
- `player_has_financial_data(player_id)` → `bool` — whether the player has any financial snapshot; the add-player forms use it to offer adding financials after a save
- `queue_financial_player(player_id)` / `consume_queued_financial_player()` → `int | None` — carry a player id to `AddFinancialFrame` so it opens with that player selected (consuming clears the queue)
- `get_injury_return_preview(in_game_date, time_out, unit)` → `str` — `Back around dd/mm/yy` for the injury form's live preview; `get_injury_played_through_warning(player_id, in_game_date, time_out, unit)` → `str | None` — set when the player has a saved match before 60% of the stated time out (the date or length was probably typed wrongly); `get_last_appearance_date(player_id)` → `datetime | None` — a sale, retirement or loan dated before it gets a soft warning
- `get_financial_entry_warnings(player_id, financial_data, in_game_date)` → `list[str]` — typed wage or market value more than 5x above or below the player's last entry, or a release clause below the market value (soft warnings; blank fields are not compared)
- `describe_repeated_attribute_snapshot()` → `str | None` — text such as `Name on dd/mm/yy` when the buffered attributes and date are identical to the player's latest update (the same screen saved twice); `None` otherwise or for a new player

**Match workflow:**
- `process_match_stats()` — OCR the match overview screen
- `buffer_match_overview(overview_data)` — stage match overview
- `process_player_stats(is_goalkeeper)` — OCR a player performance screen
- `buffer_player_performance(...)` — stage a player performance
- `get_buffered_player_performances()` → buffer contents
- `remove_player_from_buffer(player_id)`
- `get_live_match_rating(...)` → `float | None` — calculate rating without saving
- `get_match_review_context()` — retrieve staged match for review
- `submit_match_corrections(...)` — apply user edits from review frame
- `cancel_match_review()`
- `save_buffered_match(force_save)` — validate and persist the staged match. Raises `DataDiscrepancyError` carrying `discrepancies` (team totals that differ from the players' sums), `anomalies` (unusual but possible: an own goal, a goalkeeper total that differs from the opponent's score, assists above the club's goals, a possible duplicate match) and `impossible` (players scoring more than the club, a player with more goals than shots, or a player who was not at the club on the match date, which also fills `unavailable` so the player can be removed from the match). `one_time_keys` name injury warnings that are asked about once per app session: a player who plays before 60% of a recorded injury's stated time out. `force_save=True` skips the first two kinds but **never** the impossible ones
- `get_latest_match_in_game_date()` → `datetime | None`
- `get_squad_form()` → `dict[int, PlayerForm]` — current form for every player, keyed by player id
- `get_player_form(player_id)` → `PlayerForm | None`

### `DataManager` (`src/data_manager.py`) — what app.py calls

**Career:**
- `create_new_career(...)` → `CareerCreationArtifacts`. Reads `careers_details.json` strictly (a damaged registry stops creation instead of reading as empty and being overwritten) and registers the career last, after its own files exist
- `get_all_career_names()` → `list[str]`
- `get_career_details(career_name)` → `CareerMetadata | None`
- `load_career(career_name)` → `bool`
- `get_current_career_metadata()` → `CareerMetadata | None`
- `update_career_metadata(updates)` / `add_competition(...)` / `remove_competition(...)`

**Players:**
- `find_player_by_id(player_id)` → `Player | None`; `find_players_by_name(name)` → `list[Player]` (names are not unique)
- `is_repeat_attribute_snapshot(player_id, player_ui_data, position, in_game_date, is_gk)` → `bool` — builds, without saving, the snapshot a save would create and compares it with the player's latest (entry time ignored)
- `add_or_update_player(..., player_id=None)` → `int` — upsert a player record: `None` always creates a new player (even if the name is taken), an id updates or re-signs that player; returns the saved id
- `add_financial_data(player_id, financial_data: FinancialDataPayload, in_game_date)` / `add_injury_record(...)` — the financial payload carries the resolved `contract_expiry` date (or None)
- `sell_player(...)` / `retire_player(...)` / `loan_out_player(...)` / `return_loan_player(...)` / `end_loan_in_player(...)` / `buy_loaned_player(...)` — each appends a dated `PlayerMovement`. Every dated write (`add_or_update_player`, `add_financial_data`, `add_injury_record`, `add_suspension_record`, `add_match`, and the transfer methods) first ends any loan whose scheduled end is on or before that write's date, skipping the player(s) the write is about
- `refresh_players()` — reload players from disk into memory cache. Rows that fail validation are left out of the cache (never deleted from disk) and described in `load_problems` (a property, also refreshed by `refresh_matches` and `load_career`)
- Every write is atomic and raises on failure (`JsonService.save_json_atomic_or_raise`; the old non-atomic `save_json` that logged and carried on is gone). The first write of a file in each session copies it to `<name>.bak`, so the state before the session's changes can be restored by hand; `data/` is gitignored, so these backups are not in git

**Matches:**
- `add_match(...)` — validate and persist a complete match record. Unknown player ids are refused before anything is written (loans are only settled afterwards)
- `find_matching_career(club_name, starting_season)` → `CareerMetadata | None` — used by the duplicate-career warning
- `get_player_appearance_dates(player_id)` → `list[datetime]` — dates of every saved match the player appeared in
- `find_matching_match(in_game_date, home, away, home_score, away_score)` → `Match | None` — a saved match with the same date, teams (normalized) and score, for the duplicate warning
- `get_latest_match_in_game_date()` → `datetime | None`
- `get_player_rating_histories(player_ids)` → `list[PlayerRatingHistory]` — rated appearances per player, for form scoring and reliable ratings
- `refresh_matches()` — reload matches from disk into memory cache

### `AnalyticsEngine` (`src/analytics_engine.py`) — what app.py calls

- `calculate_match_rating(performance, match_overview, half_length, team_name)` → `float | None`
  - Routes to `MatchRatingsService.calculate_gk_rating()` or `.calculate_outfield_rating()` based on `performance_type`
  - Lazy-loads config on first call; caches the service instance
  - Returns `None` if config is unavailable or player minutes are insufficient
- `calculate_form_scores(histories)` → `list[PlayerForm]`
  - Pure and config-free; lazily creates `FormScoresService` and preserves input order
- `calculate_reliable_ratings(histories)` → `dict[int, ReliableRating]`
  - Pure and config-free; lazily creates `ReliableRatingService`; keyed by player ID, with players who have no rated appearances omitted (use `.get()`). Internal only: `app.py` has no passthrough until a consumer exists

---

## Tech Stack

**Runtime (ship these):**
- Python 3.13+
- `customtkinter` — UI framework. Never suggest PyQt, standard Tkinter, or web-based alternatives.
- `opencv-python` (cv2) — OCR and image processing
- `pillow`, `pyautogui` — screenshot capture and image handling
- `numpy` — math and array operations
- `pydantic` v2 — strict data validation everywhere

**Package manager: `uv`.** Never use `pip` directly. All installs go through `uv add` (runtime) or `uv add --dev` (dev-only). Run scripts with `uv run`.

**Dev-only (never import in production `src/` code):**
- `jupyter`, `pandas`, `matplotlib`, `seaborn`, `scikit-learn`, `scipy`, `statsmodels` — data science and notebooks, used in `workshop/` only
- `pytest`, `pytest-cov`, `pytest-mock` — testing
- `ruff` — linting and formatting
- `ty` — static type analysis

**Critical constraint for Phase 8/9:** The analytics engine must stay lightweight. Use `numpy` and pure Python math in `src/`. Heavy libraries (`scikit-learn`, `pandas`) are dev-only and must never be imported in production code — the final executable must stay small. If an algorithm needs heavy computation, do it offline in `workshop/` notebooks and store the output (e.g. trained weights as JSON).

---

## Code Quality Standards

All code must pass `ruff` and `ty` before merging. Run them with:
```bash
uv run ruff check .
uv run ruff format .
uv run ty check
```

### Ruff rules enforced
The full rule set is in `pyproject.toml`. Key families:
- **D** — PEP 257 docstrings required on all public functions, classes, and modules
- **ANN** — type annotations required on all function signatures
- **N** — PEP 8 naming (snake_case functions/variables, PascalCase classes)
- **T20** — no `print()` statements in `src/` — use `logging` instead
- **B** — no bug-prone patterns (mutable defaults, etc.)
- **S** — security checks
- **C90** — cyclomatic complexity capped at 10

### Import style
Always use absolute `src.*` imports:
```python
# Correct
from src.schemas import Player, Match
from src.contracts.backend import OutfieldPerformancePayload

# Wrong
from schemas import Player
from ..schemas import Player
```

The `workshop/` directory is excluded from ruff and ty — notebooks can be messy.

### Type checking
`ty` analyses `src/` strictly. `cv2`, `customtkinter`, `pyautogui`, and `PIL` are treated as `Any` due to weak stubs — don't fight this, it's configured intentionally in `pyproject.toml`.

---

## Data Layer: Pydantic Schemas

**`src/schemas.py` is the single source of truth for all persistent data.**

Key models:
- `Player` — player identity, positions, attribute/financial/injury history (polymorphic via discriminated union)
- `Match` — fixture context, scoreline, team stats, player performances (polymorphic)
- `OutfieldPlayerPerformance` / `GoalkeeperPerformance` — discriminated by `performance_type`
- `MatchStats` — team-level match statistics
- `CareerMetadata` / `CareerDetail` — career save configuration

**Club status is a movement history.** `Player.movement_history` (a list of dated `PlayerMovement`: signed, sold, retired, loaned_out, loan_return, loaned_in, loan_in_ended, loan_bought) is the **only stored** record of club status; `Player.sold` / `date_sold` / `loaned` are read-only properties derived from it. Career files from before the history existed carry `sold` / `date_sold` / `loaned` keys instead: a `Player` before-validator reads them once (a `signed` event at the first attribute snapshot, a `sold` event at `date_sold`, an undated loan-out when `loaned`) and they are never written back, so nothing is rewritten until the next save. The signing date is always the first attribute snapshot's date (the add-player form uses one date for both). A player who has left (`not is_active_at_club`) can only be re-added with an explicit signing, under the same record. No club names are stored. Loans out and in store `LoanTerms`: a length (0.5/1/2 seasons) and the wage % paid by the club the player is on loan at (us for a loan in, the other club for a loan out). A loan's end date is `loan_end_date()` in `src/utils.py`: the start of the transfer window it began in (1 Jul or 1 Jan) plus the length; a loan in that ends in the summer ends on 02/07 instead of 01/07. Loans end automatically (movement dated at the scheduled end, `automatic=True`) when a later update arrives, or manually; loans recorded before durations existed have no end date and stay manual. Players are identified by **id** everywhere above the data layer (every `App` / `DataManager` player method and every performance payload takes `player_id`); names are display text and need not be unique. Adding a player whose typed name already exists asks whether it is an update, a re-signing or a different player.

**Contracts are stored as an expiry date.** `FinancialSnapshot.contract_expiry` (a date, or None for no contract recorded) is the only stored contract field; years and months left is derived from it and the snapshot's `in_game_date` by `contract_remaining_months()` in `src/utils.py`. Every contract ends on 30 June, except a six-month summer loan in, which ends on 31 December; the schema rejects any other date. A player on loan *into* the club has no typed contract: it is the loan, ending the day before they leave the squad (`Player.loan_in_contract_expiry`, `loan_in_contract_expiry()` in `src/utils.py`), so the form shows it read-only. The Add Financials form takes the contract as the squad list shows it: `2y 9m` (also `2y9m`, `2 9`, `2y 9`, `2 9m`) or years only (`2y`, `2`, the player panel's truncated years, read as the 30 June within the next year). `contract_expiry_from_entry()` (in `FinancialsService`'s module) accepts months only if a 30 June or 31 December falls in the month the game hides (on 01/07, `3y 0m` is also accepted: that is how the game shows contracts on the first day of a career), rejects the rest with a message that suggests what was probably meant, and rejects years-only entries that are ambiguous (within two days of 30 June / 1 July). Older files stored a truncated whole-years `contract_length`: the app does not convert it. `FinancialSnapshot` refuses it with a message pointing at `scripts/migrate_contract_expiry.py`, which holds all the legacy conversion rules (the loan's expiry while on loan in, whole years counted from the season start on the career's first day taken from `metadata.json`'s `starting_season`, otherwise the 30 June the truncated years point at) and rewrites the files (see `docs/adding_career_data.md`). Run it before opening an older career.

Key validation rules already enforced:
- `distance_sprinted` cannot exceed `distance_covered`
- `shots_on_target` cannot exceed `shots_against`; `saves` cannot exceed `shots_on_target`
- `tackles_won` cannot exceed `tackles`
- Goals cannot exceed shots, and a tackle success, shot accuracy, pass accuracy or dribble success above 0 needs a non-zero count (`OutfieldPlayerPerformance` validator using the shared rules in `src/utils.py`). A row that breaks them is unreadable: the whole match is left out of the app and reported by the unreadable-data notice
- Dates accept both UI format (`dd/mm/yy`, `dd/mm/yyyy`) and ISO format for JSON round-tripping
- Club availability is a movement-history rule: `Player.was_at_club_on(date)` (a signing or loan-in counts from its own day, a sale, retirement, ended loan-in or loan-out only from the next day; `None` when a movement is undated) and `Player.club_status_note_on(date)`. `MatchService` treats a performer who was not at the club as *impossible*; the alert offers removing that player from the match or going back, never force-saving. Injury timing helpers (`injury_return_date`, `played_during_injury`, `INJURY_MIN_RECOVERY_SHARE`) live in `src/utils.py`: injuries heal early in the game (players are back at 75-89% of the stated time), so only appearances before 60% are questioned, and never on the day the injury happened
- `src/utils.py` holds the pure stat rules (`outfield_pair_violations`, `rate_count_violations`, `goalkeeper_pair_violations`, `match_impossible_issues`, `match_anomalies`): the rules about stats that cannot all be true (goals <= shots, assists <= passes, sprint <= distance, saves <= shots on target <= shots against, a rate is 0 when its count is 0) and the match-level impossible / unusual facts. The entry forms, the match review screen and `MatchService.save_match` all call it, so a rule cannot be bypassed on one screen. Only things the user can fix on the review screen (outfield goals and shots) are *impossible*; keeper and assist checks are overridable warnings. Correcting a count to 0 on the review screen zeroes its rate (`BufferService.update_player_performance`)
- Seasons are `YY/YY` and the second year must be the first plus one (`normalize_season`, `is_consecutive_season` in `src/utils.py`; `99/00` is valid, `24/30` is not; the long form `2024/2025` is shortened to its last two digits). The club's side of a match is found with `same_team_name` (case, accents and FC/CF ignored); when neither team is the club the side-based checks are skipped and an overridable warning is raised (also asked as soon as the overview is entered). The soft minutes prompt is above 130 (stored minutes reach about 122 with extra time)
- Match and sell dates get a soft (dismissible) warning when they fall too long after the latest match: `max_days_after_latest_match()` in `src/utils.py` allows 30 days within the same season (seasons start on 1 July) and 120 days into a later one. Attribute and financial snapshot dates keep a flat 365 days
- `match_rating: float | None` stores the custom algorithm output (0.0–10.0), not EA's native rating

**The `match_rating` field in persisted data is the output of the custom analytics algorithm, not EA's built-in system.** Never conflate these.

### Contracts (`src/contracts/`)
- `analytics.py` — analytics service inputs/outputs and analytics config shapes (`PerformanceWeightsMap` and `PerformanceMeansStdsMap` are due to move here from `backend.py`); planned, created alongside Form Scores
- `backend.py` — cross-layer TypedDicts and type aliases for payloads, buffers, and generic types
- `coordinates.py` — OCR region bounds (normalised and pixel variants)
- `ocr.py` — OCR preprocessing and debug payload types
- `ui.py` — UI-layer Protocol definitions for controller/view interactions

---

## Analytics Engine (Phase 8 Focus)

**Entry point:** `src/analytics_engine.py` — `AnalyticsEngine` class
**Services:** `src/services/analytics/` — currently `MatchRatingsService` only

### Pattern for adding new analytics features

Every new analytics capability follows the same pattern:
1. Create a new service class in `src/services/analytics/` (e.g. `form_scores_service.py`). Services are pure functions of their inputs — they never call DataManager or read match data themselves
2. If it needs config, add one JSON file in `config/` and a typed config TypedDict in `src/contracts/analytics.py`
3. Add a lazy getter to `AnalyticsEngine` that loads config through `_load_config()` and returns the cached service instance (refactor the existing `_get_match_rating_service()` to this shape when next touched)
4. Expose a public method on `AnalyticsEngine` for `app.py` to call
5. `app.py` fetches the inputs from a DataManager query (returned as TypedDicts from `src/contracts/analytics.py`, sorted by `in_game_date`), passes them to the engine method, and never calls the service directly

### Match ratings algorithm

`src/services/analytics/match_ratings_service.py` (~2000 lines)
- Implements a 0.0–10.0 player rating system for EA FC Career Mode
- Fully documented in `docs/Quantitative Design of the Gaffers Clipboard Rating Algorithm.md` (and PDF)
- **Offline-weight, online-inference pattern:** heavy computation (PCA, MCD estimator) runs offline in `workshop/lib/fit.py`, driven by `scripts/refit_config.py`; the live engine uses only numpy and pure Python
- Weight vectors loaded from `config/performance_weights.json`
- Historical means/stds loaded from `config/performance_means_stds.json`
- `match_rating` stored on `OutfieldPlayerPerformance` and `GoalkeeperPerformance` is this algorithm's output, not EA's native rating

### Rating calibration and validation (`workshop/`, `datasets/`, `scripts/`)
Offline only: `workshop/lib` is excluded from ruff and ty (the tests that cover it are linted). Details in `workshop/README.md`; the step-by-step for adding matches is `docs/adding_career_data.md`.
- **Auditing:** `uv run python scripts/audit_career.py <career folder> [...] [--quiet]` is a read-only check of a career folder using the app's own rules (stat rules, club availability, injury timing, duplicates, near-identical names, financial jumps, unreadable rows). It groups findings as IMPOSSIBLE / CHECK / INFO and exits 1 on anything impossible; run it before importing a career. `tests/data/test_audit_career.py` runs it on every dataset (none may be impossible)
- **Data:** career exports live in `datasets/careers/<career>/` with a `datasets/careers.toml` manifest. Never touch the app's live `data/` folder. Add or update a career with `scripts/import_career.py` (validates, strips stale stored ratings).
- **Config generation:** `uv run python scripts/refit_config.py [--import <export folder>] [--promote]` fits weights, means and stds on all careers (`workshop/lib/fit.py`: PCA with MCD per position, the goalkeeper heuristic, rare-event std floor, derived wing-back/wide-midfielder/CAM sections blended into their own fits as rows accumulate). Without `--promote` it only previews. `config/fit_manifest.json` records what the live config was fitted on; tests refit those sources and require an exact match.
- **Validation:** `uv run python scripts/run_validation.py` executes `workshop/validation/*.ipynb` (fit stability via leave-one-career-out, construct validity, distributions, goal rescue, reliability, sensitivity, and the reliable-rating fit) against the live config; narrative is computed so nothing stale is stored. Notebook 06's constants are pasted into `reliable_rating_service.py` by hand: re-run it after any rating-service or config change, because its config hash does not cover hand-set constants.
- **Hand-set bonus values** (goal alpha, assist gamma, wasteful-finisher scale, goalkeeper floors) are constants in `match_ratings_service.py`, changed by hand.
- The original `*_weights_calculations` notebooks and the pre-consolidation validation notebooks are retired; they remain in git history.

### Upcoming Phase 8 features (from roadmap)
Any feature that involves training follows the offline-weight / online-inference pattern:
- **Form Scores** — descriptive recent-form indicator: absolute (not relative to the player's own baseline, and not position-related) EMA of match ratings (alpha 0.3), seeded at, and decaying toward, 6.0 (the ratings sigmoid midpoint) the longer a player goes unrated; only rated appearances count. Output is a continuous `form_score` in [-1, 1] that the theme maps to a red-amber-green gradient. No model training and no offline fitting: all constants (`ALPHA`, `PRIOR_MEAN`, `DECAY_PER_MISSED_MATCH`, `MIN_APPEARANCES`, `FORM_SATURATION_UP`, `FORM_SATURATION_DOWN`) are hard-coded at the top of `form_scores_service.py` (no JSON config file for this service). The EMA series is computed on read from stored `match_rating` values (never persisted), ordered by (`in_game_date`, match id); decay uses k = tracked team matches (matches with player performances recorded) since the last rated appearance. Backtests show form does not predict future ratings: never feed it into the Lineup Optimizer or any predictive model.
- **Reliable Rating** — internal estimate of a player's underlying quality, never shown: a local-level (Kalman-style) filter over rated appearances, started at a fitted grand mean (`PRIOR_MEAN`, about 6.4, not the 6.0 sigmoid midpoint) with a prior worth about 9 appearances, plus an optional per-season drift (`SEASON_DRIFT_VARIANCE`, 0 until two careers span seasons). Constants are hard-coded at the top of `reliable_rating_service.py` and fitted offline by `workshop/validation/06_reliable_rating.ipynb` (helpers in `workshop/lib/reliable_rating.py`); returns `None` with no rated appearances. Fitted on top-flight careers only, so it may sit too high for lower-level squads. Ranks players for the Lineup Optimizer and top performers; distinct from Form Scores.
- **Win-Condition Extraction** — *deferred until more data exists (especially lower-win-rate careers such as Ipswich).* Planned: ridge regression on goal difference using per-minute team-stat differentials (controllable stats only; `xg`, `shots` and `saves` excluded), trained offline with coefficients shipped as JSON. Random Forest permutation importance is an offline cross-check only.
- **Tactical Fingerprinting** — K-Means clustering (K=3–5) trained offline; ship centroids plus scaler means/stds. Shares per-minute feature extraction with Win-Condition.
- **Expected Rating** — *shelved until after Tactical Fingerprinting and the other Phase 8 analytics.* Per-match rating prediction shown as a range with its components. Candidate features must each earn their place in walk-forward backtests; training libraries are workshop-only and the shipped model is exported to JSON and evaluated with numpy (tree ensembles included, if they win). Findings so far: the shrunk player mean and an opponent effect help; recent form, rest, workload, home/away, competition and injury return showed no detectable effect. Existing data only (no new capture). Full plan: `docs/expected_rating_plan.md`.
- **Red Zone Injury Flags** — rule-based workload heuristic (rolling minutes and sprint load against the player's own baseline), last in the order. Logistic Regression is shelved: ~30–60 labelled injuries exist against the ~200–500 needed.
- **Additional analytics** — Luck Gauge / Expected Points (Poisson on xG), Contract & Value Planner, Progression Watch, Best-Position Finder and Role Profile (a player's actual role from per-match style scores), Matchup Matrix, Season Review. All numpy / pure Python, no training.

**Scrapped:** Monte-Carlo Season Predictor — it needs opponent standings data, which the app does not track.

The constraint: no scikit-learn, pandas, or scipy in `src/`. These are trained in `workshop/` and their outputs (weights, centroids, coefficients) are stored as JSON in `config/` for the live engine to use.

---

## Testing

```bash
uv run pytest --cov=src --cov-report=html
```

Tests live in `tests/`. Coverage threshold is 60% — do not let it drop below this.

**Coverage exclusions** (configured in `pyproject.toml`):
- `src/views/*` — UI code not under test
- `src/app.py`, `src/__main__.py` — entry points
- `src/theme.py`, `src/contracts/ui.py`

**Test fixtures:**
- `tests/fixtures/screenshots/` — real screenshot PNGs for OCR regression tests
- `tests/fixtures/golden/rating_anchors.json` — golden rating anchors, regenerated by `scripts/regen_rating_anchors.py`
- `datasets/careers/` — the career data (Valencia, Arsenal, Ipswich) that `tests/data/` runs against; `tests/data/` also covers the workshop libraries

**Existing test files:** buffer service, competition name normalisation, contract name uniqueness, coordinates, data player service, integration flow, and full OCR tests.

Use `pytest-mock` for mocking service dependencies. Never mock `DataManager` in integration tests — use the fixture career data instead.

---

## Project Structure (Key Paths)

```
src/
├── contracts/          # Protocol/TypedDict definitions — layer boundaries
│   ├── analytics.py    # Analytics service I/O and config types
│   ├── backend.py      # Cross-layer payload types and type aliases
│   ├── coordinates.py  # OCR region bound types
│   ├── ocr.py          # OCR preprocessing types
│   └── ui.py           # UI-layer Protocol definitions
├── services/
│   ├── analytics/      # Analytics engine (Phase 8)
│   │   ├── form_scores_service.py
│   │   ├── match_ratings_service.py
│   │   └── reliable_rating_service.py
│   ├── app/            # Business logic services (buffer, career, financials, match, OCR, player, screenshot)
│   └── data/           # Data persistence services (career, json, match, player)
├── views/              # Pure CustomTkinter UI — no business logic
│   ├── widgets/        # Reusable UI components
│   ├── base_view_frame.py  # Base class for all view frames
│   └── mixins.py       # Shared view behaviour mixins
├── app.py              # Main controller — sole orchestrator, sole view interactor
├── analytics_engine.py # Analytics entry point
├── data_manager.py     # Sole disk I/O layer
├── schemas.py          # Single source of truth for all data models
├── ocr.py              # OpenCV OCR pipeline
├── exceptions.py       # Custom exception hierarchy
├── logging_config.py   # Logging setup
├── theme.py            # CustomTkinter theming
└── utils.py            # Shared utilities (incl. the pure stat-consistency rules)

docs/                   # Whitepapers, roadmap, mockups (Obsidian vault)
workshop/               # Dev-only notebooks and scratch files (excluded from lint/type)
config/                 # Runtime config JSON (weights, means/stds, coordinates)
scripts/                # One-off migration and utility scripts
tests/                  # Pytest suite
model/                  # KNN OCR model training scripts and artefacts
```

---

## Common Pitfalls — Don't Do These

- **Don't import scikit-learn, pandas, scipy, or statsmodels in `src/`.** Dev-only. They bloat the Phase 9 executable.
- **Don't write to disk anywhere except DataManager.** No service, view, or utility opens a file directly.
- **Don't call Analytics Services directly from `app.py` or anywhere outside `AnalyticsEngine`.** `app.py` calls `analytics_engine.calculate_match_rating()` — never `MatchRatingsService` directly.
- **Don't call Data Services directly from `app.py` or App Services.** All data access goes through `DataManager`'s public methods.
- **Don't put logic in views.** If you're writing a conditional or transformation in a view file, it belongs in a service.
- **Don't use `print()`.** Use `logging.getLogger(__name__)` and the appropriate log level.
- **Don't use `pip install`.** Use `uv add` (runtime) or `uv add --dev` (dev).
- **Don't create new TypedDicts or Protocol definitions outside `src/contracts/`.** All cross-layer shapes live there.
- **Don't treat `match_rating` in persisted JSON as EA's native rating.** It's the custom algorithm output stored after `AnalyticsEngine.calculate_match_rating()` runs.
- **Don't use relative imports.** Always `from src.x import y`.
- **Don't add heavy computation to the live analytics path.** Pre-compute in `workshop/` notebooks, store outputs as JSON in `config/`, load at runtime.
- **Don't instantiate DataManager, AnalyticsEngine, or App Services in views.** They are owned by `app.py`.
- **Don't order time series by `datetime`.** Use `in_game_date` (with match id as the tiebreak). `datetime` is when the record was entered, which is wrong for backfilled matches.
- **Don't compare volume stats across matches without normalising by `half_length`.** Convert to per-minute (or per-10-minute) values before using them as features.
- **Don't let analytics services fetch their own data.** `app.py` pulls inputs from DataManager and passes them to the engine; services are pure functions of their inputs.

---

## Running the App

```bash
uv run gaffer
```