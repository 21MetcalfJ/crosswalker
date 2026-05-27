"""Export route — POST /api/export."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from crosswalker.exporter import export_gpkg

router = APIRouter()


@router.post("/export")
def export_geopackage(request: Request):
    """Build and return a GPKG file from per-county session data."""
    session = request.state.session

    gdf = session.get("shapefile_gdf")
    csv_df = session.get("csv_df")
    config = session.get("config")
    counties: dict = session.get("counties")

    if gdf is None:
        raise HTTPException(422, "No shapefile uploaded")
    if csv_df is None:
        raise HTTPException(422, "No CSV uploaded")
    if config is None:
        raise HTTPException(422, "Column configuration not set")
    if counties is None:
        raise HTTPException(422, "No crosswalk results — run the crosswalk first")

    # Build aggregated crosswalk DataFrame from all counties
    crosswalk_rows = []
    for county_data in counties.values():
        for row in county_data["rows"]:
            if row.get("skip") or row.get("absentee"):
                continue
            crosswalk_rows.append({
                "precinct_report": row["precinct_sos"],
                "pct_matched": row["pct_matched"] or "",
                "manual_match": row["override"] or "",
            })

    if not crosswalk_rows:
        raise HTTPException(422, "No exportable rows — all precincts are skipped or absentee")

    crosswalk_df = pd.DataFrame(crosswalk_rows, columns=["precinct_report", "pct_matched", "manual_match"])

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
        )
    except Exception as exc:
        raise HTTPException(500, f"Export failed: {exc}")

    return FileResponse(
        output_path,
        media_type="application/geopackage+sqlite3",
        filename="crosswalked.gpkg",
    )
