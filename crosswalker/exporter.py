"""GPKG export — keyed by reporting unit, with shapefile consolidation info."""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.ops import unary_union


def export_gpkg(
    crosswalk: pd.DataFrame,
    shapefile_gdf: gpd.GeoDataFrame,
    csv_df: pd.DataFrame,
    csv_precinct_col: str,
    results_cols: list[str],
    shapefile_pct_col: str,
    output_path: Path | str,
    shapefile_county_col: str | None = None,
    csv_county_col: str | None = None,
    absentee_alloc: pd.DataFrame | None = None,
) -> Path:
    """Export a GeoPackage keyed by reporting unit.

    Each row in the output represents one reporting precinct from the
    election results file.  The ``precinct`` and ``unique_id`` columns
    use the reporting-unit name so that future crosswalks can join
    additional data easily.

    The ``base_pcts`` column records which shapefile PCT(s) were
    matched to each reporting unit.  For consolidations (one report
    precinct matched to multiple shapefile PCTs) the value is
    pipe-separated and the geometry is the union.

    Shapefile PCTs that were not claimed by any reporting unit are
    included as orphans with zero results — ``base_pcts`` and
    ``precinct`` both equal the shapefile PCT name.

    When ``shapefile_county_col`` is provided the geometry lookup uses
    compound ``(county, pct)`` keys so that duplicate PCT names across
    counties (e.g. "Town Hall" in ten towns) resolve correctly.

    The crosswalk DataFrame must have columns:
        precinct_report, pct_matched, manual_match
    and optionally ``county`` (normalised upper-case).
    """
    output_path = Path(output_path)

    # --- 1. Effective match per crosswalk row --------------------------------
    xw = crosswalk.copy()
    manual = xw["manual_match"].fillna("").str.strip()
    matched = xw["pct_matched"].fillna("").str.strip()
    xw["effective_pct"] = manual.where(manual != "", matched)

    has_county = "county" in xw.columns
    use_compound_key = has_county and shapefile_county_col is not None

    # Keep only rows that actually matched something
    xw_matched = xw[xw["effective_pct"] != ""].copy()

    # base_pcts = the shapefile PCT(s) matched to this reporting unit (sorted)
    xw_matched["base_pcts"] = xw_matched["effective_pct"].apply(
        lambda s: "|".join(sorted(p.strip() for p in s.split("|") if p.strip()))
    )

    # --- 2. CSV results keyed by precinct_report (+ county when available) ---
    county_aware_csv = has_county and csv_county_col and csv_county_col in csv_df.columns
    keep_cols = [csv_precinct_col] + [c for c in results_cols if c in csv_df.columns]
    if county_aware_csv:
        keep_cols = [csv_county_col] + keep_cols
    results = csv_df[keep_cols].copy()
    results = results.rename(columns={csv_precinct_col: "precinct_report"})
    if county_aware_csv:
        results = results.rename(columns={csv_county_col: "county"})
        results["county"] = results["county"].astype(str).str.strip().str.upper()
    num_cols = [c for c in results_cols if c in results.columns]
    if num_cols:
        results[num_cols] = results[num_cols].apply(pd.to_numeric, errors="coerce").fillna(0)
        csv_group = ["county", "precinct_report"] if county_aware_csv else ["precinct_report"]
        results = results.groupby(csv_group, as_index=False)[num_cols].sum()

    # --- 3. Join results to crosswalk ----------------------------------------
    merge_keys = ["county", "precinct_report"] if county_aware_csv else ["precinct_report"]
    merged = xw_matched.merge(results, on=merge_keys, how="left")

    # --- 4. Group by reporting precinct — keep base_pcts ---------------------
    group_keys = ["county", "precinct_report"] if has_county else ["precinct_report"]
    agg: dict = {col: "sum" for col in num_cols if col in merged.columns}
    agg["base_pcts"] = "first"  # each precinct_report has one effective_pct
    if agg:
        grouped = merged.groupby(group_keys, as_index=False).agg(agg)
    else:
        grouped = merged[group_keys + ["base_pcts"]].drop_duplicates().reset_index(drop=True)

    # --- 4b. Add absentee proportional allocations ----------------------------
    # The allocation DF is keyed by (county, precinct_report) — same as our
    # grouped DF — because the route renamed effective_pct → precinct_report.
    if absentee_alloc is not None and not absentee_alloc.empty:
        alloc_keys = [k for k in group_keys if k in absentee_alloc.columns]
        if alloc_keys:
            alloc_cols = [c for c in num_cols if c in absentee_alloc.columns]
            grouped = grouped.merge(
                absentee_alloc[alloc_keys + alloc_cols],
                on=alloc_keys, how="left", suffixes=("", "_abs"),
            )
            for col in alloc_cols:
                abs_col = f"{col}_abs"
                if abs_col in grouped.columns:
                    grouped[col] = grouped[col].fillna(0) + grouped[abs_col].fillna(0)
                    grouped = grouped.drop(columns=[abs_col])

    # --- 4c. Consolidate rows sharing the same base_pcts within a county -----
    # When multiple reporting precincts map to the same shapefile polygon(s),
    # they must collapse into ONE row (dissolve geometry, sum votes).  The
    # precinct name becomes the base_pcts (the shapefile name).
    bp_group_keys = ["county", "base_pcts"] if has_county else ["base_pcts"]
    bp_sizes = grouped.groupby(bp_group_keys).size().reset_index(name="_cnt")
    bp_dups = bp_sizes[bp_sizes["_cnt"] > 1]

    if not bp_dups.empty:
        # Split into clean (unique base_pcts) and dirty (shared base_pcts)
        dup_set = set(
            tuple(row[k] for k in bp_group_keys)
            for _, row in bp_dups.iterrows()
        )
        is_dup = grouped.apply(
            lambda r: tuple(r[k] for k in bp_group_keys) in dup_set, axis=1
        )
        clean = grouped[~is_dup].copy()
        dirty = grouped[is_dup].copy()

        # Re-aggregate dirty rows by base_pcts: sum votes, take first for text
        dirty_agg: dict = {col: "sum" for col in num_cols if col in dirty.columns}
        dirty_agg["precinct_report"] = "first"  # will be overwritten below
        dissolved = dirty.groupby(bp_group_keys, as_index=False).agg(dirty_agg)
        # Use the base_pcts as the precinct name
        dissolved["precinct_report"] = dissolved["base_pcts"]

        grouped = pd.concat([clean, dissolved], ignore_index=True)

    # --- 5. Build geometry (from base_pcts, not precinct_report) -------------
    # When UNIQUE_ID exists, also key geometry by UID name portions so that
    # counties with non-unique PCT values (uses_uid_keys) can look up geometry.
    has_uid_col = "UNIQUE_ID" in shapefile_gdf.columns

    # _primary_keys tracks the canonical (PCT-based) geometry keys.
    # UID-name keys are aliases added for lookup — excluded from orphan detection.
    if use_compound_key:
        _geom_lists: dict[tuple[str, str], list] = {}
        _primary_compound_keys: set[tuple[str, str]] = set()
        for _, row in shapefile_gdf.iterrows():
            cty = str(row[shapefile_county_col]).strip().upper()
            pct = str(row[shapefile_pct_col]).strip()
            _geom_lists.setdefault((cty, pct), []).append(row.geometry)
            _primary_compound_keys.add((cty, pct))
            if has_uid_col and pd.notna(row.get("UNIQUE_ID")):
                uid_raw = str(row["UNIQUE_ID"]).strip()
                uid_name = uid_raw.split("-:-", 1)[1].strip() if "-:-" in uid_raw else uid_raw.strip()
                if uid_name and uid_name != pct:
                    _geom_lists.setdefault((cty, uid_name), []).append(row.geometry)
        pct_to_geom: dict[tuple[str, str], object] = {
            k: unary_union(gs) if len(gs) > 1 else gs[0]
            for k, gs in _geom_lists.items()
        }

        geometries = []
        for _, grow in grouped.iterrows():
            county = str(grow["county"]).strip().upper()
            base = grow["base_pcts"]
            pcts = [p.strip() for p in base.split("|") if p.strip()]
            geoms = [pct_to_geom[k] for k in ((county, p) for p in pcts) if k in pct_to_geom]
            if not geoms:
                geometries.append(None)
            elif len(geoms) == 1:
                geometries.append(geoms[0])
            else:
                geometries.append(unary_union(geoms))
    else:
        _geom_lists_simple: dict[str, list] = {}
        _primary_simple_keys: set[str] = set()
        for _, row in shapefile_gdf.iterrows():
            key = str(row[shapefile_pct_col]).strip()
            _geom_lists_simple.setdefault(key, []).append(row.geometry)
            _primary_simple_keys.add(key)
            if has_uid_col and pd.notna(row.get("UNIQUE_ID")):
                uid_raw = str(row["UNIQUE_ID"]).strip()
                uid_name = uid_raw.split("-:-", 1)[1].strip() if "-:-" in uid_raw else uid_raw.strip()
                if uid_name and uid_name != key:
                    _geom_lists_simple.setdefault(uid_name, []).append(row.geometry)
        pct_to_geom_simple: dict[str, object] = {
            k: unary_union(gs) if len(gs) > 1 else gs[0]
            for k, gs in _geom_lists_simple.items()
        }

        geometries = []
        for base in grouped["base_pcts"]:
            pcts = [p.strip() for p in base.split("|") if p.strip()]
            geoms = [pct_to_geom_simple[p] for p in pcts if p in pct_to_geom_simple]
            if not geoms:
                geometries.append(None)
            elif len(geoms) == 1:
                geometries.append(geoms[0])
            else:
                geometries.append(unary_union(geoms))

    grouped = gpd.GeoDataFrame(grouped, geometry=geometries, crs=shapefile_gdf.crs)

    # Track which shapefile PCTs are consumed by a match.
    # base_pcts may contain UID names — build a reverse lookup so we can also
    # mark the corresponding PCT primary key as claimed.
    _uid_to_pct_map: dict[str, str] = {}
    _uid_to_pct_compound: dict[tuple[str, str], tuple[str, str]] = {}
    if has_uid_col:
        for _, row in shapefile_gdf.iterrows():
            pct = str(row[shapefile_pct_col]).strip()
            uid_raw = str(row["UNIQUE_ID"]).strip() if pd.notna(row.get("UNIQUE_ID")) else ""
            uid_name = uid_raw.split("-:-", 1)[1].strip() if "-:-" in uid_raw else uid_raw.strip()
            if uid_name and uid_name != pct:
                if use_compound_key:
                    cty = str(row[shapefile_county_col]).strip().upper()
                    _uid_to_pct_compound[(cty, uid_name)] = (cty, pct)
                else:
                    _uid_to_pct_map[uid_name] = pct

    if use_compound_key:
        claimed_keys: set[tuple[str, str]] = set()
        for _, grow in grouped.iterrows():
            county = str(grow["county"]).strip().upper()
            for p in grow["base_pcts"].split("|"):
                p = p.strip()
                if p:
                    claimed_keys.add((county, p))
                    prim = _uid_to_pct_compound.get((county, p))
                    if prim:
                        claimed_keys.add(prim)
    else:
        claimed_pcts: set[str] = set()
        for base in grouped["base_pcts"]:
            for p in base.split("|"):
                p = p.strip()
                if p:
                    claimed_pcts.add(p)
                    prim = _uid_to_pct_map.get(p)
                    if prim:
                        claimed_pcts.add(prim)

    # --- 6. Add orphan shapefile PCTs (not claimed by any match) -------------
    # Only iterate primary (PCT-based) keys — UID aliases are excluded.
    orphan_rows = []

    if use_compound_key:
        for key in _primary_compound_keys:
            if key not in claimed_keys:
                geom = pct_to_geom[key]
                cty, pct_name = key
                row_dict: dict = {
                    "precinct_report": pct_name,
                    "base_pcts": pct_name,
                    "county": cty,
                }
                for col in num_cols:
                    row_dict[col] = 0
                orphan_rows.append((row_dict, geom))
    else:
        for pct_name in _primary_simple_keys:
            if pct_name not in claimed_pcts:
                geom = pct_to_geom_simple[pct_name]
                row_dict = {
                    "precinct_report": pct_name,
                    "base_pcts": pct_name,
                }
                for col in num_cols:
                    row_dict[col] = 0
                if has_county:
                    county_map = crosswalk.attrs.get("orphan_county_map", {})
                    row_dict["county"] = county_map.get(pct_name, "")
                orphan_rows.append((row_dict, geom))

    if orphan_rows:
        orphan_df = pd.DataFrame([r for r, _ in orphan_rows])
        # Use float NaN instead of None so concat doesn't trigger
        # FutureWarning about all-NA columns.
        for col in num_cols:
            if col in orphan_df.columns:
                orphan_df[col] = pd.to_numeric(orphan_df[col], errors="coerce")
        orphan_geoms = [g for _, g in orphan_rows]
        orphan_gdf = gpd.GeoDataFrame(orphan_df, geometry=orphan_geoms, crs=shapefile_gdf.crs)
        grouped = pd.concat([grouped, orphan_gdf], ignore_index=True)

    # --- 7. Final columns: precinct, county, unique_id, base_pcts, results, geometry
    grouped = grouped.rename(columns={"precinct_report": "precinct"})

    if has_county:
        grouped["unique_id"] = grouped["county"].fillna("") + "-:-" + grouped["precinct"]
    else:
        grouped["unique_id"] = grouped["precinct"]

    # Column order
    lead_cols = ["unique_id"]
    if has_county:
        lead_cols.append("county")
    lead_cols.extend(["precinct", "base_pcts"])
    tail_cols = [c for c in num_cols if c in grouped.columns]
    ordered = lead_cols + tail_cols + ["geometry"]
    grouped = grouped[[c for c in ordered if c in grouped.columns]].copy()

    # Drop fid if present (geopandas may carry it from the source shapefile)
    grouped = grouped.drop(columns=["fid"], errors="ignore")

    # --- 8. Write GPKG -------------------------------------------------------
    output_path.parent.mkdir(parents=True, exist_ok=True)
    grouped.to_file(output_path, driver="GPKG", index=False)

    return output_path
