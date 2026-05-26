"""Crosswalk routes — POST /api/crosswalk/run, GET /api/crosswalk/results."""

from __future__ import annotations

import pandas as pd
from fastapi import APIRouter, HTTPException, Request

from crosswalker.matcher import match_precincts

router = APIRouter()


@router.post("/crosswalk/run")
def run_crosswalk(request: Request):
    """Run the matching engine and store results in session."""
    session = request.state.session

    gdf = session.get("shapefile_gdf")
    csv_df = session.get("csv_df")
    config = session.get("config")

    if gdf is None:
        raise HTTPException(422, "No shapefile uploaded")
    if csv_df is None:
        raise HTTPException(422, "No CSV uploaded")
    if config is None:
        raise HTTPException(422, "Column configuration not set")

    pct_col = config["shapefile_pct_col"]
    csv_pct_col = config["csv_precinct_col"]
    county_col_shp = config.get("shapefile_county_col")
    county_col_csv = config.get("csv_county_col")
    fips_col = config.get("shapefile_fips_col")

    # Extract precinct lists
    shapefile_names = gdf[pct_col].dropna().astype(str).str.strip().unique().tolist()
    report_names = csv_df[csv_pct_col].dropna().astype(str).str.strip().unique().tolist()

    # If both have county columns, run per-county for better matching
    if county_col_shp and county_col_csv:
        result_df = _run_per_county(
            gdf, csv_df, pct_col, csv_pct_col,
            county_col_shp, county_col_csv, fips_col,
        )
    else:
        fips = ""
        if fips_col and fips_col in gdf.columns and not gdf[fips_col].dropna().empty:
            fips = str(gdf[fips_col].dropna().iloc[0]).strip()

        result_df = match_precincts(report_names, shapefile_names, fips=fips)

    session["crosswalk_df"] = result_df
    session["shapefile_pcts"] = shapefile_names

    return {
        "total": len(result_df),
        "matched": int((result_df["pct_matched"] != "").sum()),
        "unmatched": int((result_df["pct_matched"] == "").sum()),
        "methods": result_df["match_method"].value_counts().to_dict(),
    }


def _run_per_county(
    gdf, csv_df, pct_col, csv_pct_col,
    county_col_shp, county_col_csv, fips_col,
) -> pd.DataFrame:
    """Run the matcher separately for each county, then concatenate."""
    frames: list[pd.DataFrame] = []

    csv_df["_county_key"] = csv_df[county_col_csv].astype(str).str.upper().str.strip()
    gdf["_county_key"] = gdf[county_col_shp].astype(str).str.upper().str.strip()

    for county_key in csv_df["_county_key"].unique():
        county_csv = csv_df[csv_df["_county_key"] == county_key]
        county_gdf = gdf[gdf["_county_key"] == county_key]

        report_names = county_csv[csv_pct_col].dropna().astype(str).str.strip().unique().tolist()
        shapefile_names = county_gdf[pct_col].dropna().astype(str).str.strip().unique().tolist()

        fips = ""
        if fips_col and fips_col in county_gdf.columns and not county_gdf[fips_col].dropna().empty:
            fips = str(county_gdf[fips_col].dropna().iloc[0]).strip()

        result = match_precincts(report_names, shapefile_names, fips=fips)
        frames.append(result)

    csv_df.drop(columns=["_county_key"], inplace=True)
    gdf.drop(columns=["_county_key"], inplace=True)

    if not frames:
        return pd.DataFrame(columns=["precinct_report"])

    return pd.concat(frames, ignore_index=True)


@router.get("/crosswalk/results")
def get_results(request: Request):
    """Return the crosswalk results as JSON."""
    session = request.state.session
    df = session.get("crosswalk_df")
    if df is None:
        raise HTTPException(422, "No crosswalk results — run the crosswalk first")

    shapefile_pcts = session.get("shapefile_pcts", [])

    records = df.astype(object).where(df.notna(), None).to_dict(orient="records")
    return {
        "rows": records,
        "shapefile_pcts": shapefile_pcts,
    }
