"""Export route — GET /api/export/absentee-preview, POST /api/export, GET /api/export/xwalk."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Optional

import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from starlette.background import BackgroundTask

from crosswalker.allocator import compute_absentee_allocation
from crosswalker.exporter import export_gpkg
from crosswalker.xwalk_export import build_xwalk, xwalk_csv

router = APIRouter()


# ---------------------------------------------------------------------------
# Helpers shared by preview and export
# ---------------------------------------------------------------------------

def _effective_match(row: dict) -> str:
    return row.get("override") or row.get("pct_matched") or ""


def _session_data(request: Request):
    session = request.state.session
    gdf = session.get("shapefile_gdf")
    csv_df = session.get("csv_df")
    config = session.get("config")
    counties = session.get("counties")
    if gdf is None:
        raise HTTPException(422, "No shapefile uploaded")
    if csv_df is None:
        raise HTTPException(422, "No CSV uploaded")
    if config is None:
        raise HTTPException(422, "Column configuration not set")
    if counties is None:
        raise HTTPException(422, "No crosswalk results — run the crosswalk first")
    return gdf, csv_df, config, counties


def _gather_absentee_and_ed(
    counties: dict,
    csv_df: pd.DataFrame,
    config: dict,
) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """Return (absentee_results, election_day_results, num_cols).

    absentee_results: county | precinct_report | result cols
    election_day_results: county | effective_pct | result cols
    """
    csv_pct_col = config["csv_precinct_col"]
    results_cols = config["results_cols"]
    has_county = bool(config.get("shapefile_county_col") and config.get("csv_county_col"))

    num_cols = [c for c in results_cols if c in csv_df.columns]

    # CSV results keyed by precinct name (+ county when available)
    csv_county_col = config.get("csv_county_col")
    county_aware_csv = has_county and csv_county_col and csv_county_col in csv_df.columns
    keep = [csv_pct_col] + num_cols
    if county_aware_csv:
        keep = [csv_county_col] + keep
    csv_results = csv_df[keep].copy()
    csv_results = csv_results.rename(columns={csv_pct_col: "precinct_report"})
    if county_aware_csv:
        csv_results = csv_results.rename(columns={csv_county_col: "county"})
        csv_results["county"] = csv_results["county"].astype(str).str.strip().str.upper()
    if num_cols:
        csv_results[num_cols] = csv_results[num_cols].apply(pd.to_numeric, errors="coerce").fillna(0)
        csv_group = ["county", "precinct_report"] if county_aware_csv else ["precinct_report"]
        csv_results = csv_results.groupby(csv_group, as_index=False)[num_cols].sum()

    absentee_rows: list[dict] = []
    ed_rows: list[dict] = []

    for county_key, county_data in counties.items():
        county = county_data.get("county", county_key) if has_county else county_key
        for row in county_data["rows"]:
            pct_report = row["precinct_sos"]
            is_abs = row.get("absentee", False)
            is_skip = row.get("skip", False)

            if is_skip:
                continue

            if is_abs:
                absentee_rows.append({"county": county, "precinct_report": pct_report})
            else:
                eff = _effective_match(row)
                if eff:
                    # Keep pipe-separated values intact — they represent a
                    # single reporting precinct mapped to multiple shapefile
                    # PCTs.  Splitting would double-count the CSV results
                    # (each part gets the full total) and break the
                    # allocation merge in the exporter (which groups by the
                    # unsplit effective_pct).
                    ed_rows.append({
                        "county": county,
                        "precinct_report": pct_report,
                        "effective_pct": eff,
                    })

    # Join CSV results to absentee rows
    csv_merge_keys = ["county", "precinct_report"] if county_aware_csv else ["precinct_report"]
    abs_df = pd.DataFrame(absentee_rows) if absentee_rows else pd.DataFrame(columns=["county", "precinct_report"])
    if not abs_df.empty and num_cols:
        abs_df = abs_df.merge(csv_results, on=csv_merge_keys, how="left")
        abs_df[num_cols] = abs_df[num_cols].fillna(0)

    # Join CSV results to election-day rows, keyed by reporting precinct.
    # The allocator expects an ``effective_pct`` column as the unit key;
    # we use precinct_report as that key so that allocations join cleanly
    # to the reporting-unit-keyed output.
    ed_df = pd.DataFrame(ed_rows) if ed_rows else pd.DataFrame(columns=["county", "precinct_report", "effective_pct"])
    if not ed_df.empty and num_cols:
        ed_df = ed_df.merge(csv_results, on=csv_merge_keys, how="left")
        ed_df[num_cols] = ed_df[num_cols].fillna(0)
        ed_df = ed_df.groupby(["county", "precinct_report"], as_index=False)[num_cols].sum()
        ed_df = ed_df.rename(columns={"precinct_report": "effective_pct"})
    elif not ed_df.empty:
        ed_df = ed_df[["county", "precinct_report"]].drop_duplicates().reset_index(drop=True)
        ed_df = ed_df.rename(columns={"precinct_report": "effective_pct"})

    return abs_df, ed_df, num_cols


# ---------------------------------------------------------------------------
# GET /api/export/absentee-preview
# ---------------------------------------------------------------------------

@router.get("/export/absentee-preview")
def absentee_preview(request: Request):
    """Return per-county absentee info for the confirmation dialog."""
    _, csv_df, config, counties = _session_data(request)
    abs_df, ed_df, num_cols = _gather_absentee_and_ed(counties, csv_df, config)

    county_info: list[dict] = []
    for county_key, county_data in counties.items():
        has_county = bool(config.get("shapefile_county_col") and config.get("csv_county_col"))
        county = county_data.get("county", county_key) if has_county else county_key

        abs_county = abs_df[abs_df["county"] == county] if not abs_df.empty else pd.DataFrame()
        if abs_county.empty:
            continue

        # Absentee precinct names and totals
        abs_pcts: list[dict] = []
        for _, r in abs_county.iterrows():
            entry: dict = {"name": r["precinct_report"]}
            for col in num_cols:
                entry[col] = float(r[col]) if col in r.index else 0
            abs_pcts.append(entry)

        # Bucket = all election-day precincts in this county
        ed_county = ed_df[ed_df["county"] == county] if not ed_df.empty else pd.DataFrame()
        bucket = sorted(ed_county["effective_pct"].unique().tolist()) if not ed_county.empty else []

        county_info.append({
            "county": county,
            "absentee_precincts": abs_pcts,
            "bucket_precincts": bucket,
            "results_cols": num_cols,
        })

    # Orphan stats: shapefile PCTs with no matching reporting precinct
    orphan_total = 0
    orphan_counties = 0
    for county_key, county_data in counties.items():
        shapefile_pcts = county_data.get("shapefile_pcts", [])
        claimed: set[str] = set()
        for row in county_data["rows"]:
            if row.get("skip") or row.get("absentee"):
                continue
            eff = row.get("override") or row.get("pct_matched") or ""
            if eff:
                for p in eff.split("|"):
                    p = p.strip()
                    if p:
                        claimed.add(p)
        n = sum(1 for pct in shapefile_pcts if pct not in claimed)
        if n > 0:
            orphan_total += n
            orphan_counties += 1

    return {
        "counties": county_info,
        "orphan_total": orphan_total,
        "orphan_counties": orphan_counties,
    }


# ---------------------------------------------------------------------------
# POST /api/export
# ---------------------------------------------------------------------------

class AbsenteeBucketOverride(BaseModel):
    county: str
    bucket_precincts: list[str]


class ExportRequest(BaseModel):
    absentee_buckets: Optional[list[AbsenteeBucketOverride]] = None


@router.get("/export/xwalk")
def export_xwalk(request: Request):
    """The CSV crosswalk for Martin (26_vh_mvt/precinct-merge): every reported unit -> its UNIQUE_ID key, or a new
    key for a consolidation. Problems are rows with kind 'problem' and a note; merge_from_csv.py refuses them."""
    gdf, _, config, counties = _session_data(request)
    try:
        rows, _, _ = build_xwalk(counties, gdf, config)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    state = next((r["fips"][:2] for r in rows if r["fips"]), "")
    name = f"{state}_xwalk.csv" if state else "xwalk.csv"
    return Response(xwalk_csv(rows), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/export")
def export_geopackage(request: Request, body: ExportRequest = ExportRequest()):
    """Build and return a GPKG file from per-county session data."""
    gdf, csv_df, config, counties = _session_data(request)

    has_county_col = bool(config.get("shapefile_county_col") and config.get("csv_county_col"))
    shapefile_county_col = config.get("shapefile_county_col")

    # Build aggregated crosswalk DataFrame from all counties.
    crosswalk_rows = []
    for county_key, county_data in counties.items():
        for row in county_data["rows"]:
            if row.get("skip") or row.get("absentee"):
                continue
            r = {
                "precinct_report": row["precinct_sos"],
                "pct_matched": row["pct_matched"] or "",
                "manual_match": row["override"] or "",
            }
            if has_county_col:
                r["county"] = county_data.get("county", county_key)
            crosswalk_rows.append(r)

    if not crosswalk_rows:
        raise HTTPException(422, "No exportable rows — all precincts are skipped or absentee")

    cols = ["precinct_report", "pct_matched", "manual_match"]
    if has_county_col:
        cols.append("county")
    crosswalk_df = pd.DataFrame(crosswalk_rows, columns=cols)

    # Orphan-county mapping
    if has_county_col and shapefile_county_col:
        orphan_county_map: dict[str, str] = {}
        pct_col = config["shapefile_pct_col"]
        for _, shp_row in gdf.iterrows():
            pct_name = str(shp_row[pct_col]).strip()
            county_val = str(shp_row[shapefile_county_col]).strip().upper()
            orphan_county_map[pct_name] = county_val
        crosswalk_df.attrs["orphan_county_map"] = orphan_county_map

    # Compute absentee allocation
    absentee_alloc = None
    abs_df, ed_df, num_cols = _gather_absentee_and_ed(counties, csv_df, config)
    if not abs_df.empty:
        bucket_overrides: dict[str, list[str]] = {}
        if body.absentee_buckets:
            for override in body.absentee_buckets:
                bucket_overrides[override.county] = override.bucket_precincts

        absentee_alloc = compute_absentee_allocation(
            absentee_results=abs_df,
            election_day_results=ed_df,
            results_cols=config["results_cols"],
            bucket_pcts=bucket_overrides or None,
        )
        # The allocator returns effective_pct = precinct_report values;
        # rename so the exporter can join on precinct_report.
        if absentee_alloc is not None and not absentee_alloc.empty:
            absentee_alloc = absentee_alloc.rename(
                columns={"effective_pct": "precinct_report"},
            )

    # Build the export
    tmp_dir = tempfile.mkdtemp()
    output_path = Path(tmp_dir) / "crosswalked.gpkg"

    try:
        export_gpkg(
            crosswalk=crosswalk_df,
            shapefile_gdf=gdf,
            csv_df=csv_df,
            csv_precinct_col=config["csv_precinct_col"],
            results_cols=config["results_cols"],
            shapefile_pct_col=config["shapefile_pct_col"],
            output_path=output_path,
            shapefile_county_col=shapefile_county_col if has_county_col else None,
            csv_county_col=config.get("csv_county_col") if has_county_col else None,
            absentee_alloc=absentee_alloc,
        )
    except Exception as exc:
        raise HTTPException(500, f"Export failed: {exc}")

    return FileResponse(
        output_path,
        media_type="application/geopackage+sqlite3",
        filename="crosswalked.gpkg",
        background=BackgroundTask(shutil.rmtree, tmp_dir),
    )
