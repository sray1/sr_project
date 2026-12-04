"""
DB-driven per-position projection calibration.

Reads the accuracy history from nfl_accuracy.db and computes each source's
per-position bias — mean(actual - projected) over MATCHED rows (rows the
board actually projected, not salary-fallback fills). A positive bias means
the source under-projects that position, so the correction is added to the
projection before optimizing.

Season evidence (weeks 1-2, 2026): DFF's matched-row bias by position is
small but systematic (TE under, kicker over), and the salary fallback is
overconfident across the board (+35 lineup MAE). Calibration turns those
observed biases into a per-source additive correction.

Gated per (source, position) at MIN_N graded rows: at 9 contests the
kicker sample is 14 rows — too thin to correct on its own (the kicker
model handles kickers separately). Positions under the gate are skipped
with a printed note.

Used via --calibrate (analyzer.py, prediction_tracker.py). The tracker
saves calibrated snapshots as '{source}+cal' so raw and calibrated
accuracy are tracked side by side in the summary.
"""

import os

import accuracy_db as db

MIN_N = 30  # graded (source, position) rows required to trust a correction
SLOPE_MIN_N = 100  # graded rows required to trust a shrinkage slope fit


def position_biases():
    """Per-(source, position) bias from the accuracy DB.

    Bias = AVG(actual_fppg - projected_fppg) over MATCHED rows only —
    rows the source actually projected. Fallback-filled rows carry the
    salary curve's error, not the board's, so they must not pollute the
    board's bias.

    Returns:
        {source: {position: {'bias': float, 'n': int}}} — positions are
        included regardless of n (load_corrections applies the gate);
        {} when there is no accuracy DB yet.
    """
    if not os.path.exists(db.DB_PATH):
        return {}
    conn = db.get_connection()
    try:
        rows = conn.execute("""
            SELECT source, position, COUNT(*) AS n,
                   AVG(actual_fppg - projected_fppg) AS bias
            FROM source_projections
            WHERE actual_fppg IS NOT NULL
              AND projected_fppg IS NOT NULL
              AND matched = 1
              AND position IS NOT NULL
            GROUP BY source, position
        """).fetchall()
    finally:
        conn.close()

    biases = {}
    for row in rows:
        biases.setdefault(row['source'], {})[row['position']] = {
            'bias': row['bias'], 'n': row['n']}
    return biases


def load_corrections(min_n=MIN_N, verbose=True):
    """Corrections to add to projections, gated on sample size.

    Returns:
        {source: {position: correction}} where correction = bias (added to
        the source's projected points). (source, position) pairs with
        n < min_n are excluded — small samples fit noise.
    """
    biases = position_biases()
    corrections = {}
    for source, positions in biases.items():
        for position, stats in sorted(positions.items()):
            if stats['n'] < min_n:
                continue
            corrections.setdefault(source, {})[position] = round(stats['bias'], 2)

    if verbose:
        if not biases:
            print("Calibration: no accuracy history found (run "
                  "prediction_tracker --save/--score first) — projections "
                  "unchanged")
        else:
            print(f"Calibration from accuracy DB (matched rows, "
                  f"n >= {min_n} per source-position):")
            for source, positions in sorted(biases.items()):
                parts = []
                for position, stats in sorted(positions.items()):
                    corr = corrections.get(source, {}).get(position)
                    if corr is not None:
                        parts.append(f"{position} {corr:+.2f} (n={stats['n']})")
                    else:
                        parts.append(f"{position} skipped "
                                     f"(n={stats['n']} < {min_n})")
                print(f"  {source}: " + ', '.join(parts))
    return corrections


def apply_corrections(attached, players, corrections):
    """Add per-position corrections to an attached-projection dict.

    Each row is corrected by its OWN source's bias (a row matched by DFF
    gets DFF's correction; a fallback row gets the fallback curve's), and
    only when that (source, position) has a trusted correction — rows
    labeled 'kicker_model' or 'csv' have no correction history and stay
    untouched.

    Args:
        attached: {player_id: {'projection': float, 'source': str}} —
                  MUTATED in place
        players: Player dicts (player_id, position) the dict was resolved
                 from
        corrections: {source: {position: correction}} from load_corrections

    Returns:
        Number of projections corrected
    """
    corrected = 0
    for player in players:
        info = attached.get(player['player_id'])
        if info is None:
            continue
        correction = (corrections.get(info.get('source'), {})
                      .get(player.get('position')))
        if correction:
            info['projection'] = round(info['projection'] + correction, 2)
            corrected += 1
    return corrected


