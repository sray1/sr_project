"""
Underneath-aggregate reference for Horse Race Predictor.

Signal (observed across the 2026 book): when a race's consensus confidence
is low, the winner comes from the panel's underneath tier - horses named at
rank 2 or 3 but never on top. Oaklawn 12/12 was the purest evidence: all
three winners were rank-2/3 ballot horses ($8.40 faded chalk, $11.00, and a
$15.60 that topped nobody's ballot), and the 5/5-unanimous top pick finished
4th. marketwisepicks had all three winners on its ballots and none on top.

Definition, per race - "the consensus of the underneath tier":
  - Expert ballots only (NON_EXPERT_SOURCES filtered out).
  - A rank-2 mention scores PTS_SECOND (3) points, a rank-3 mention scores
    PTS_THIRD (1) - exactly the weights the consensus engine gives those
    slots. Rank-1 mentions score zero: that vote belongs to the consensus,
    not to the underneath tier. Deep mentions (rank 4+) score zero.
  - Pick = the horse with the most underneath points.
  - Ties: more rank-2 mentions first, then the price angle (higher morning
    line wins, mirroring common_underneath), then program number.
  - Plays only when at least MIN_SOURCES expert ballots produced a
    rank-2/3 mention; abstains otherwise (sub-3-ballot panels are noise per
    the book's small-panel rule).

Saved as a pick row (rank 1) by derived.save_derived and scored like any
other source: the reference's whole job is to be graded against the book.
"""

from collections import defaultdict

from race import normalize_horse_name
from consensus import PTS_SECOND, PTS_THIRD, _to_entry, _entries_index, _resolve_pick
from common_underneath import NON_EXPERT_SOURCES

SOURCE_NAME = "underneath_aggregate"

# Underneath sentiment needs spread to mean anything: with two ballots the
# "aggregate" of second choices is just two opinions.
MIN_SOURCES = 3

# Rank -> underneath points. Rank 1 deliberately absent: a first-choice
# vote is consensus territory; counting it here would make this reference
# echo the consensus instead of contrasting with it.
UNDERNEATH_POINTS = {2: PTS_SECOND, 3: PTS_THIRD}


def predict(entries, picks):
    """Return the underneath-aggregate pick for a race, or [] to abstain.

    Args:
        entries: list of Entry objects or dicts (the race's horse list).
        picks:   list of pick dicts - all stored picks for the race
                 (non-expert sources are filtered out here).

    Returns:
        A list of 0 or 1 pick dicts (SOURCE_NAME, rank 1) shaped like the
        other predictors' output, so db.save_picks can store it directly.
    """
    by_prog, by_name = _entries_index(entries)

    key_to_entry = {}
    for e in entries:
        e = _to_entry(e)
        key = f"prog:{e.program_number}" if e.program_number \
            else f"name:{normalize_horse_name(e.horse_name)}"
        key_to_entry[key] = e

    points = defaultdict(float)
    second_votes = defaultdict(int)
    voting_sources = set()
    for p in picks:
        if p.get("source", "?") in NON_EXPERT_SOURCES:
            continue
        rank = p.get("rank")
        pts = UNDERNEATH_POINTS.get(rank)
        if pts is None:
            continue  # rank-1, deep, or unranked mention: no underneath vote
        entry = _resolve_pick(p, by_prog, by_name)
        if entry is None:
            continue
        key = f"prog:{entry.program_number}" if entry.program_number \
            else f"name:{normalize_horse_name(entry.horse_name)}"
        points[key] += pts
        if rank == 2:
            second_votes[key] += 1
        voting_sources.add(p["source"])

    if len(voting_sources) < MIN_SOURCES or not points:
        return []

    def _score(key):
        e = key_to_entry[key]
        mlo = e.morning_line_odds if e.morning_line_odds is not None else -1.0
        # Most underneath points; then most rank-2 mentions; then the
        # higher price (value angle); then program number.
        return (-points[key], -second_votes[key], -mlo, e.program_number or "")

    best_key = sorted(points.keys(), key=_score)[0]
    best = key_to_entry[best_key]
    return [{
        "source": SOURCE_NAME,
        "horse_name": best.horse_name,
        "program_number": best.program_number,
        "rank": 1,
        "comment": "",
    }]
