# NFL DFS Optimizer

DraftKings **NFL-only** lineup optimizer. Two contest formats:

- **Showdown** (single game): 1 Captain (1.5x points & salary) + 5 FLEX, $50,000 cap, max 5 from one team — exact **pulp MILP**
- **Classic** (Sunday main slate): 1 QB / 2 RB / 3 WR / 1 TE / 1 FLEX / 1 DST, $50,000 cap — **pydfs_lineup_optimizer** with stacking rules

Both optimizers are exact (no greedy heuristics). The showdown MILP is cross-checked against brute-force enumeration in tests.

## Setup

```bash
uv venv
.venv\Scripts\activate
uv sync
```

## Usage

```powershell
# List upcoming DK NFL contests (showdown + classic, by entries)
python nfl_dfs_optimizer/dk_client.py

# Auto mode: classic on Sundays, showdown otherwise (top 5 lineups)
python nfl_dfs_optimizer/analyzer.py

# Showdown for tonight's game, single optimal lineup
python nfl_dfs_optimizer/analyzer.py --mode showdown --lineups 1

# Classic main slate with QB + 2 pass-catcher stack, top 3 lineups
python nfl_dfs_optimizer/analyzer.py --mode classic --stack qb2 --lineups 3

# Specific contest, manual projections CSV, skip scrapers
python nfl_dfs_optimizer/analyzer.py --contest-id 193391004 --csv my_projections.csv --no-scrape

# Compare one optimal lineup per projection source (pre-game)
python nfl_dfs_optimizer/analyzer.py --mode showdown --compare

# Save a pre-game snapshot of every source's projections + optimal lineup
python nfl_dfs_optimizer/prediction_tracker.py --save

# After the games finish: fill actuals, print per-source accuracy
python nfl_dfs_optimizer/prediction_tracker.py --score

# Saved contests / cumulative per-source accuracy
python nfl_dfs_optimizer/prediction_tracker.py --history
python nfl_dfs_optimizer/prediction_tracker.py --summary

# Run tests
cd nfl_dfs_optimizer
python -m pytest tests/ -v
```

Output is printed and saved to `nfl_dfs_optimizer/output/` (gitignored). The accuracy tracker stores snapshots in `nfl_dfs_optimizer/nfl_accuracy.db` (gitignored via `*.db`).

## CLI flags

