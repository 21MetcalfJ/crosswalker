"""Configure route — POST /api/configure."""

from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter()

# Common precinct-ID column name patterns for auto-detection
_PCT_PATTERNS = [
    re.compile(r"^(PCT|PRECINCT|PREC|VTD|NAME20|UNIQUE_ID)$", re.I),
    re.compile(r"(precinct|pct|vtd)", re.I),
]


class ConfigureRequest(BaseModel):
    shapefile_pct_col: str
    shapefile_county_col: str | None = None
    shapefile_fips_col: str | None = None
    csv_precinct_col: str
    csv_county_col: str | None = None
    results_cols: list[str]


@router.post("/configure")
def configure(request: Request, body: ConfigureRequest):
    """Save column mapping configuration to session."""
    session = request.state.session

    if "shapefile_gdf" not in session:
        raise HTTPException(422, "Upload a shapefile first")
    if "csv_df" not in session:
        raise HTTPException(422, "Upload a CSV first")

    config = body.model_dump()
    session["config"] = config

    return {"status": "ok", "config": config}


@router.get("/configure/auto-detect")
def auto_detect(request: Request):
    """Return auto-detected column candidates for both files."""
    session = request.state.session

    shp_cols = session.get("shapefile_columns", [])
    csv_cols = session.get("csv_columns", [])

    return {
        "shapefile_pct_candidates": _detect_pct_cols(shp_cols),
        "csv_precinct_candidates": _detect_pct_cols(csv_cols),
    }


def _detect_pct_cols(columns: list[str]) -> list[str]:
    """Return columns that look like precinct identifiers, best first."""
    matches: list[tuple[int, str]] = []
    for col in columns:
        for priority, pat in enumerate(_PCT_PATTERNS):
            if pat.search(col):
                matches.append((priority, col))
                break
    matches.sort(key=lambda x: x[0])
    return [col for _, col in matches]
