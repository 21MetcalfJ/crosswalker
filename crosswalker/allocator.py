"""Absentee vote per-candidate proportional allocation.

Absentee/centrally-reported precincts are allocated to other reporting
units using per-candidate proportional allocation.  For each candidate,
the absentee bucket is distributed across the other units in proportion
to that candidate's in-person performance at each unit.  This preserves
the geographic distribution of partisan support shown in the in-person
results, under the assumption that absentee voters in a given area have
similar partisan distributions to their in-person neighbors.

When a county has multiple flagged absentee precincts (e.g. separate
"Early Voting" and "Absentee Mail" buckets) their results are summed
into one combined bucket before allocation.

Uses Hamilton (largest-remainder) rounding so that allocated integer
votes sum exactly to the original absentee totals.
"""

from __future__ import annotations

import logging
import math
import re

import pandas as pd

logger = logging.getLogger(__name__)

# Heuristic for "total" columns: ends with T, Tot, or Total after a
# lowercase-to-uppercase boundary, e.g. G24PreT, votes_total.
#
# 🔑 The bare ``T`` is a capital after a lowercase letter or digit, never any final "t".
# Read case-insensitively it took every candidate whose name ends in t: Jackson County
# MO's ``sldl_35_Michael Scott`` and ``congress_6_Andy Maidment`` (2026-11-15) were each
# treated as a race total and given the whole county's absentee allocation, ~247,000
# votes apiece.
_TOTAL_COL_RE = re.compile(r"(?:(?i:_?tot(?:al)?)|(?<=[a-z0-9])T)$")


def _hamilton_round(raw_values: list[float], target_total: int) -> list[int]:
    """Largest-remainder (Hamilton) rounding.

    Given raw proportional values whose sum approximates ``target_total``,
    return integers that sum to ``target_total`` exactly.
    """
    if target_total == 0 or not raw_values:
        return [0] * len(raw_values)

    floors = [math.floor(v) for v in raw_values]
    remainders = [v - f for v, f in zip(raw_values, floors)]
    deficit = target_total - sum(floors)

    if deficit > 0:
        # Rank by descending remainder; break ties by descending raw value
        ranked = sorted(
            range(len(remainders)),
            key=lambda i: (-remainders[i], -raw_values[i]),
        )
        for j in range(min(deficit, len(ranked))):
            floors[ranked[j]] += 1

    return floors


def _is_total_col(col: str) -> bool:
    """Heuristic check for whether *col* looks like a race-total column."""
    return bool(_TOTAL_COL_RE.search(col))


def compute_absentee_allocation(
    absentee_results: pd.DataFrame,
    election_day_results: pd.DataFrame,
    results_cols: list[str],
    bucket_pcts: dict[str, list[str]] | None = None,
    total_cols: list[str] | None = None,
) -> pd.DataFrame:
    """Compute per-precinct absentee allocations (per-candidate method).

    For each candidate column, the absentee bucket for that candidate is
    distributed across the eligible precincts in proportion to each
    precinct's share of that candidate's in-person votes::

        allocated_X(unit) = absentee_X * (in_person_X(unit)
                                          / sum_in_person_X_all_units)
        final_X(unit) = in_person_X(unit) + allocated_X(unit)

    The allocation ratio is computed **independently** for each candidate
    column — a unit's share of Candidate A's absentee votes depends only
    on that unit's share of Candidate A's in-person votes, not on its
    share of the total ballot.

    Parameters
    ----------
    absentee_results : DataFrame
        Columns: county, precinct_report, plus ``results_cols``.
        One row per absentee/admin-bucket reporting precinct.
        Multiple absentee rows within a county are summed before
        allocation.
    election_day_results : DataFrame
        Columns: county, effective_pct, plus ``results_cols``.
        One row per (county, shapefile-PCT) with summed election-day
        results.
    results_cols : list[str]
        Numeric columns to allocate (candidate columns + any totals).
    bucket_pcts : dict or None
        ``{county: [pct, ...]}`` — which precincts receive the
        allocation.  ``None`` or missing county key means all precincts
        in that county.
    total_cols : list[str] or None
        Columns that represent race totals (e.g. ``G24PreT``).  These
        are **not** allocated independently — they are computed as the
        sum of the other allocated candidate columns for the same race
        to avoid double-counting.  If ``None``, the function uses a
        heuristic (column name ending in T/Tot/Total).

    Returns
    -------
    DataFrame
        Columns: county, effective_pct, plus ``results_cols``.
        Each row is the integer absentee amount to ADD to that precinct.
        Allocated values use Hamilton rounding — they sum exactly to
        the original absentee totals.
        Counties with no absentee rows produce no rows here.
    """
    if absentee_results.empty:
        cols = ["county", "effective_pct"] + results_cols
        return pd.DataFrame(columns=cols)

    bucket_pcts = bucket_pcts or {}
    num_cols = [c for c in results_cols if c in election_day_results.columns]

    # Identify total columns vs. candidate columns
    if total_cols is not None:
        tot_set = set(total_cols) & set(num_cols)
    else:
        tot_set = {c for c in num_cols if _is_total_col(c)}
    candidate_cols = [c for c in num_cols if c not in tot_set]

    alloc_rows: list[dict] = []

    for county in absentee_results["county"].unique():
        # Sum all absentee precincts for this county into one bucket
        abs_county = absentee_results[absentee_results["county"] == county]
        abs_totals = abs_county[num_cols].sum()

        if abs_totals.sum() == 0:
            continue

        # Eligible bucket precincts
        ed_county = election_day_results[
            election_day_results["county"] == county
        ].copy()
        if county in bucket_pcts and bucket_pcts[county]:
            ed_county = ed_county[
                ed_county["effective_pct"].isin(bucket_pcts[county])
            ]

        if ed_county.empty:
            continue

        pct_names = ed_county["effective_pct"].tolist()
        n_pcts = len(pct_names)

        # Fallback shares: total in-person ballots (used when a single
        # candidate has zero in-person votes everywhere).
        ed_total_row = ed_county[candidate_cols].sum(axis=1)
        total_bucket = ed_total_row.sum()
        if total_bucket > 0:
            fallback_shares = (ed_total_row / total_bucket).tolist()
        else:
            fallback_shares = [1.0 / n_pcts] * n_pcts

        # Per-candidate allocation with Hamilton rounding
        rounded: dict[str, list[int]] = {}

        for col in candidate_cols:
            col_total_abs = int(round(abs_totals[col]))
            col_ed_values = ed_county[col].tolist()
            col_ed_sum = sum(col_ed_values)

            if col_ed_sum > 0:
                shares = [v / col_ed_sum for v in col_ed_values]
            else:
                # Fallback: candidate got zero in-person votes everywhere.
                # Distribute proportionally to total in-person ballots.
                logger.warning(
                    "Absentee allocation: %s has zero in-person votes in "
                    "%s — falling back to total-ballot shares",
                    col, county,
                )
                shares = fallback_shares

            raw = [col_total_abs * s for s in shares]
            rounded[col] = _hamilton_round(raw, col_total_abs)

        # Total columns = sum of allocated candidate columns per unit
        for col in tot_set:
            rounded[col] = [
                sum(rounded[cc][i] for cc in candidate_cols)
                for i in range(n_pcts)
            ]

        for i, pct in enumerate(pct_names):
            alloc: dict = {
                "county": county,
                "effective_pct": pct,
            }
            for col in num_cols:
                alloc[col] = rounded[col][i]
            alloc_rows.append(alloc)

    cols = ["county", "effective_pct"] + num_cols
    return pd.DataFrame(alloc_rows, columns=cols)