| Flag | Values | Default | Description |
|------|--------|---------|-------------|
| `--mode` | auto / showdown / classic | auto | auto = classic on Sundays (ET), showdown otherwise |
| `--contest-id` | DK contest ID | auto-select | Skips contest selection (most-entries showdown or main-slate classic) |
| `--lineups` | N | 5 (showdown) / 1 (classic) | Top-N lineups; subsequent lineups differ by ≥2 players |
| `--stack` | none / qbwr / qb2 / team3 / bringback | qbwr | Classic stacking rule (below) |
| `--csv` | file path | — | Manual projections CSV (highest priority source) |
| `--week` | N | — | Week number passed to projection scrapers |
| `--no-scrape` | flag | — | Skip web scrapers (CSV + salary fallback only) |
| `--no-dst-captain` | flag | — | Showdown: forbid DST as captain |
| `--exclude` | comma-separated names | — | Drop specific players from ALL lineups (manual backup/depth exclusions; DFF-listed OUT players are already auto-excluded) |
| `--keep-backup-qbs` | flag | off | Opt OUT of the backup-QB filter. By default only each team's top-salaried QB stays in the pool (DK prices starters well above backups; draftables have no depth-chart flag) |
| `--keep-deep-wrs` | flag | off | Opt OUT of the deep-WR filter. By default WRs no projection source lists (fallback-only) are dropped from the pool — practice squad / WR4+ players DK still shows on the slate get fantasy-relevant projections from real boards, and injury risers get projected once promoted, so unlisted = ghost. Applies to the main pipeline AND to each real source's `--compare` / `--save` build (a week-6 classic slate put 2 zero-actual ghosts in every source lineup, ~15–20 lost points each); the salary-fallback 'source' itself is exempt — it projects every WR by construction, so filtering it would empty its WR pool |
| `--keep-punters` | flag | off | Opt OUT of the non-starter-kicker filter. By default DK-listed kickers who aren't their team's active placekicker are dropped — DK lists punters and practice-squad kickers under K at the same salary, and the kicker model gives them near-identical projections, so the optimizer treats them as interchangeable starters (DAL @ GB listed active PK Trey Smack and PS kicker Lenny Krieg, both $4,800 / 11.78). The starter is resolved via ESPN's roster API (`specialTeam` + position `PK`); any fetch failure or name mismatch keeps the whole team's kickers |
| `--compare` | flag | — | Build one optimal lineup per projection source and print side-by-side overlap/differences (see below) |
| `--no-kicker-model` | flag | off | Opt OUT of the flat-prior kicker model (see below). By default every kicker gets the same 7.91-point projection — both board and salary-curve kicker values proved less accurate than the model (DFF kicker MAE 5.2, +3.4 over actual across 42 kicker-games; the salary curve hands a $4,600 kicker 11.2 points) |
| `--calibrate` | flag | — | Adjust projections by each source's per-position bias from the accuracy DB — mean(actual − projected) over matched rows, gated at n ≥ 30 per (source, position); small samples are skipped with a note |
| `--unique-captains` | flag | — | Showdown: every lineup gets a DIFFERENT captain (the optimal lineup per captain candidate) instead of the usual ≥2-player diversity. The hindsight-optimal captain is rarely the chalk QB (2 of the first 7 showdowns), so this surfaces each captain's best build |
| `--keep-punts` | flag | off | Opt OUT of the min-salary punt ban. By default players at ≤$400 salary with a projection under 4.0 are dropped — six+ straight weeks of $300 zero-actual punts (Ahmed, Henry Jr., Roush, Cuevas, Kpeenu, Lampe) made the salary-curve projections a pure trap. K/DST never price that low and genuinely-projected risers survive the gate |
| `--keep-backup-rbs` | flag | off | Opt OUT of the RB depth-chart filter (default on). A pool RB survives only as one of his team's top-2 ESPN depth-chart ranks among pool-present backs, or a top-2 DK salary of his team — the salary-curve fallback prices 3rd-string/practice-squad RBs like starters on thin-board weeks (week 11's optimal classic lineup was built around DJ Giddens, zero snaps the week before, and Jerome Ford, his team's No. 4 back) |
| `--no-injury-guard` | flag | off | Opt OUT of the ESPN injury-report guard (see Injury & roster handling below). By default the official ESPN injury report is fetched once per run and OUT/IR/SUSPENDED players are excluded team-qualified |
| `--no-shrinkage` | flag | off | Opt OUT of the classic winner's-curse shrinkage (see Projection refinement below). Showdown is never shrunk — its slots show no selection tilt |
| `--no-flagship` | flag | off | Opt OUT of the ★ FLAGSHIP single-entry marker on `--unique-captains` showdown builds (see Projection refinement below) |
| `--no-thin-board` | flag | off | Opt OUT of the thin-board discount. When the projection board matches < 55% of the showdown pool, salary-curve projections are halved — fitted on the season's 8 thin boards, where curve rows delivered ~50% of their projected value and the optimal lineups over-projected by +34 avg (the four worst showdown misses: +43, +55, +60, +45, all thin boards) |
| `--game-total` | number | off (showdown) | The slate game's over/under: scales projections by the fitted scoring-environment multiplier (r = 0.370 + 0.0124 × total, clamped [0.60, 1.15], r=1 at total ~51 — fitted on the 26 real-board graded showdowns vs actual game totals). No public odds API exists (ESPN's free endpoints carry none), so take the number from the week's expert articles. `--save` records it in the DB; actual totals are backfilled post-game — together they refit the constant |
| `--no-captain-guard` | flag | off | Opt OUT of the Q/D captain guard. Questionable/Doubtful players stay in the pool but are barred from the captain slot — a scratched Q captain multiplies to a literal zero (GB@LAR week 12 captained a Q-tagged Josh Jacobs who never dressed) |

## Projection sources (priority order)

Every player always ends up with a projection; the source is labeled per player:

