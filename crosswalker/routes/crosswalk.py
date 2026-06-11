"""Crosswalk route — POST /api/crosswalk/run."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from crosswalker.matcher import match_precincts

router = APIRouter()


def _normalize_county_key(s: str) -> str:
    """Normalize a county name for matching: upper, strip, & → AND."""
    return s.upper().strip().replace("&", "AND").replace("  ", " ")


def _row_from_matcher(record: dict) -> dict:
    """Convert a matcher DataFrame record to a session county row."""
    method = record.get("match_method") or "none"
    absentee = method == "admin_bucket"
    confidence = record.get("confidence")
    # confidence may be pd.NA / None — normalise to int or 0
    try:
        confidence = int(confidence)
    except (TypeError, ValueError):
        confidence = 0

    return {
        "precinct_sos": record.get("precinct_report", ""),
        "pct_matched": record.get("pct_matched") or "",
        "match_method": method,
        "confidence": confidence,
        "override": None,
        "skip": False,
        "absentee": absentee,
        "fuzzy_candidate_2": record.get("fuzzy_candidate_2") or "",
        "fuzzy_candidate_3": record.get("fuzzy_candidate_3") or "",
    }


@router.post("/crosswalk/run")
def run_crosswalk(request: Request):
    """Run the matching engine per-county and store results in session."""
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

    counties: dict = {}

    if county_col_shp and county_col_csv:
        # Per-county matching
        csv_df = csv_df.copy()
        gdf = gdf.copy()
        csv_df["_county_key"] = csv_df[county_col_csv].astype(str).apply(_normalize_county_key)
        gdf["_county_key"] = gdf[county_col_shp].astype(str).apply(_normalize_county_key)

        # Build shapefile PCT lists per county from the SHAPEFILE —
        # not from the CSV.  This ensures every shapefile county has
        # its PCTs tracked even if the CSV county name doesn't match.
        shp_pcts_by_county: dict[str, list[str]] = {}
        shp_fips_by_county: dict[str, str] = {}
        for county_key in gdf["_county_key"].unique():
            county_gdf = gdf[gdf["_county_key"] == county_key]
            shp_pcts_by_county[county_key] = (
                county_gdf[pct_col].dropna().astype(str).str.strip().unique().tolist()
            )
            if fips_col and fips_col in county_gdf.columns and not county_gdf[fips_col].dropna().empty:
                shp_fips_by_county[county_key] = str(county_gdf[fips_col].dropna().iloc[0]).strip()

        # Iterate all counties from BOTH sources
        all_county_keys = sorted(
            set(csv_df["_county_key"].unique()) | set(gdf["_county_key"].unique())
        )

        for county_key in all_county_keys:
            county_csv = csv_df[csv_df["_county_key"] == county_key]
            shapefile_names = shp_pcts_by_county.get(county_key, [])
            fips = shp_fips_by_county.get(county_key, "")

            report_names = (
                county_csv[csv_pct_col].dropna().astype(str).str.strip().unique().tolist()
                if not county_csv.empty else []
            )

            result_df = match_precincts(report_names, shapefile_names, fips=fips)
            rows = [_row_from_matcher(r) for r in result_df.to_dict(orient="records")]

            counties[county_key] = {
                "county": county_key,
                "rows": rows,
                "shapefile_pcts": shapefile_names,
                "finalized": False,
            }

    else:
        # No county columns — single "ALL" group
        fips = ""
        if fips_col and fips_col in gdf.columns and not gdf[fips_col].dropna().empty:
            fips = str(gdf[fips_col].dropna().iloc[0]).strip()

        shapefile_names = gdf[pct_col].dropna().astype(str).str.strip().unique().tolist()
        report_names = csv_df[csv_pct_col].dropna().astype(str).str.strip().unique().tolist()

        result_df = match_precincts(report_names, shapefile_names, fips=fips)
        rows = [_row_from_matcher(r) for r in result_df.to_dict(orient="records")]

        counties["ALL"] = {
            "county": "All Precincts",
            "rows": rows,
            "shapefile_pcts": shapefile_names,
            "finalized": False,
        }

    session["counties"] = counties

    total_counties = len(counties)
    total_precincts = sum(len(c["rows"]) for c in counties.values())

    return {
        "total_counties": total_counties,
        "total_precincts": total_precincts,
    }
