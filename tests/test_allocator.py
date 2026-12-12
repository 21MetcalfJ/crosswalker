"""Tests for per-candidate proportional absentee allocation."""

import pandas as pd
import pytest

from crosswalker.allocator import (
    compute_absentee_allocation,
    _hamilton_round,
    _is_total_col,
)


# ---------------------------------------------------------------------------
# Hamilton rounding unit tests
# ---------------------------------------------------------------------------

def test_hamilton_round_basic():
    """Floor + distribute remainder to largest remainders."""
    # 100 split 3 ways: 41.667, 33.333, 25.000
    raw = [41.667, 33.333, 25.000]
    result = _hamilton_round(raw, 100)
    assert result == [42, 33, 25]
    assert sum(result) == 100


def test_hamilton_round_no_remainder():
    """Clean division needs no remainder distribution."""
    result = _hamilton_round([30.0, 30.0, 30.0], 90)
    assert result == [30, 30, 30]
    assert sum(result) == 90


def test_hamilton_round_zero_total():
    """Zero target returns all zeros."""
    result = _hamilton_round([0.0, 0.0, 0.0], 0)
    assert result == [0, 0, 0]


def test_hamilton_round_tie_broken_by_raw_value():
    """Equal remainders broken by descending raw value."""
    result = _hamilton_round([50.0, 50.0], 100)
    assert result == [50, 50]

    # 101 split 50/50: raw = [50.5, 50.5] → both remainder 0.5
    result = _hamilton_round([50.5, 50.5], 101)
    assert sum(result) == 101
    assert sorted(result, reverse=True) == [51, 50]


def test_hamilton_round_single_precinct():
    """Single precinct gets the full total."""
    result = _hamilton_round([100.0], 100)
    assert result == [100]


# ---------------------------------------------------------------------------
# Total-column heuristic
# ---------------------------------------------------------------------------

def test_total_col_detection():
    assert _is_total_col("G24PreT") is True
    assert _is_total_col("votes_total") is True
    assert _is_total_col("housetot") is True
    assert _is_total_col("G24PreTot") is True
    assert _is_total_col("G24PreD") is False
    assert _is_total_col("votes_dem") is False


# ---------------------------------------------------------------------------
# Per-candidate allocation integration tests
# ---------------------------------------------------------------------------

def test_per_candidate_allocation():
    """Each candidate column is allocated using its OWN in-person shares."""
    abs_df = pd.DataFrame({
        "county": ["WAKE"],
        "precinct_report": ["Absentee"],
        "votes_dem": [100],
        "votes_rep": [50],
    })
    ed_df = pd.DataFrame({
        "county": ["WAKE", "WAKE"],
        "effective_pct": ["A", "B"],
        "votes_dem": [300, 100],  # A gets 75% of DEM
        "votes_rep": [200, 200],  # A gets 50% of REP
    })

    alloc = compute_absentee_allocation(
        abs_df, ed_df, ["votes_dem", "votes_rep"],
    )

    assert len(alloc) == 2
    row_a = alloc[alloc["effective_pct"] == "A"].iloc[0]
    row_b = alloc[alloc["effective_pct"] == "B"].iloc[0]

    # DEM (100): A share = 300/400 = 0.75 → 75, B share = 100/400 = 0.25 → 25
    assert row_a["votes_dem"] == 75
    assert row_b["votes_dem"] == 25
    assert alloc["votes_dem"].sum() == 100

    # REP (50): A share = 200/400 = 0.50 → 25, B share = 200/400 = 0.50 → 25
    assert row_a["votes_rep"] == 25
    assert row_b["votes_rep"] == 25
    assert alloc["votes_rep"].sum() == 50