def position_slopes(mode='classic', min_n=SLOPE_MIN_N):
    """Per-(source, position) OLS fit of actual on projected points.

    The mid-season review found the classic lineup bias (+18.8 pts/lineup)
    is NOT board bias — matched-row bias is ~±1 per position. It is the
    winner's curse: the optimizer selects the top of a noisy projection
    distribution, and selected slots over-project even when the full board
    is unbiased (classic quintiles run +1.2 actual-vs-proj at the bottom
    to -1.0 at the top; 9 slots from a 100+ player pool select much harder
    than showdown's 6 from ~48). Showdown shows no such tilt (small pools,
    slope fits are noise), so the fit is computed per mode and only the
    classic pipeline applies it.

    Slope < 1 means projections must shrink toward the position mean:
    corrected = slope * projected + intercept. Unlike --calibrate's
    additive per-position bias (near zero here), the shrinkage changes
    WHICH lineup is optimal — compressing the studs lets mid-priced value
    players compete for slots.

    Args:
        mode: 'classic' (the winner's-curse mode) — 'showdown' fits are
              returned too if requested, but nothing applies them
        min_n: Gate per (source, position); positions below it are
               excluded from the result

    Returns:
        {source: {position: {'slope', 'intercept', 'n'}}} — only gated
        positions, {} when there is no accuracy DB; fits are per mode
    """
    if not os.path.exists(db.DB_PATH):
        return {}
    conn = db.get_connection()
    try:
        rows = conn.execute("""
            SELECT sp.source, sp.position, COUNT(*) AS n,
                   AVG(sp.projected_fppg) AS mp,
                   AVG(sp.actual_fppg) AS ma,
                   AVG(sp.projected_fppg * sp.actual_fppg) AS mpa,
                   AVG(sp.projected_fppg * sp.projected_fppg) AS mpp
            FROM source_projections sp
            JOIN contests c ON c.contest_id = sp.contest_id
            WHERE c.mode = ?
              AND sp.matched = 1
              AND sp.actual_fppg IS NOT NULL
              AND sp.projected_fppg IS NOT NULL
              AND sp.position IS NOT NULL
            GROUP BY sp.source, sp.position
        """, (mode,)).fetchall()
    finally:
        conn.close()

    fits = {}
    for row in rows:
        if row['n'] < min_n:
            continue
        variance = row['mpp'] - row['mp'] * row['mp']
        if variance <= 0:
            continue
        slope = (row['mpa'] - row['mp'] * row['ma']) / variance
        fits.setdefault(row['source'], {})[row['position']] = {
            'slope': slope,
            'intercept': row['ma'] - slope * row['mp'],
            'n': row['n'],
        }
    return fits


def load_slope_corrections(mode='classic', min_n=SLOPE_MIN_N, verbose=True):
    """Trusted shrinkage fits for pool building, printed for inspection.

    Returns:
        {source: {position: (slope, intercept)}} — apply with
        apply_pool_shrinkage
    """
    fits = position_slopes(mode=mode, min_n=min_n)
    corrections = {source: {pos: (f['slope'], f['intercept'])
                            for pos, f in positions.items()}
                   for source, positions in fits.items()}

    if verbose:
        if not corrections:
            print(f"Shrinkage: no trusted {mode} slope fits yet "
                  f"(need n >= {min_n} graded matched rows per "
                  f"source-position) — projections unchanged")
        else:
            print(f"Classic shrinkage fits from accuracy DB "
                  f"(winner's-curse correction, n >= {min_n}):")
            for source, positions in sorted(corrections.items()):
                parts = [f"{pos} x{slope:.2f}{intercept:+.1f}"
                         for pos, (slope, intercept) in
                         sorted(positions.items())]
                print(f"  {source}: " + ', '.join(parts))
    return corrections


def apply_pool_shrinkage(pool, corrections):
    """Shrink pool projections toward each position's fitted mean.

    Mutates each pool entry's 'projection' in place where the entry's
    own (source, position) has a trusted fit: projection =
    slope * projection + intercept. Entries without a fit (kicker_model
    rows, csv rows, thin positions) are untouched.

    Args:
        pool: Player dicts from build_player_pool (position, source)
        corrections: {source: {position: (slope, intercept)}} from
                     load_slope_corrections

    Returns:
        Number of projections shrunk
    """
    shrunk = 0
    for entry in pool:
        fit = (corrections.get(entry.get('source'), {})
               .get(entry.get('position')))
        if fit is None:
            continue
        slope, intercept = fit
        entry['projection'] = round(slope * entry['projection'] + intercept, 2)
        shrunk += 1
    return shrunk


# --- Thin-board discount (showdown) --------------------------------------
#
# The salary-curve fallback prices every unlisted player like a
# league-average starter, which is only honest when the board is thin
# TEMPORARILY. Season history (nfl_accuracy.db): when DFF matched
# >= 55% of the slate pool, showdown lineups are unbiased (+6 avg over
# 27 graded contests, noisy both ways). When DFF matched < 55% — the
# season's thin boards, n=8 (incl. 2/58, 0/58 and 12/57 weeks) — the
# DFF optimal lineups over-projected by +34 on average, with the four
# worst misses of the season (+43 GB-run thin week, +55 GB@LAR with a
# scratched curve-ghost captain, +60 on an 0%-match slate, +45 CIN@WAS).
#
# Least-squares on those 8 contests (sum actual - sum matched-player
# projections, divided by the fallback-player projection mass) says the
# curve rows deliver k = 0.50 of their projected value on thin boards
# — so the discount halves them, which changes the argmax exactly
# where it must (the GB@LAR chalk loved the curve-ghosted run game at
# full price; at half price the MILP pivots away).
#
# Showdown-only by design: classic thin boards are noisy in both
# directions (+30 and +3.4 on the two thinnest) and the classic
# winner's-curse shrinkage already runs there.

