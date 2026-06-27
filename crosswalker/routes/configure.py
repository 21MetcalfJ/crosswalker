"""Configure route — POST /api/configure, GET /api/configure/auto-detect."""

from __future__ import annotations

import re
from collections import Counter

import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter()

# ---------------------------------------------------------------------------
# Auto-detection patterns (priority order — lower = better)
# ---------------------------------------------------------------------------

# Columns to NEVER suggest as a precinct identifier — they contain
# pipe-separated or compound values from previous crosswalks.
_PCT_EXCLUDE = re.compile(r"^(base_pcts|unique_id)$", re.I)

_PCT_PATTERNS = [
    re.compile(r"^(PCT|PRECINCT|PREC|VTD|NAME20)$", re.I),
    re.compile(r"(precinct|pct|vtd)", re.I),
]

_COUNTY_PATTERNS = [
    re.compile(r"^(COUNTY|CTY|COUNTYFP|COUNTYFP20|COUNTY_NAM)$", re.I),
    re.compile(r"(county|cty)", re.I),
]

_FIPS_PATTERNS = [
    re.compile(r"^(FIPS|GEOID|GEOID20|STATEFP|STATEFP20)$", re.I),
    re.compile(r"(fips|geoid)", re.I),
]

# Columns that look numeric AND aren't identifiers are results candidates
_IDENTIFIER_RE = re.compile(
    r"(precinct|pct|vtd|county|cty|fips|geoid|state|name|id|code|key|type|district|label|row)",
    re.I,
)


# ---------------------------------------------------------------------------
# POST /api/configure
# ---------------------------------------------------------------------------

class ConfigureRequest(BaseModel):
    shapefile_pct_col: str
    shapefile_county_col: str | None = None
    shapefile_fips_col: str | None = None
    csv_precinct_col: str
    csv_county_col: str | None = None
    results_cols: list[str]
    use_uid_display: bool = False


@router.post("/configure")
def configure(request: Request, body: ConfigureRequest):
    """Save column mapping configuration and check for duplicate keys."""
    session = request.state.session

    if "shapefile_gdf" not in session:
        raise HTTPException(422, "Upload a shapefile first")
    if "csv_df" not in session:
        raise HTTPException(422, "Upload a CSV first")

    if not body.shapefile_pct_col:
        raise HTTPException(422, "Shapefile precinct column is required")
    if not body.csv_precinct_col:
        raise HTTPException(422, "CSV precinct column is required")
    if not body.results_cols:
        raise HTTPException(422, "At least one results column is required")

    config = body.model_dump()
    session["config"] = config

    # --- Duplicate-key check on the shapefile --------------------------------
    warnings: list[str] = []
    gdf = session["shapefile_gdf"]
    pct_col = body.shapefile_pct_col
    county_col = body.shapefile_county_col

    if county_col:
        keys = list(zip(
            gdf[county_col].astype(str).str.strip().str.upper(),
            gdf[pct_col].astype(str).str.strip(),
        ))
    else:
        keys = gdf[pct_col].astype(str).str.strip().tolist()

    counts = Counter(keys)
    dupes = {k: v for k, v in counts.items() if v > 1}
    if dupes:
        n_dupes = len(dupes)
        n_rows = sum(v for v in dupes.values()) - n_dupes  # extra rows
        examples = sorted(dupes.items(), key=lambda x: -x[1])[:5]
        example_strs = []
        for k, v in examples:
            label = f"{k[0]}/{k[1]}" if isinstance(k, tuple) else k
            example_strs.append(f"{label} ({v}x)")
        warnings.append(
            f"Shapefile has {n_dupes} duplicate primary "
            f"{'keys' if n_dupes != 1 else 'key'} "
            f"({n_rows} extra row{'s' if n_rows != 1 else ''}): "
            + ", ".join(example_strs)
        )

    return {"status": "ok", "config": config, "warnings": warnings}


# ---------------------------------------------------------------------------
# GET /api/configure/auto-detect
# ---------------------------------------------------------------------------

@router.get("/configure/auto-detect")
def auto_detect(request: Request):
    """Return auto-detected column candidates for both files."""
    session = request.state.session

    shp_cols = session.get("shapefile_columns", [])
    csv_cols = session.get("csv_columns", [])
    csv_df = session.get("csv_df")

    return {
        "shapefile_pct_candidates": _detect_cols(shp_cols, _PCT_PATTERNS, exclude=_PCT_EXCLUDE),
        "shapefile_county_candidates": _detect_cols(shp_cols, _COUNTY_PATTERNS),
        "shapefile_fips_candidates": _detect_cols(shp_cols, _FIPS_PATTERNS),
        "csv_precinct_candidates": _detect_cols(csv_cols, _PCT_PATTERNS),
        "csv_county_candidates": _detect_cols(csv_cols, _COUNTY_PATTERNS),
        "csv_results_candidates": _detect_results_cols(csv_cols, csv_df),
        "has_unique_id": "UNIQUE_ID" in shp_cols,
    }


# ---------------------------------------------------------------------------
# Detection helpers
# ---------------------------------------------------------------------------

def _detect_cols(
    columns: list[str],
    patterns: list[re.Pattern],
    exclude: re.Pattern | None = None,
) -> list[str]:
    """Return columns matching any pattern, best priority first."""
    matches: list[tuple[int, str]] = []
    for col in columns:
        if exclude and exclude.search(col):
            continue
        for priority, pat in enumerate(patterns):
            if pat.search(col):
                matches.append((priority, col))
                break
    matches.sort(key=lambda x: x[0])
    return [col for _, col in matches]


def _detect_results_cols(columns: list[str], csv_df: pd.DataFrame | None) -> list[str]:
    """Return CSV columns that look like numeric results (vote counts etc.)."""
    if csv_df is None:
        return []
    candidates: list[str] = []
    for col in columns:
        if _IDENTIFIER_RE.search(col):
            continue
        if col == "geometry":
            continue
        # Check if the column has numeric-looking data
        numeric = pd.to_numeric(csv_df[col], errors="coerce")
        if numeric.notna().sum() > 0.5 * len(csv_df):
            candidates.append(col)
    return candidates