def test_allocation_differs_from_total_proportional():
    """Verify per-candidate gives DIFFERENT results than total-proportional.

    With total-proportional: A total ED = 500, B total ED = 300,
    shares would be A=0.625, B=0.375 applied uniformly.
    Per-candidate: DEM shares = 0.75/0.25, REP shares = 0.50/0.50.
    The DEM allocation to A must be higher than total-proportional would give.
    """
    abs_df = pd.DataFrame({
        "county": ["WAKE"],
        "precinct_report": ["Absentee"],
        "votes_dem": [100],
        "votes_rep": [50],
    })
    ed_df = pd.DataFrame({
        "county": ["WAKE", "WAKE"],
        "effective_pct": ["A", "B"],
        "votes_dem": [300, 100],
        "votes_rep": [200, 200],
    })

    alloc = compute_absentee_allocation(
        abs_df, ed_df, ["votes_dem", "votes_rep"],
    )
    row_a = alloc[alloc["effective_pct"] == "A"].iloc[0]

    # Total-proportional would give A: 100 * 0.625 = 62.5 → 63 DEM
    # Per-candidate gives A: 100 * 0.75 = 75 DEM
    assert row_a["votes_dem"] == 75  # NOT 63


def test_allocation_custom_bucket():
    """Only specified bucket precincts receive allocation."""
    abs_df = pd.DataFrame({
        "county": ["WAKE"],
        "precinct_report": ["Absentee"],
        "votes": [100],
    })
    ed_df = pd.DataFrame({
        "county": ["WAKE", "WAKE", "WAKE"],
        "effective_pct": ["A", "B", "C"],
        "votes": [200, 100, 300],
    })

    alloc = compute_absentee_allocation(
        abs_df, ed_df, ["votes"],
        bucket_pcts={"WAKE": ["A", "B"]},
    )

    assert len(alloc) == 2
    assert set(alloc["effective_pct"]) == {"A", "B"}

    # Per-candidate (single col): A = 200/300 * 100 = 66.67, B = 100/300 * 100 = 33.33
    row_a = alloc[alloc["effective_pct"] == "A"].iloc[0]
    row_b = alloc[alloc["effective_pct"] == "B"].iloc[0]
    assert row_a["votes"] == 67
    assert row_b["votes"] == 33
    assert alloc["votes"].sum() == 100


def test_allocation_multiple_absentee():
    """Multiple absentee precincts' results are summed before allocation."""
    abs_df = pd.DataFrame({
        "county": ["WAKE", "WAKE"],
        "precinct_report": ["Mail-In", "Provisional"],
        "votes": [100, 50],
    })
    ed_df = pd.DataFrame({
        "county": ["WAKE"],
        "effective_pct": ["A"],
        "votes": [500],
    })

    alloc = compute_absentee_allocation(abs_df, ed_df, ["votes"])

    assert len(alloc) == 1
    assert alloc.iloc[0]["votes"] == 150


def test_allocation_empty_absentee():
    """No absentee rows produces empty allocation."""
    abs_df = pd.DataFrame(columns=["county", "precinct_report", "votes"])
    ed_df = pd.DataFrame({
        "county": ["WAKE"],
        "effective_pct": ["A"],
        "votes": [500],
    })

    alloc = compute_absentee_allocation(abs_df, ed_df, ["votes"])
    assert alloc.empty


def test_zero_inperson_for_one_candidate_fallback():
    """When a candidate has zero in-person everywhere, fall back to
    total-ballot shares."""
    abs_df = pd.DataFrame({
        "county": ["WAKE"],
        "precinct_report": ["Absentee"],
        "votes_dem": [100],
        "votes_rep": [0],
        "votes_oth": [30],
    })
    ed_df = pd.DataFrame({
        "county": ["WAKE", "WAKE", "WAKE"],
        "effective_pct": ["A", "B", "C"],
        "votes_dem": [300, 200, 100],  # sum = 600
        "votes_rep": [0, 0, 0],        # sum = 0 → fallback
        "votes_oth": [10, 20, 30],     # sum = 60
    })

    alloc = compute_absentee_allocation(
        abs_df, ed_df, ["votes_dem", "votes_rep", "votes_oth"],
    )

    # DEM: per-candidate → A=300/600=50%, B=200/600=33.3%, C=100/600=16.7%
    assert alloc["votes_dem"].sum() == 100
    row_a = alloc[alloc["effective_pct"] == "A"].iloc[0]
    assert row_a["votes_dem"] == 50

    # REP: zero everywhere → fallback to total ED shares
    # Total ED per unit: A=310, B=220, C=130 → sum=660
    # shares: A=310/660=0.4697, B=220/660=0.3333, C=130/660=0.1970
    # But abs_rep = 0, so all allocations should be 0
    assert alloc["votes_rep"].sum() == 0

    # OTH: per-candidate → A=10/60, B=20/60, C=30/60
    assert alloc["votes_oth"].sum() == 30


