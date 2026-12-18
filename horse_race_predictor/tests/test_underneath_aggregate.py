"""Tests for horse_race_predictor/underneath_aggregate.py - the rank-2/3
aggregate reference. Uses the temp DB via HRP_DB_PATH (set by conftest.py).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import db  # noqa: E402
import accuracy  # noqa: E402
import derived  # noqa: E402
import underneath_aggregate as ua  # noqa: E402
from race import Entry  # noqa: E402


def _setup_race(entries, picks, results, race_number):
    db.init_db()
    class _R:
        track_code = "TST"
        race_number = 1
        race_date = "2026-12-17"
        post_time = ""
        distance = ""
        surface = ""
        race_type = ""
    _R.race_number = race_number
    race_id = db.save_race(_R())
    db.save_entries(race_id, [e.to_dict() if isinstance(e, Entry) else e for e in entries])
    by_src = {}
    for p in picks:
        by_src.setdefault(p["source"], []).append(p)
    for src, ps in by_src.items():
        db.save_picks(race_id, src, ps)
    db.save_results(race_id, results)
    return race_id


def _entries():
    return [
        Entry("1", "Speed Star", morning_line_odds=3.0, post_position=1),
        Entry("2", "Lazy Day", morning_line_odds=5.0, post_position=2),
        Entry("3", "Midnight Run", morning_line_odds=8.0, post_position=3),
        Entry("4", "Long Shot Lou", morning_line_odds=20.0, post_position=4),
    ]


def test_underneath_points_pick_rank2_tier_not_consensus():
    """Three ballots: the underneath aggregate must ignore rank-1 votes
    entirely and pick the horse the panel parked at rank 2/3, not the
    consensus horse."""
    picks = [
        # Panel's consensus is Speed Star (3 firsts) - worth zero here.
        {"source": "A", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "A", "horse_name": "Midnight Run", "program_number": "3", "rank": 2},
        {"source": "B", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "B", "horse_name": "Midnight Run", "program_number": "3", "rank": 2},
        {"source": "C", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "C", "horse_name": "Midnight Run", "program_number": "3", "rank": 3},
    ]
    out = ua.predict(_entries(), picks)
    assert len(out) == 1
    # Midnight Run: 3 + 3 + 1 = 7 underneath points, nobody else scores.
    assert out[0]["horse_name"] == "Midnight Run"
    assert out[0]["rank"] == 1 and out[0]["source"] == ua.SOURCE_NAME


def test_abstains_below_min_sources():
    """Two ballots with rank-2/3 mentions -> abstain (small panels are noise)."""
    picks = [
        {"source": "A", "horse_name": "Lazy Day", "program_number": "2", "rank": 1},
        {"source": "A", "horse_name": "Midnight Run", "program_number": "3", "rank": 2},
        {"source": "B", "horse_name": "Lazy Day", "program_number": "2", "rank": 1},
        {"source": "B", "horse_name": "Midnight Run", "program_number": "3", "rank": 3},
    ]
    assert ua.predict(_entries(), picks) == []


def test_rank2_beats_rank3_and_price_tiebreak():
    """Points first (rank-2 = 3 > rank-3 = 1); on a points tie, the rank-2
    count decides; rank-1 votes and deep mentions score nothing."""
    picks = [
        {"source": "A", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "A", "horse_name": "Lazy Day", "program_number": "2", "rank": 2},
        {"source": "B", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "B", "horse_name": "Lazy Day", "program_number": "2", "rank": 3},
        {"source": "C", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "C", "horse_name": "Midnight Run", "program_number": "3", "rank": 3},
        # Deep (rank 4) and unranked mentions must not vote.
        {"source": "A", "horse_name": "Long Shot Lou", "program_number": "4", "rank": 4},
        {"source": "B", "horse_name": "Long Shot Lou", "program_number": "4", "rank": None},
    ]
    out = ua.predict(_entries(), picks)
    # Lazy Day 3+1=4 pts beats Midnight Run 1 pt; Long Shot Lou 0.
    assert out[0]["horse_name"] == "Lazy Day"


def test_non_expert_sources_do_not_vote():
    """Baselines, consensus, common_underneath, and a stored
    underneath_aggregate row must not feed the aggregate."""
    picks = [
        {"source": "A", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "A", "horse_name": "Lazy Day", "program_number": "2", "rank": 2},
        {"source": "B", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "B", "horse_name": "Lazy Day", "program_number": "2", "rank": 2},
        {"source": "C", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "C", "horse_name": "Lazy Day", "program_number": "2", "rank": 2},
        # Three non-expert rank-2 mentions for Midnight Run - must not count.
        {"source": "mlo_favorite", "horse_name": "Midnight Run", "program_number": "3", "rank": 2},
        {"source": "consensus", "horse_name": "Midnight Run", "program_number": "3", "rank": 2},
        {"source": "common_underneath", "horse_name": "Midnight Run", "program_number": "3", "rank": 2},
        {"source": "underneath_aggregate", "horse_name": "Midnight Run", "program_number": "3", "rank": 2},
    ]
    out = ua.predict(_entries(), picks)
    assert out[0]["horse_name"] == "Lazy Day"  # 9 pts, not Midnight Run


def test_save_derived_writes_and_accuracy_scores_it(race_number=10):
    """save_derived persists the reference as a rank-1 pick row; the accuracy
    pass scores it like any source, and its ballot does not contaminate the
    consensus aggregate."""
    entries = _entries()
    picks = [
        {"source": "A", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "A", "horse_name": "Midnight Run", "program_number": "3", "rank": 2},
        {"source": "B", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "B", "horse_name": "Midnight Run", "program_number": "3", "rank": 2},
        {"source": "C", "horse_name": "Speed Star", "program_number": "1", "rank": 1},
        {"source": "C", "horse_name": "Lazy Day", "program_number": "2", "rank": 3},
    ]
    results = [
        {"program_number": "3", "horse_name": "Midnight Run", "finish_position": 1,
         "win_payoff": 10.0},
        {"program_number": "1", "horse_name": "Speed Star", "finish_position": 2},
    ]
    race_id = _setup_race(entries, picks, results, race_number)
    res = derived.save_derived(race_id)

    stored = db.get_picks(race_id, ua.SOURCE_NAME)
    assert len(stored) == 1
    assert stored[0]["horse_name"] == "Midnight Run"
    assert res["underneath_aggregate"][0]["horse_name"] == "Midnight Run"

    # Consensus must still be Speed Star (the expert first-vote pick) -
    # the underneath row must not have voted in the aggregate.
    assert db.get_picks(race_id, "consensus")[0]["horse_name"] == "Speed Star"

    snaps = accuracy.run_accuracy_checks(race_id)
    by_src = {s["source"]: s for s in snaps}
    assert by_src[ua.SOURCE_NAME]["top_pick"] == "Midnight Run"
    assert by_src[ua.SOURCE_NAME]["hit_win"] == 1
    assert by_src["consensus"]["top_pick"] == "Speed Star"
    assert by_src["consensus"]["hit_win"] == 0
