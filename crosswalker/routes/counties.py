"""County routes — GET/POST /api/counties, /api/county/{county_name}."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter()

_EXACT_METHODS = {"exact_uid", "exact_pct", "normalized_uid", "normalized_pct", "numeric_id"}
_FUZZY_METHODS = {"fuzzy_uid", "fuzzy_pct"}


def _effective_match(row: dict) -> str:
    """Return the effective matched precinct: override > pct_matched > ''."""
    return row.get("override") or row.get("pct_matched") or ""


def _claimed_pcts(rows: list[dict]) -> set[str]:
    """Return the set of shapefile PCTs claimed by non-excluded rows,
    splitting pipe-separated values."""
    claimed: set[str] = set()
    for row in rows:
        if row.get("skip") or row.get("absentee"):
            continue
        eff = _effective_match(row)
        if eff:
            for p in eff.split("|"):
                p = p.strip()
                if p:
                    claimed.add(p)
    return claimed


def _county_status(rows: list[dict], shapefile_pcts: list[str]) -> str:
    """Compute red/yellow/green status for a county's rows.

    Never returns green when orphan shapefile PCTs exist.
    """
    has_fuzzy = False
    for row in rows:
        if row.get("skip") or row.get("absentee"):
            continue
        eff = _effective_match(row)
        if not eff:
            return "red"
        method = row.get("match_method", "")
        if method in _FUZZY_METHODS and not row.get("override"):
            has_fuzzy = True
    if has_fuzzy:
        return "yellow"
    # All rows matched — but check for orphan shapefile PCTs
    claimed = _claimed_pcts(rows)
    if any(pct not in claimed for pct in shapefile_pcts):
        return "yellow"
    return "green"


def _orphan_count(rows: list[dict], shapefile_pcts: list[str]) -> int:
    """Count shapefile PCTs not claimed by any active row's effective match."""
    claimed = _claimed_pcts(rows)
    return sum(1 for pct in shapefile_pcts if pct not in claimed)


@router.get("/counties")
def list_counties(request: Request):
    """Return a summary list of all counties in the session."""
    session = request.state.session
    counties: dict = session.get("counties")
    if counties is None:
        raise HTTPException(422, "No crosswalk results — run the crosswalk first")

    result = []
    for county_name, county_data in counties.items():
        rows = county_data["rows"]
        shapefile_pcts = county_data.get("shapefile_pcts", [])

        exact = 0
        fuzzy = 0
        unmatched = 0
        skipped = 0
        absentee = 0

        for row in rows:
            if row.get("absentee"):
                absentee += 1
                continue
            if row.get("skip"):
                skipped += 1
                continue
            eff = _effective_match(row)
            method = row.get("match_method", "")
            if not eff:
                unmatched += 1
            elif method in _FUZZY_METHODS and not row.get("override"):
                fuzzy += 1
            else:
                exact += 1

        result.append({
            "county": county_name,
            "precincts": len(rows),
            "shapefile_pcts": len(shapefile_pcts),
            "orphan_count": _orphan_count(rows, shapefile_pcts),
            "exact": exact,
            "fuzzy": fuzzy,
            "unmatched": unmatched,
            "skipped": skipped,
            "absentee": absentee,
            "status": _county_status(rows, shapefile_pcts),
            "finalized": county_data.get("finalized", False),
        })

    return {"counties": result}


@router.get("/county/{county_name}")
def get_county(request: Request, county_name: str):
    """Return full county data for the editor."""
    session = request.state.session
    counties: dict = session.get("counties")
    if counties is None:
        raise HTTPException(422, "No crosswalk results — run the crosswalk first")

    county_key = county_name.upper()
    if county_key not in counties:
        raise HTTPException(404, f"County '{county_name}' not found")

    county_data = counties[county_key]
    shapefile_pcts = sorted(county_data.get("shapefile_pcts", []))

    return {
        "county": county_data["county"],
        "rows": county_data["rows"],
        "shapefile_pcts": shapefile_pcts,
        "pct_to_uid": county_data.get("pct_to_uid"),
        # Tells the frontend which identifier space shapefile_pcts + rows are
        # in. True → identifiers are UID names (no PCT labels needed).
        # False → identifiers are PCTs and pct_to_uid may carry UID labels.
        "uses_uid_keys": county_data.get("uses_uid_keys", False),
        "finalized": county_data.get("finalized", False),
    }


class SaveCountyRequest(BaseModel):
    rows: list[dict]


@router.post("/county/{county_name}")
def save_county(request: Request, county_name: str, body: SaveCountyRequest):
    """Replace the county's rows with edited data."""
    session = request.state.session
    counties: dict = session.get("counties")
    if counties is None:
        raise HTTPException(422, "No crosswalk results — run the crosswalk first")

    county_key = county_name.upper()
    if county_key not in counties:
        raise HTTPException(404, f"County '{county_name}' not found")

    counties[county_key]["rows"] = body.rows
    return {"status": "ok", "rows_saved": len(body.rows)}


@router.post("/county/{county_name}/finalize")
def finalize_county(request: Request, county_name: str):
    """Toggle the finalized flag for a county."""
    session = request.state.session
    counties: dict = session.get("counties")
    if counties is None:
        raise HTTPException(422, "No crosswalk results — run the crosswalk first")

    county_key = county_name.upper()
    if county_key not in counties:
        raise HTTPException(404, f"County '{county_name}' not found")

    current = counties[county_key].get("finalized", False)
    counties[county_key]["finalized"] = not current
    return {"finalized": counties[county_key]["finalized"]}