def test_zero_ed_votes_distributes_evenly():
    """When ALL election-day totals are 0, distribute evenly."""
    abs_df = pd.DataFrame({
        "county": ["WAKE"],
        "precinct_report": ["Absentee"],
        "votes": [90],
    })
    ed_df = pd.DataFrame({
        "county": ["WAKE", "WAKE", "WAKE"],
        "effective_pct": ["A", "B", "C"],
        "votes": [0, 0, 0],
    })

    alloc = compute_absentee_allocation(abs_df, ed_df, ["votes"])
    assert len(alloc) == 3
    assert all(r["votes"] == 30 for _, r in alloc.iterrows())
    assert alloc["votes"].sum() == 90


def test_zero_ed_uneven():
    """Zero ED votes + indivisible count → Hamilton distributes remainder."""
    abs_df = pd.DataFrame({
        "county": ["WAKE"],
        "precinct_report": ["Absentee"],
        "votes": [100],
    })
    ed_df = pd.DataFrame({
        "county": ["WAKE", "WAKE", "WAKE"],
        "effective_pct": ["A", "B", "C"],
        "votes": [0, 0, 0],
    })

    alloc = compute_absentee_allocation(abs_df, ed_df, ["votes"])
    assert alloc["votes"].sum() == 100
    assert sorted(alloc["votes"].tolist(), reverse=True) == [34, 33, 33]


def test_allocation_multi_county():
    """Each county's absentee votes stay within that county's bucket."""
    abs_df = pd.DataFrame({
        "county": ["ALPHA", "BETA"],
        "precinct_report": ["ABS1", "ABS2"],
        "votes": [100, 200],
    })
    ed_df = pd.DataFrame({
        "county": ["ALPHA", "ALPHA", "BETA"],
        "effective_pct": ["A1", "A2", "B1"],
        "votes": [300, 300, 500],
    })

    alloc = compute_absentee_allocation(abs_df, ed_df, ["votes"])

    alpha = alloc[alloc["county"] == "ALPHA"]
    beta = alloc[alloc["county"] == "BETA"]

    assert len(alpha) == 2
    assert alpha["votes"].sum() == 100
    assert set(alpha["votes"].tolist()) == {50}

    assert len(beta) == 1
    assert beta.iloc[0]["votes"] == 200


def test_allocation_all_integer_output():
    """All allocated values must be integers regardless of proportions."""
    abs_df = pd.DataFrame({
        "county": ["WAKE"],
        "precinct_report": ["Absentee"],
        "votes_a": [1000],
        "votes_b": [777],
    })
    ed_df = pd.DataFrame({
        "county": ["WAKE"] * 7,
        "effective_pct": [f"P{i}" for i in range(7)],
        "votes_a": [131, 247, 89, 503, 312, 178, 44],
        "votes_b": [95, 188, 201, 77, 445, 122, 310],
    })

    alloc = compute_absentee_allocation(
        abs_df, ed_df, ["votes_a", "votes_b"],
    )

    for col in ["votes_a", "votes_b"]:
        for v in alloc[col]:
            assert v == int(v), f"{col} has non-integer: {v}"

    assert alloc["votes_a"].sum() == 1000
    assert alloc["votes_b"].sum() == 777


