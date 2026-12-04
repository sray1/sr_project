"""
NFL DFS analyzer: main entry point for lineup generation.

Supports both DraftKings NFL contest formats:
- Showdown (single game): 1 Captain + 5 FLEX, pulp MILP optimizer
- Classic (Sunday main slate): 1 QB/2 RB/3 WR/1 TE/1 FLEX/1 DST, pydfs optimizer

Usage:
    python nfl_dfs_optimizer/analyzer.py                          # auto mode
    python nfl_dfs_optimizer/analyzer.py --mode showdown
    python nfl_dfs_optimizer/analyzer.py --mode classic --stack qb2
    python nfl_dfs_optimizer/analyzer.py --contest-id 12345678
    python nfl_dfs_optimizer/analyzer.py --csv my_projections.csv --lineups 3
    python nfl_dfs_optimizer/analyzer.py --compare              # per-source comparison
"""

import argparse
from datetime import datetime, timezone, timedelta

from contest_detector import ContestType, detect_contest_type, get_contest_info, display_contest_info
from calibration import apply_corrections, load_corrections
from dk_client import (fetch_nfl_contests, select_showdown_contest,
                      select_main_slate_contest, fetch_draftables, show_contest_details)
from player_builder import (build_player_pool, build_pydfs_players,
                            build_auto_exclusions)
from projections import (get_player_projections, display_projection_sources)
from showdown_optimizer import generate_showdown_lineups, validate_lineup as validate_showdown
from classic_optimizer import (generate_classic_lineups, lineup_to_dict,
                                validate_classic_lineup, STACK_RULES)
from utils import run_and_save

ET = timezone(timedelta(hours=-5))


def print_showdown_lineup(lineup, rank):
    """Pretty-print one showdown lineup."""
    captain = lineup['captain']
    print(f"\nLineup {rank}: {lineup['total_projection']:.2f} projected | "
          f"${lineup['total_salary']:,.0f} salary")

    print(f"  CPT  {captain['name']:<25} {captain['team']:<5} "
          f"${captain['salary'] * 1.5:>8,.0f}  "
          f"{lineup['captain_cap_projection']:>6.2f} proj")

    for player in lineup['flex']:
        value = player['projection'] / (player['salary'] / 1000) if player['salary'] else 0
        print(f"  FLEX {player['name']:<25} {player['team']:<5} "
              f"${player['salary']:>8,.0f}  {player['projection']:>6.2f} proj "
              f"({value:.2f}x)")


def print_classic_lineup(lineup_dict, rank):
    """Pretty-print one classic lineup."""
    print(f"\nLineup {rank}: {lineup_dict['total_projection']:.2f} projected | "
          f"${lineup_dict['total_salary']:,.0f} salary")

    for player in lineup_dict['players']:
        value = (player['projection'] / (player['salary'] / 1000)
                 if player['salary'] else 0)
        opponent = f"  {player['opponent']}" if player.get('opponent') else ''
        print(f"  {player['lineup_position']:<5} {player['name']:<25} "
              f"{player['team']:<5} ${player['salary']:>8,.0f}  "
              f"{player['projection']:>6.2f} proj ({value:.2f}x){opponent}")


def _print_flagship(lineups):
    """Mark the DB-corrected flagship single-entry pick (see flagship.py)."""
    from flagship import (MIN_SNAPSHOTS, captain_rank_stats,
                          flagship_pick)
    stats = captain_rank_stats()
    pick = flagship_pick(lineups, stats)
    if pick is None:
        print(f"\nFlagship: no trusted retro-grade stats yet (need "
              f"{MIN_SNAPSHOTS} graded snapshots per build rank) — "
              "chalk order stands")
        return
    index, gain = pick
    lineup = lineups[index]
    print(f"\n* FLAGSHIP single-entry pick: Lineup {index + 1} "
          f"({lineup['captain']['name']} CPT) — DB retro-grade says this "
          f"build rank outperforms its projection by "
          f"{gain:+.1f} pts vs the chalk #1 build")


