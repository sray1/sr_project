"""
Derived pick sources for Horse Race Predictor.

Recomputes the sources derived from expert ballots for a stored race:
  - consensus: consensus.aggregate over expert picks only (baselines and
    other derived sources are excluded from the aggregation, matching the
    manual-flow convention: expert sentiment only).
  - common_underneath: the deepest horse common to all expert ballots
    (see common_underneath.py); saved only when it plays.
  - underneath_aggregate: the consensus of the panel's rank-2/3 tier (see
    underneath_aggregate.py); saved only when it plays (>= 3 ballots).

save_derived(race_id) is the single code path for all three, so the manual
record flow and `predictor.py derive` stay in sync, and historical races
can be backfilled from picks that predate their results (no look-ahead).

Consensus is only re-saved when an expert best pick resolves (a race
whose expert picks all fail to match entries keeps whatever consensus
row is already on record rather than being wiped).
"""

import db
import common_underneath as cu
import consensus as consensus_mod
import underneath_aggregate as ua


def save_derived(race_id):
    """Recompute + save consensus and the two underneath references.

    Returns a dict:
      {race_id, num_experts, consensus: best_pick row or None,
       common_underneath: pick list (0 or 1 picks),
       underneath_aggregate: pick list (0 or 1 picks)}
    """
    entries = db.get_entries(race_id)
    picks = db.get_picks(race_id)
    expert = [p for p in picks if p.get("source") not in cu.NON_EXPERT_SOURCES]
    result = {
        "race_id": race_id,
        "num_experts": len({p["source"] for p in expert}),
        "consensus": None,
        "common_underneath": [],
        "underneath_aggregate": [],
    }
    if not expert:
        return result

    agg = consensus_mod.aggregate(entries, expert)
    if agg["best_pick"]:
        b = agg["best_pick"]
        db.save_picks(race_id, "consensus", [{
            "source": "consensus",
            "horse_name": b["horse_name"],
            "program_number": b["program_number"],
            "rank": 1,
            "comment": "",
        }])
        result["consensus"] = b

    underneath = cu.predict(entries, picks)  # filters non-experts internally
    if underneath:
        db.save_picks(race_id, cu.SOURCE_NAME, underneath)
        result["common_underneath"] = underneath

    under_agg = ua.predict(entries, picks)  # filters non-experts internally
    if under_agg:
        db.save_picks(race_id, ua.SOURCE_NAME, under_agg)
        result["underneath_aggregate"] = under_agg
    return result