def test_total_column_is_sum_of_candidates():
    """A total column should be the sum of candidate allocations, not
    independently allocated (which would double-count)."""
    abs_df = pd.DataFrame({
        "county": ["WAKE"],
        "precinct_report": ["Absentee"],
        "votes_dem": [100],
        "votes_rep": [60],
        "votes_total": [160],
    })
    ed_df = pd.DataFrame({
        "county": ["WAKE", "WAKE"],
        "effective_pct": ["A", "B"],
        "votes_dem": [300, 100],
        "votes_rep": [100, 300],
        "votes_total": [400, 400],
    })

    alloc = compute_absentee_allocation(
        abs_df, ed_df, ["votes_dem", "votes_rep", "votes_total"],
    )

    row_a = alloc[alloc["effective_pct"] == "A"].iloc[0]
    row_b = alloc[alloc["effective_pct"] == "B"].iloc[0]

    # DEM: A = 300/400 * 100 = 75, B = 100/400 * 100 = 25
    assert row_a["votes_dem"] == 75
    assert row_b["votes_dem"] == 25

    # REP: A = 100/400 * 60 = 15, B = 300/400 * 60 = 45
    assert row_a["votes_rep"] == 15
    assert row_b["votes_rep"] == 45

    # Total: sum of DEM + REP per unit, NOT independently allocated
    assert row_a["votes_total"] == 75 + 15  # = 90
    assert row_b["votes_total"] == 25 + 45  # = 70

    # If it were allocated independently (total ED is 50/50), we'd get
    # 160 * 0.50 = 80 each — which would be WRONG
    assert row_a["votes_total"] != 80


def test_explicit_total_cols_parameter():
    """Caller can explicitly specify which columns are totals."""
    abs_df = pd.DataFrame({
        "county": ["WAKE"],
        "precinct_report": ["Absentee"],
        "G24PreD": [100],
        "G24PreR": [60],
        "G24PreT": [160],
    })
    ed_df = pd.DataFrame({
        "county": ["WAKE", "WAKE"],
        "effective_pct": ["A", "B"],
        "G24PreD": [300, 100],
        "G24PreR": [100, 300],
        "G24PreT": [400, 400],
    })

    alloc = compute_absentee_allocation(
        abs_df, ed_df, ["G24PreD", "G24PreR", "G24PreT"],
        total_cols=["G24PreT"],
    )

    row_a = alloc[alloc["effective_pct"] == "A"].iloc[0]
    assert row_a["G24PreT"] == row_a["G24PreD"] + row_a["G24PreR"]


# ---------------------------------------------------------------------------
# Verification invariants
# ---------------------------------------------------------------------------

def test_verification_invariants():
    """After allocation, three invariants must hold:

    1. For each candidate column, allocated values across units sum to
       the absentee bucket's value.
    2. County-wide totals (in-person + allocation) equal the original
       county-wide totals (in-person + absentee).
    3. Each unit's allocated value >= 0 (allocation only adds).
    """
    abs_df = pd.DataFrame({
        "county": ["WAKE"],
        "precinct_report": ["Absentee"],
        "dem": [250],
        "rep": [180],
        "oth": [45],
    })
    ed_df = pd.DataFrame({
        "county": ["WAKE"] * 5,
        "effective_pct": ["P1", "P2", "P3", "P4", "P5"],
        "dem": [120, 85, 200, 60, 35],
        "rep": [95, 110, 40, 180, 75],
        "oth": [15, 8, 22, 5, 10],
    })
    cols = ["dem", "rep", "oth"]

    alloc = compute_absentee_allocation(abs_df, ed_df, cols)

    # Invariant 1: allocated sums match absentee totals
    for col in cols:
        assert alloc[col].sum() == abs_df[col].iloc[0], (
            f"Invariant 1 failed for {col}"
        )

    # Invariant 2: county totals preserved
    for col in cols:
        original_total = ed_df[col].sum() + abs_df[col].iloc[0]
        final_total = ed_df[col].sum() + alloc[col].sum()
        assert final_total == original_total, (
            f"Invariant 2 failed for {col}"
        )

    # Invariant 3: all allocations non-negative
    for col in cols:
        assert (alloc[col] >= 0).all(), (
            f"Invariant 3 failed for {col}"
        )


def test_a_candidate_whose_name_ends_in_t_is_not_a_total():
    """Jackson County MO, 2026-11-15: ``sldl_35_Michael Scott`` read as a race total took the
    county's whole absentee allocation, ~247,000 votes."""
    for col in ("sldl_35_Michael Scott", "congress_6_Andy Maidment", "Pratt", "Elliott"):
        assert _is_total_col(col) is False