def select_contest(args):
    """Select the contest to analyze based on CLI args.

    Returns:
        (contest, mode) where mode is 'showdown' or 'classic'
    """
    contests = fetch_nfl_contests()
    if not contests:
        print("ERROR: No NFL contests found (off-season or API unavailable)")
        return None, None

    if args.contest_id:
        contest = next((c for c in contests if c.contest_id == args.contest_id), None)
        if not contest:
            print(f"ERROR: Contest {args.contest_id} not found in upcoming NFL contests")
            return None, None
        mode = 'showdown' if (detect_contest_type(contest.name) == ContestType.SHOWDOWN
                               or args.mode == 'showdown') else 'classic'
        return contest, mode

    # Auto mode: main slate on Sundays, showdown otherwise
    mode = args.mode
    if mode == 'auto':
        today_et = datetime.now(ET)
        mode = 'classic' if today_et.weekday() == 6 else 'showdown'

    if mode == 'showdown':
        contest = select_showdown_contest(contests)
    else:
        contest = select_main_slate_contest(contests)

    if not contest:
        print(f"ERROR: No {'showdown' if mode == 'showdown' else 'main-slate classic'} "
              f"contest available")
        return None, None

    return contest, mode


def prepare_contest(args):
    """Shared prologue: contest selection, details, draftables fetch.

    Returns:
        (contest, mode, draftables) or (None, None, None) on failure
    """
    contest, mode = select_contest(args)
    if not contest:
        return None, None, None

    print(f"Selected contest: {contest.name}")
    show_contest_details(contest)
    print()

    print(f"Fetching draftables for draft group {contest.draft_group_id}...")
    draftables = fetch_draftables(contest.draft_group_id)
    print(f"Found {len(draftables)} draftable entries")

    return contest, mode, draftables


def run_analysis(args, contest=None, mode=None, draftables=None):
    """Main pipeline: contest -> draftables -> projections -> lineups."""
    if contest is None:
        contest, mode, draftables = prepare_contest(args)
        if not contest:
            return

    player_projections = get_player_projections(
        draftables, csv_path=args.csv, week=args.week,
        allow_scrape=not args.no_scrape,
        kicker_model=not args.no_kicker_model)

    if args.calibrate:
        corrections = load_corrections()
        if corrections:
            n_corrected = apply_corrections(player_projections, draftables,
                                            corrections)
            print(f"Calibration: {n_corrected} projections adjusted")

    pool = build_player_pool(draftables, player_projections,
                             drop_backup_qbs=not args.keep_backup_qbs,
                             drop_unprojected_wrs=not args.keep_deep_wrs,
                             drop_nonstarter_kickers=not args.keep_punters,
                             drop_min_salary_punts=not args.keep_punts,
                             drop_backup_rbs=not args.keep_backup_rbs,
                             exclude=build_auto_exclusions(
                                 draftables, args.exclude,
                                 allow_scrape=not args.no_scrape,
                                 include_espn_injuries=(
                                     not args.no_injury_guard)))
    display_projection_sources(player_projections, pool)
    print(f"\nPlayer pool: {len(pool)} players "
          f"(deduped, min salary, active only)")

    # Doubtful/Questionable slate players stay in the pool but get a note
    # (ESPN official report — same fetch the Out/IR guard used)
    if not args.no_injury_guard and not args.no_scrape:
        from injury_guard import espn_injury_notes
        notes = espn_injury_notes(draftables, allow_scrape=True)
        if notes:
            shown = '; '.join(notes[:8])
            more = f' (+{len(notes) - 8} more)' if len(notes) > 8 else ''
            print(f"Injury guard (Q/D, still in pool): {shown}{more}")

    # Classic winner's-curse shrinkage: the DB's fitted slopes compress
    # the board's studs toward each position's mean before optimizing
    # (see calibration.position_slopes) — showdown pools show no tilt,
    # so the correction is classic-only.
    if mode == 'classic' and not args.no_shrinkage:
        from calibration import (apply_pool_shrinkage,
                                  load_slope_corrections)
        corrections = load_slope_corrections()
        if corrections:
            shrunk = apply_pool_shrinkage(pool, corrections)
            print(f"Shrinkage: {shrunk} pool projections compressed "
                  f"toward their position means")

    # Showdown-only pool refinements:
    if mode == 'showdown':
        # Thin-board discount: when the board matched < 55% of the pool,
        # the salary-curve rows deliver ~half their curve value (fitted
        # on the season's 8 thin boards — see calibration.py); halving
        # them pivots the argmax off curve-ghosted studs.
        if not args.no_thin_board:
            from calibration import apply_thin_board_discount
            apply_thin_board_discount(pool)

        # Game-total discount: scale projections by the slate's scoring
        # environment (fitted: r = 0.370 + 0.0124 * total on real boards;
        # --game-total comes from the week's expert articles — no public
        # odds API). No-op when the total isn't given.
        if args.game_total:
            from calibration import apply_game_total_discount
            apply_game_total_discount(pool, args.game_total)

        # Q/D captain guard: Questionable/Doubtful players stay in the
        # pool but never captain — the 1.5x multiplies a scratch to a
        # literal zero (GB@LAR week 12: a Q-tagged Jacobs captained a
        # build and never dressed).
        banned = []
        if not args.no_captain_guard:
            from injury_guard import espn_injury_qd
            qd = espn_injury_qd(pool, allow_scrape=not args.no_scrape)
            banned = [p['player_id'] for p in pool
                      if (p['name'], p.get('team')) in qd]
            if banned:
                names = ', '.join(f"{n} ({t})" for n, t in qd
                                  if (n, t) in {(p['name'], p.get('team'))
                                            for p in pool})
                print(f"Captain guard: {len(banned)} Q/D player(s) kept out "
                      f"of the captain slot (still FLEX-eligible): {names}")

    # Optimize
    if mode == 'showdown':
        lineups = generate_showdown_lineups(
            pool, n_lineups=args.lineups, allow_dst_captain=not args.no_dst_captain,
            unique_captains=args.unique_captains,
            banned_captains=banned or None)

        print(f"\n{'=' * 70}")
        print(f"OPTIMAL SHOWDOWN LINEUPS ({len(lineups)})"
              + (" — CAPTAIN DIVERSITY MODE: every lineup has a different "
                 "captain" if args.unique_captains else ""))
        print(f"{'=' * 70}")

        for rank, lineup in enumerate(lineups, 1):
            print_showdown_lineup(lineup, rank)
            violations = validate_showdown(lineup)
            if violations:
                print(f"  RULE VIOLATIONS: {violations}")

        if not lineups:
            print("No feasible lineups found — check the player pool and filters")
        elif args.unique_captains and not args.no_flagship:
            _print_flagship(lineups)
    else:
        pydfs_players = build_pydfs_players(pool)
        lineups = generate_classic_lineups(
            pydfs_players, n_lineups=args.lineups, stack_rule=args.stack)

        print(f"\n{'=' * 70}")
        print(f"OPTIMAL CLASSIC LINEUPS ({len(lineups)}) — stack rule: {args.stack}")
        print(f"{'=' * 70}")

        for rank, lineup in enumerate(lineups, 1):
            lineup_dict = lineup_to_dict(lineup)
            print_classic_lineup(lineup_dict, rank)
            violations = validate_classic_lineup(lineup_dict)
            if violations:
                print(f"  RULE VIOLATIONS: {violations}")

        if not lineups:
            print("No feasible lineups found — check stack rule and player pool")