1. **Manual CSV** (`--csv`) — columns `name`/`player` + `points`/`proj` (see `sample_projections.csv`). Optional `team` column sharpens matching.
2. **DailyFantasyFuel scrape** — server-rendered projection table (`dailyfantasyfuel.com/nfl/projections/`), verified working (2026-09). Column indexes are read from the table header (tolerates reordering); injury tags ("Ja'Marr Chase Q") are stripped from names; `$8.0k` salaries and DST rows (mascot-only names, e.g. "Jaguars") are handled. Parser is frozen against `tests/fixtures/dff_projections.html`.
3. **BlueCollarDFS** — the optimizer page is JS-rendered behind a login (anonymous fetch returns only the site shell), but the site documents a **developer API** (`/api/nfl_draftkings`, premium: key by emailing bluecollardfs@gmail.com, 200 requests/day). The fetcher calls the API when a key is in the `BLUECOLLAR_API_KEY` (or `BCDFS_API_KEY`) environment variable — it then becomes a real projection source and shows up in `--compare` and the accuracy tracker; without a key it degrades to the shell-scraping stub.
4. **numberFire scrape** (best-effort) — currently parses nothing (JS-rendered), kept as a registry slot.
5. **FantasyPros scrape** (best-effort) — static pages only serve ~10 rows per position (~50 top names total); JS rendering is Cloudflare-blocked. Trailing team abbreviations ("Jalen Hurts PHI") are stripped; suffixes/punctuation normalized for matching.
6. **Salary-implied fallback** — crude per-position curve (`proj = salary × slope + floor`), labeled `fallback` and listed in output. Never silent.

**Injury & roster handling:** players DFF lists as **OUT/IR/SUSP** (the board's `data-inj` designation) are excluded from projections *and* from every lineup — pool-level, so salary fallback can't resurrect them. Questionable players stay in. **Traded players** are caught the same way: when DFF's board lists a slate player under a different team than DK's draftables do (DK slates lag roster moves — e.g. after Kayshon Boutte's NE→HOU trade, DK's NE@SEA slate still listed him as a Patriot), the stale DK entry is excluded. Team abbreviations are normalized across sites so convention drift (WSH/WAS) never drops a healthy player. DK's own injury data is honored too: the raw draftables payload carries a `status` field (`OUT`/`IR`/`Q`/`D`) that flags OUT and IR players days before the `is_disabled` flag flips with official inactives (~90 min pre-lock) — every player DK itself marks **OUT or IR is always dropped** (Q/D stay in; DFF's injury board lags it, e.g. week 1 IR players Savion Williams and Jordyn Tyson had no DFF tag). **Deep-WR filter** (default on, `--keep-deep-wrs` to opt out): WRs whose projection is salary-fallback — no board (CSV/DFF/FantasyPros/BlueCollar) lists them — are dropped from the pool; DK slates still list practice-squad signings and the salary curve otherwise hands them fantasy-relevant projections (the Saints' Kyrese Rowan, a Sept 9 practice-squad signing, was being picked at $3,000 over real WRs). Injury risers stay, since boards project promoted players. The filter now runs in the per-source `--compare` and `--save` builds too, per source: each real source drops the WRs *it* doesn't list (week 6's Sunday slate put two zero-actual ghosts in every source lineup), while the fallback 'source' keeps its full WR pool — it projects every WR by construction, and a source that lists no WRs at all simply can't field a legal classic lineup and is skipped. Manual exclusions: `--exclude "Name, Name"`. **Non-starter-kicker filter** (default on, `--keep-punters` to opt out): DK's draftables list a team's punter and any practice-squad kicker under position `K` at the same salary as the starter, so the kicker model hands all of them near-identical projections and the optimizer is free to pick — or captain — the punter. Each team's active placekicker is resolved from ESPN's roster API (hidden-API like `game_results`, best-effort: active-roster groups only, position `PK`), and non-matching DK kickers are dropped; if no pool kicker matches ESPN's starter name (fetch failure or DK/ESPN spelling drift) the whole team's kickers stay rather than risk a wrong drop. **ESPN injury-report guard** (default on, `--no-injury-guard` to opt out; `injury_guard.py`): the board and DK's status flag both lag official team announcements — in week 8 DFF and DK still listed Isaiah Monangai as probable hours after the Jets declared him OUT. The official ESPN injury report (hidden API `site.api.espn.com/.../nfl/injuries`) is fetched once per run (cached, best-effort) and every pool player it lists as **Out / Injured Reserve / Suspended** is excluded team-qualified (normalized name AND team, so a same-named player on another team survives; ESPN's WSH maps to DK's WAS). Doubtful/Questionable players stay in the pool but are printed as a note under the slate header so a late downgrade is visible before lock. **Stale-tag guard:** on short weeks the report still carries the previous game week's designations — week 10's TNF slate (WAS @ NYG) still listed Cam Skattebo Out from the Sunday before at the Thursday fetch, he played that night and rushed for 2 TDs, and the exclusion cost the flagship build ~52 points. Each ESPN designation carries a timestamp; when the team has played any game *after* the tag was recorded (checked against the team's season schedule, one small fetch per team with a pending exclusion), the tag belongs to a previous game week: the player stays in the pool and is flagged as `Out (stale tag — verify)` in the notes. A missing timestamp or a failed schedule fetch makes every tag count as fresh — only positive evidence of an intervening game ever keeps a player, and DK's own OUT/IR status filter still drops genuinely-out players ESPN's tag happens to be stale on. **RB depth-chart filter** (default on, `--keep-backup-rbs` to opt out; `rb_depth.py`): DK salaries flag the starter at QB but not RB (committees are normal), so on thin-board weeks the salary-curve fallback prices role-less RBs like starters — week 11's optimal classic lineup spent real cap on DJ Giddens (zero snaps the week before, behind a healthy Jonathan Taylor) and Jerome Ford (practice-squad elevation, ARI's No. 4 back). A pool RB now survives only as one of his team's top-2 ESPN depth-chart ranks among pool-present backs (an Out/IR chart entry doesn't consume a slot — KC's chart still listed IR'd Kenneth Walker III at #1, so Emmett Johnson is the effective #1), or a top-2 DK salary of his team's pool RBs (salary corroborates role when the chart lags — GB's chart listed the injured Josh Jacobs #1 with beat favorite Kaleb Johnson 4th, but Johnson's No. 2 salary kept him). A team whose chart can't be fetched keeps every RB — a failed fetch never benches a starter. **Q/D captain guard** (default on, `--no-captain-guard` to opt out): Questionable/Doubtful players stay in the pool (they might play) but are barred from the captain slot in every showdown build — the 1.5x multiplies a scratch to a literal zero (GB@LAR week 12: a Q-tagged Josh Jacobs captained a build, never dressed, and the slot scored 0.00). Banned names print as a note before the lineups.