THIN_BOARD_MAX_RATE = 0.55  # pool fraction that must be real-board-sourced
THIN_BOARD_DISCOUNT = 0.50   # fitted multiplier on salary-curve rows

FALLBACK_SOURCES = {'fallback'}  # 'kicker_model' is our own honest flat prior


def apply_thin_board_discount(pool, max_rate=THIN_BOARD_MAX_RATE,
                              discount=THIN_BOARD_DISCOUNT, verbose=True):
    """Halve salary-curve projections when the board matched too few players.

    The pool's real-board rate is the fraction of entries whose
    projection came from a scrape/CSV/model (NOT the salary fallback).
    Below max_rate the fallback rows are scaled by the fitted discount
    — a no-op at or above the threshold (real boards are unbiased).

    Returns:
        (real_board_rate, n_discounted)
    """
    if not pool:
        return 1.0, 0
    real = sum(1 for p in pool if p.get('source') not in FALLBACK_SOURCES)
    rate = real / len(pool)
    if rate >= max_rate:
        return rate, 0

    discounted = 0
    for entry in pool:
        if entry.get('source') in FALLBACK_SOURCES:
            entry['projection'] = round(
                entry['projection'] * discount, 2)
            discounted += 1
    if verbose and discounted:
        print(f"Thin-board discount: only {real}/{len(pool)} players "
              f"board-matched ({rate:.0%} < {max_rate:.0%}) — {discounted} "
              f"salary-curve projections scaled x{discount:.2f} "
              f"(thin-board curve rows deliver ~half their curve value)")
    return rate, discounted


# --- Game-total discount (showdown) ---------------------------------------
#
# Fantasy scoring scales with the game's scoring environment, and the
# raw projections implicitly assume a high one: fitting
# actual/projected (raw DFF chalk build, rebuilt from saved rows) on
# the 26 real-board graded showdowns against each game's ACTUAL total
# gives
#
#     r = 0.370 + 0.0124 * total        (r = 1 at total ~ 51)
#
# so a 42-total slate over-projects ~11% and a 29-total grinder ~27%.
# Individually noisy (r spans 0.5-1.5 at any total), but the slope is
# strong and the two recent low-total grinders (KC@LAR 27 -> +50
# over-projection, DEN@PIT 32) are exactly the tail it corrects.
#
# The total comes from --game-total (read from the expert articles
# each week — no public odds API on ESPN's free endpoints), applied
# uniformly to the single-game showdown pool: a calibration-honesty
# feature (displayed totals and MAE), not an argmax-changer, and it
# compounds with the thin-board discount, which targets a distinct
# bias. The fallback 'source' is exempt (raw curve yardstick).

GAME_TOTAL_INTERCEPT = 0.370
GAME_TOTAL_SLOPE = 0.0124
GAME_TOTAL_MIN = 0.60   # clamp: never scale below 0.60x (extreme grinders)
GAME_TOTAL_MAX = 1.15   # clamp: never scale above 1.15x (extreme shootouts)


def game_total_multiplier(total, intercept=GAME_TOTAL_INTERCEPT,
                          slope=GAME_TOTAL_SLOPE):
    """The multiplier implied by a game's (implied or actual) total.

    Fitted on the 26 real-board graded showdowns; r = 1 at total ~ 51,
    clamped to [GAME_TOTAL_MIN, GAME_TOTAL_MAX].
    """
    return max(GAME_TOTAL_MIN, min(GAME_TOTAL_MAX,
                                   intercept + slope * total))


def apply_game_total_discount(pool, game_total, verbose=True):
    """Scale the pool's projections by the game's scoring environment.

    Args:
        pool: Player dicts (mutated: 'projection' scaled)
        game_total: The game's over/under (pre-game) — from --game-total;
                    None is a no-op (the feature only runs when the
                    total is known)
        verbose: Print the adjustment

    Returns:
        The multiplier applied (1.0 when no-op)
    """
    if game_total is None:
        return 1.0
    multiplier = game_total_multiplier(game_total)
    for entry in pool:
        entry['projection'] = round(entry['projection'] * multiplier, 2)
    if verbose:
        print(f"Game-total discount: total {game_total:.1f} -> "
              f"projections scaled x{multiplier:.2f} "
              f"(fitted r = {GAME_TOTAL_INTERCEPT} + "
              f"{GAME_TOTAL_SLOPE} * total, r=1 at ~51)")
    return multiplier