def parse_args():
    parser = argparse.ArgumentParser(description="NFL DFS lineup optimizer (DraftKings)")
    parser.add_argument('--mode', choices=['auto', 'showdown', 'classic'],
                        default='auto',
                        help="Contest mode (default: auto = classic on Sundays, "
                             "showdown otherwise)")
    parser.add_argument('--contest-id', type=int, default=None,
                        help="Specific DK contest ID (skips auto-selection)")
    parser.add_argument('--csv', default=None,
                        help="Manual projections CSV (name, points columns)")
    parser.add_argument('--week', type=int, default=None,
                        help="NFL week for projection scrapers")
    parser.add_argument('--lineups', type=int, default=5,
                        help="Number of lineups to generate (default 5; "
                             "classic default top-only is 1 with --lineups 1)")
    parser.add_argument('--stack', choices=STACK_RULES, default='qbwr',
                        help="Classic stacking rule (default qbwr: QB + 1 WR/TE)")
    parser.add_argument('--no-scrape', action='store_true',
                        help="Skip web projection scrapers (CSV + fallback only)")
    parser.add_argument('--no-dst-captain', action='store_true',
                        help="Showdown: forbid DST as captain")
    parser.add_argument('--exclude', default=None,
                        help="Comma-separated player names to drop from all "
                             "lineups (backups, injuries): "
                             "\"--exclude 'Tommy DeVito, Seahawks DST'\"")
    parser.add_argument('--keep-backup-qbs', action='store_true',
                        help="Do NOT auto-drop backup QBs (default: keep only "
                             "each team's top-salaried QB)")
    parser.add_argument('--keep-deep-wrs', action='store_true',
                        help="Do NOT auto-drop WRs that no projection source "
                             "lists (default: drop fallback-only WRs - practice "
                             "squad / WR4+ players DK still shows on the slate)")
    parser.add_argument('--keep-punters', action='store_true',
                        help="Do NOT auto-drop kickers who are not their "
                             "team's active placekicker (default: punters and "
                             "practice-squad kickers - which DK lists under K "
                             "at the same salary - are dropped via the ESPN "
                             "roster API)")
    parser.add_argument('--keep-punts', action='store_true',
                        help="Do NOT auto-drop salary <= $400 skill players "
                             "no projection source gives >= 4 points "
                             "(default: the punt ban is on — season history "
                             "has 6+ straight weeks of $300 punts recording "
                             "literal zeros)")
    parser.add_argument('--keep-backup-rbs', action='store_true',
                        help="Do NOT drop backup/3rd-string RBs (default: the "
                             "RB depth filter is on — a pool RB survives only "
                             "as a top-2 ESPN depth-chart rank (pool-present) "
                             "or a top-2 DK salary of his team; the salary-"
                             "curve fallback prices role-less RBs like "
                             "starters on thin-board weeks)")
    parser.add_argument('--no-injury-guard', action='store_true',
                        help="Do NOT exclude players ESPN's official injury "
                             "report lists as Out/IR (default: the guard is "
                             "on — DFF's board and DK's status flag lag team "
                             "announcements)")
    parser.add_argument('--no-shrinkage', action='store_true',
                        help="Opt out of the classic winner's-curse "
                             "shrinkage (default: projections are "
                             "compressed toward each position's fitted mean "
                             "before optimizing classic lineups — see "
                             "calibration.position_slopes)")
    parser.add_argument('--no-flagship', action='store_true',
                        help="Opt out of the DB-corrected flagship "
                             "single-entry marker on captain-diversity "
                             "builds (default: retro-graded rank "
                             "corrections mark the recommended build — "
                             "see flagship.py)")
    parser.add_argument('--game-total', type=float, default=None,
                        help="The slate game's over/under (showdown): "
                             "scales projections by the fitted "
                             "scoring-environment relationship "
                             "(r = 0.370 + 0.0124 * total, r=1 at ~51). "
                             "No public odds API exists, so take the "
                             "number from the week's expert articles. "
                             "Default: no adjustment")
    parser.add_argument('--no-thin-board', action='store_true',
                        help="Opt out of the thin-board discount (default: "
                             "when the projection board matches < 55%% of the "
                             "showdown pool, salary-curve projections are "
                             "halved — fitted on the season's thin boards, "
                             "where the curve over-projected by +34 avg)")
    parser.add_argument('--no-captain-guard', action='store_true',
                        help="Opt out of the Q/D captain guard (default: "
                             "Questionable/Doubtful players stay in the pool "
                             "but never captain — a scratched Q captain "
                             "multiplies to a literal zero)")
    parser.add_argument('--compare', action='store_true',
                        help="Compare optimal lineups across ALL projection "
                             "sources (DailyFantasyFuel, BlueCollarDFS, CSV, "
                             "fallback) instead of the single-pipeline run")
    parser.add_argument('--no-kicker-model', action='store_true',
                        help="Opt out of the flat-prior kicker model "
                             "(see kicker_model.py). By default every "
                             "kicker gets the same 7.91-point projection "
                             "— board and salary-curve "
                             "kicker values both proved less accurate")
    parser.add_argument('--calibrate', action='store_true',
                        help="Adjust projections by each source's "
                             "per-position bias from the accuracy DB "
                             "(n >= 30 graded rows per source-position); "
                             "see calibration.py")
    parser.add_argument('--unique-captains', action='store_true',
                        help="Showdown: every lineup gets a DIFFERENT "
                             "captain (the optimal lineup per captain "
                             "candidate, instead of near-duplicate lineups)")
    return parser.parse_args()


def main():
    args = parse_args()
    if args.mode == 'classic' and args.lineups == 5 and not args.contest_id:
        args.lineups = 1  # classic defaults to top lineup only

    def _run():
        contest, mode, draftables = prepare_contest(args)
        if not contest:
            return
        if args.compare:
            from comparison import run_comparison
            run_comparison(args, contest, mode, draftables)
        else:
            run_analysis(args, contest, mode, draftables)

    prefix = 'nfl_dfs_analysis_'
    run_and_save(_run, prefix=prefix, output_dir='output')


if __name__ == "__main__":
    main()