## Comparison & accuracy tracking

Two ways external optimizers are used as yardsticks against the in-house projections:

**Pre-game side-by-side (`analyzer.py --compare`)** — builds one optimal lineup *per projection source* (CSV, DailyFantasyFuel, FantasyPros, salary fallback — every registered source runs through the exact same optimizer, not their finished lineups which aren't scrapeable), then prints each lineup with its projections, roster overlap % vs the baseline (default pipeline) lineup, unique picks, and captain agreement.

**Expert published lineups (classic slates)** — Stokastic's weekly DK cheat sheet (`draftkings-nfl-dfs-cheat-sheet-week-{N}`) is the one free source publishing a complete worked classic lineup. It's parsed from the article's "Worked Example" numbered list (prose mentions of non-rostered players with salaries — e.g. "Tee Higgins ($6,300) ... the reason he is out is price" — are excluded by keeping only the contiguous pick run per list item) and **validated against the contest's own draftables** before use: exactly 9 distinct slate players, every stated salary matches DK's, the roster is a legal classic lineup, and the total matches the article's stated figure. Any failure skips the lineup with a note — nothing is ever fabricated. It appears in `--compare` output and is saved under source `stokastic` by `prediction_tracker.py --save` (classic contests), graded post-game like any other lineup. Frozen against `tests/fixtures/stokastic_week1.html`.

**Hand-transcribed expert lineups (`expert_import.py`)** — other free sources (SI.com showdown + classic, Sporting News, fantasyleagues.info) publish finished lineups with no parseable structure, so their picks are transcribed by hand and imported via the same validation gates (distinct players, stated salaries must match DK's — showdown captains are stated at the 1.5x CPT-slot price, legal roster, under the cap). Most of these articles publish no projection total, so the row is stored with `total_projection = 0.0` — a sentinel meaning "actual only": `--summary` reports it in a separate actual-only table instead of the error stats.

```bash
python nfl_dfs_optimizer/expert_import.py --contest-id N --source si --mode showdown \
    --picks "CPT Josh Allen $17100; Jahmyr Gibbs $12000; ..."
```

The import re-grades the contest from already-recorded actuals (no network); `prediction_tracker.py --rescore [--contest-id N]` does the same for all saved lineups.

**Post-game accuracy tracking (`prediction_tracker.py`)** — mirrors the NBA `dfs_lineup_optimizer/prediction_tracker.py` pattern:

- `--save [--contest-id N]` — pre-game snapshot: per-source player projections + each source's optimal lineup into `nfl_accuracy.db` (idempotent per contest). Kickers are modeled by default (`--no-kicker-model` opts out); the deep-WR and non-starter-kicker pool filters run per source (fallback keeps its ghosts); `--calibrate` also snapshots calibrated projections + lineups as `{source}+cal`
- `--score [--contest-id N | --date YYYY-MM-DD]` — fetch actual results via ESPN's hidden JSON API (`game_results.py`), fill actual DK points per player and lineup (showdown captains at 1.5x), print per-source accuracy. Games not yet final are skipped, never fabricated
- `--record-winner --contest-id N --winning-score X [--winning-entry NAME]` — store a completed contest's top score. DK's public APIs expose contest metadata only (standings require login), so the number is a one-paste input from the DK contest results page; once recorded, `--summary` prints a "VS THE CONTEST WINNER" table (our best graded lineup vs what actually won, per contest)
- `--rescore [--contest-id N]` — re-grade saved lineups from already-recorded actuals (no network), e.g. after an expert lineup was imported into a graded contest
- `--history` / `--summary` — saved contests, cumulative per-source accuracy (lineup-level MAE, player-level MAE + bias; expert lineups with the 0.0 sentinel in a separate actual-only table)

ESPN stat cells are read by label name (ESPN appends box-score columns after games go final — e.g. 'QBR' appeared in the passing row post-game — so positional indexing would silently zero whole groups; a group only skips when a required label vanishes). Kicker points are exact from the scoring-plays list, which carries every made field goal with its distance (the box-score kicking group only has aggregates). Kick/punt-return groups are parsed too: return TDs score 6 DK points (return yardage scores 0), and return-only players get an explicit 0-point row so "no recorded actual" means the player truly didn't appear in the box. Successful two-point conversions are credited from the scoring-plays text (+2 DK to the passer/receiver/rusher; the box-score groups carry no 2-pt columns — a 2-pt catch isn't even a reception). Blocked kicks and safeties remain known approximations (ESPN team totals lack them).

## Projection refinement: kicker model, calibration, shrinkage, flagship

Four refinements built from the accuracy DB's own history (all default where stated; all opt-out):

**Kicker model (`kicker_model.py`, default ON)** — no board ranks kickers well: DFF's own kicker projections run +3.4 over actual with 5.2 MAE across the corrected 42-kicker-game history, and unlisted kickers fall to the salary curve (11.2 points for any $4,600 kicker). Yet kickers keep earning hindsight-optimal lineup spots (both kickers made the BAL @ ATL week-3 hindsight optimum). Every kicker instead gets a flat prior:

```
kicker = 7.91, clamped [3, 14]
```

The base was refit at mid-season (2026 week 9) from the corrected history: 54 distinct graded kicker-games, mean 7.91 (sd 4.46) — up from the original 7.52, but short of the recent headline 13–17-point games, which the many 3-point kickers in the sample balance out.

The original model tilted kickers by their team's projected offensive environment (7.36 + 0.016 × env, fitted on 14 week-1/2 kicker-games, r = +0.32), but the refit on the full corrected history found the signal did not survive more data (r = −0.13 at n = 42) — so the tilt is gone and the model is an honest flat prior, which is also the best predictor on the sample (MAE 3.58 vs 5.16 for DFF's board kickers). The per-source environment is still computed (per-source runs keep their per-source interface), so a future refit that finds a real signal changes constants only. Manual CSV kicker projections are never overridden. `--no-kicker-model` opts out (analyzer + tracker).

**Calibration (`calibration.py`, `--calibrate`)** — reads each source's per-position bias from `nfl_accuracy.db` (mean(actual − projected) over *matched* rows, n ≥ 30 gate per source-position) and adds it to projections before optimizing. Current DFF corrections: TE +0.91, WR +0.20, QB +0.12, RB −0.08, DST −0.05; positions under the gate (e.g. K at n=6) are skipped with a printed note. In `analyzer.py`/`--compare` the corrections apply in place; in `prediction_tracker.py --save --calibrate` the calibrated snapshot is saved as `{source}+cal` (matched flags preserved), so `--summary` tracks raw and calibrated accuracy side by side — re-runs never overwrite the raw snapshot.

**Classic winner's-curse shrinkage (`calibration.py`, default ON for classic, `--no-shrinkage` to opt out)** — classic lineups over-project their own slots by +18.75 on average even though the board is unbiased overall (matched-row per-position bias is ±1): the optimizer argmaxes over noisy projections, so the 9 selected slots are systematically the luckiest over-estimates. The fix is a per-position OLS fit of actual on projected over matched graded rows in the DB (n ≥ 100 gate), applied to the classic pool before optimizing: current DFF fits are RB ×0.85+1.6, TE ×0.84+1.8, WR ×0.92+1.0, QB ×1.08−1.5, DST ×1.23−1.4. Slope < 1 compresses the spread — unlike a uniform bias correction it *changes the argmax*, demoting players whose projection is mostly selection noise. Showdown is never shrunk: its 6 slots from a ~30-player pool show no selection tilt (per-position slopes are noise, quintiles flat). In `prediction_tracker.py --save` the saved lineups are built from the shrunk pool while the saved projection rows stay raw, so grading stays honest.

**Thin-board discount (`calibration.py`, default ON for showdown, `--no-thin-board` to opt out)** — the salary-curve fallback prices every unlisted player like a league-average starter, which is only honest when the board is thin *temporarily*. Season history: at ≥ 55% board-match rate, showdown lineups are unbiased (+6 avg over 27 graded contests); below 55% — the season's 8 thin boards (2/58, 0/58, 12/57 weeks...) — the optimal lineups over-projected by **+34 on average**, including the four worst misses of the season (+43, +55, +60, +45). Least-squares on those 8 contests says the curve rows deliver **k = 0.50** of their projected value on thin boards, so the discount halves them — which changes the argmax exactly where it must: replaying the GB@LAR week-12 slate through the guard pivots the chalk off the curve-ghosted run game (Jacobs 18.8 → 9.4) and drops the optimal totals from ~106 to ~74, right where the slate actually landed. The fallback 'source' in `--compare` is exempt (it IS the curve — it stays the raw yardstick), and the classic slates are exempt (noisy both ways there, and the shrinkage already runs).

**Game-total discount (`calibration.py`, `--game-total`, showdown)** — fantasy scoring scales with the game's scoring environment, and the raw projections implicitly assume a high one: fitting actual/projected (raw DFF chalk rebuilds) on the 26 real-board graded showdowns against each game's final combined score gives **r = 0.370 + 0.0124 × total** (r = 1 at total ~51) — so a 42-total slate over-projects ~11% and a 29-total grinder ~27%. Individually noisy (r spans 0.5–1.5 at any total), but the slope is strong, and the recent low-total grinders (KC@LAR 27, +50 over-projection) are exactly the tail it corrects. Applied uniformly to the single-game pool: a calibration-honesty feature (honest totals, better MAE), not an argmax-changer; compounds with the thin-board discount, which targets a distinct bias. The over/under comes from `--game-total` (expert articles — ESPN's free endpoints carry no odds); `--save` stores it as the contest's 'implied' total, and post-game backfills store the 'actual' total, so the fit refits itself as history grows. Replay: DEN@PIT's miss shrank −22 → −5; CAR@TB (beat its 43.5 total by 14.5) paid the expected price — the discount corrects the *expected* environment, not total-busters.

**Flagship single-entry pick (`flagship.py`, default ON with `--unique-captains`, `--no-flagship` to opt out)** — the retro-grade of 27 scored showdown snapshots shows the captain-build ranks systematically miss their projections: rank 1 (chalk) −5.84, rank 2 −3.19, rank 3 −1.26 (best), rank 5 −1.65. The projection order has inverted ~4 of the last 6 showdowns (BUF@MIN: chalk Allen build scored 43.73, the rank-3 Jefferson build 60.66). After the unique-captain builds print, the analyzer marks the build whose corrected expectation — `total_projection + (mean_actual − mean_proj)` at that rank, refit from the DB each run (gated: ≥10 snapshots, ≥10 scored players each) — is highest, with the gain over the chalk build. Falls back silently to no marker early in a season when the gates don't pass.

**Captain diversity (`--unique-captains`, showdown)** — generates the optimal lineup *per captain candidate* (each lineup's captain differs, descending by projection) instead of near-duplicate lineups; returns fewer when captain candidates run out.

## Stacking rules (classic)

| Rule | Meaning |
|------|---------|
| `qbwr` | QB + ≥1 WR/TE teammate |
| `qb2` | QB + 2 WR/TE teammates |
| `team3` | Any 3 players from one team |
| `bringback` | 4 players from one game, ≥1 from each side |
| `none` | No stack constraints |

## Showdown rules enforced (MILP constraints + `validate_lineup`)

- Exactly 1 CPT + 5 FLEX, no player in both roles
- Captain: 1.5x points AND salary
- $50,000 cap
- Max 5 players from one team (captain counts)
- Max 1 kicker per team (house rule — DK lists every team's kicker and punter/backup at the same K salary, and the kicker model gives them near-identical projections, so the MILP was stacking two GB kickers; applies in `hindsight_showdown.py` too)

## Project structure

```
nfl_dfs_optimizer/
├── analyzer.py              # Main CLI: mode selection, projections, optimization
├── dk_client.py             # DK NFL contests + draftables (best-effort fetch)
├── contest_detector.py      # Showdown/Classic detection + main-slate detection
├── nfl_scoring.py           # DK NFL scoring rules (offense + DST)
├── projections.py           # Fetcher registry: CSV → DailyFantasyFuel → BlueCollarDFS → numberFire → FantasyPros → salary fallback
├── kicker_model.py          # Game-environment kicker projections (default on)
├── calibration.py           # DB-driven corrections (--calibrate), shrinkage fits, thin-board + game-total discounts
├── injury_guard.py          # ESPN injury-report guard: exclude announced-OUT/IR players, note Q/D
├── rb_depth.py             # ESPN depth-chart guard: drop 3rd-string/practice-squad RBs
├── flagship.py              # Retro-graded captain-rank stats -> ★ flagship single-entry pick
├── player_builder.py        # Dedup CPT/UTIL, projections attach, punt ban, pydfs Player construction
├── starter_kickers.py       # ESPN roster API: each team's active placekicker (non-starter-K filter)
├── showdown_optimizer.py    # Pulp MILP: CPT + 5 FLEX, cap, team-max, top-N diversity
├── classic_optimizer.py     # pydfs DK Football + stacking rules, lineup validation
├── comparison.py            # --compare: one optimal lineup per source, overlap report
├── expert_lineups.py        # Stokastic cheat-sheet parser + expert lineup validation/build helpers
├── expert_import.py         # Import + validate hand-transcribed expert lineups (SI, Sporting News, ...)
├── prediction_tracker.py    # Snapshot --save, --score, --record-winner, --rescore/--history/--summary
├── accuracy_db.py           # SQLite layer for accuracy tracking (nfl_accuracy.db)
├── game_results.py          # ESPN hidden API: actual NFL box scores → actual DK points
├── hindsight_showdown.py    # Hindsight-optimal showdown benchmark (recorded actuals → exact MILP)
├── hindsight_classic.py     # Hindsight-optimal classic benchmark (recorded actuals → exact optimizer)
├── sample_projections.csv  # Example manual projection CSV
└── tests/                   # 400 tests incl. MILP-vs-brute-force cross-check
```

## Notes

- DraftKings has no official public API; the `draft_kings` library uses unofficial endpoints that may change without notice
- **pydfs `GameInfo` gotcha**: all players in the same game must share one `GameInfo` instance — pydfs's `MinGamesRule` groups by identity and names per-game variables by team pair; per-player instances produce duplicate MILP variables that crash CBC
- `pulp` upgraded to 3.3.2 in this venv (2.4 bundled with pydfs also crashes on some models); `pydfs_lineup_optimizer` deprecation warnings under pulp 3.x are harmless
- FantasyPros/numberFire/BlueCollarDFS are bot-walled or login-walled (same pattern as the horse race predictor's sources); DailyFantasyFuel is the one reliably working scrape, and the manual CSV path remains the priority override
- Post-game accuracy tracking is live: run `prediction_tracker.py --save` before a contest and `--score` after the games finish