"""Crosswalk route — POST /api/crosswalk/run."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from crosswalker.matcher import attach_sub_polygons, match_precincts

router = APIRouter()


def _normalize_county_key(s: str) -> str:
    """Normalize a county name for matching: upper, strip, & → AND."""
    return s.upper().strip().replace("&", "AND").replace("  ", " ")


def _emit_pct_to_uid(
    uid_name_to_pct: dict[str, str] | None,
    uid_run_won: bool,
    uses_uid: bool,
) -> dict[str, list[str]] | None:
    """Build the PCT→[UID names] map the frontend uses to label PCTs.

    Returned only when the winning matcher run actually spoke UIDs
    (``uid_run_won``). Emitting it on a PCT-won run makes the editor paint
    PCT values with UID codes — the "runs UID, shows PCT" apples-to-oranges
    complaint. In the ``uses_uid`` path the row identifiers themselves are
    UID names, so no label map is needed; return None.

    Value type is ``list[str]``: two UID names can share the same PCT
    (shared polling site), and the earlier inverse-dict form silently
    dropped all but one code — losing QC information.
    """
    if uses_uid or not uid_run_won or not uid_name_to_pct:
        return None
    out: dict[str, list[str]] = {}
    for uid_name, pct in uid_name_to_pct.items():
        out.setdefault(pct, []).append(uid_name)
    return out


def _with_sub_polygons(result_df, shapefile_names: list[str], fips: str):
    """Give each precinct the polygon pieces the shapefile draws separately (UT ``02HOWL`` +
    ``02HOWL:M``), as 2026-pipeline's county matching does; the match run's attrs are kept."""
    attrs = dict(result_df.attrs)
    out = attach_sub_polygons(result_df, shapefile_names, fips)
    out.attrs.update(attrs)
    return out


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
        has_uid = "UNIQUE_ID" in gdf.columns

        # Per-county: extract identifiers from shapefile.
        # When PCT has duplicates (shared polling sites) and UNIQUE_ID
        # exists, use UID name portions as the primary identifiers so no
        # features are lost to deduplication.
        shp_names_by_county: dict[str, list[str]] = {}
        shp_uids_by_county: dict[str, list[str] | None] = {}
        shp_uid_to_pct_by_county: dict[str, dict[str, str] | None] = {}
        shp_uses_uid_keys: dict[str, bool] = {}
        shp_fips_by_county: dict[str, str] = {}
        for county_key in gdf["_county_key"].unique():
            county_gdf = gdf[gdf["_county_key"] == county_key]
            pct_vals = county_gdf[pct_col].dropna().astype(str).str.strip().tolist()
            pct_unique = list(dict.fromkeys(pct_vals))
            pct_has_dupes = len(pct_vals) > len(pct_unique)

            # Per-county UID presence: has_uid is the file-wide check, but a
            # given county may have all-null UNIQUE_ID values. Downgrade this
            # county to the no-UID path in that case — otherwise pct_has_dupes
            # would silently empty the roster (uid_map ends up {}).
            county_has_uid = has_uid and not county_gdf["UNIQUE_ID"].dropna().empty if has_uid else False

            if county_has_uid:
                uid_map: dict[str, str] = {}
                for _, srow in county_gdf[[pct_col, "UNIQUE_ID"]].dropna().iterrows():
                    uid_raw = str(srow["UNIQUE_ID"]).strip()
                    uid_name = uid_raw.split("-:-", 1)[1].strip() if "-:-" in uid_raw else uid_raw.strip()
                    pct_val = str(srow[pct_col]).strip()
                    if uid_name and pct_val:
                        uid_map.setdefault(uid_name, pct_val)
                shp_uid_to_pct_by_county[county_key] = uid_map

                if pct_has_dupes:
                    # PCT not unique — use UID names as primary identifiers so
                    # shared-PCT features stay distinct. In this path there is
                    # no dual PCT-run alternate: a PCT-run would necessarily
                    # be worse (fewer candidates than distinct features).
                    uid_names = list(uid_map.keys())
                    shp_names_by_county[county_key] = uid_names
                    shp_uids_by_county[county_key] = None
                    shp_uses_uid_keys[county_key] = True
                else:
                    shp_names_by_county[county_key] = pct_unique
                    shp_uids_by_county[county_key] = (
                        county_gdf["UNIQUE_ID"].dropna().astype(str).str.strip().unique().tolist()
                    )
                    shp_uses_uid_keys[county_key] = False
            else:
                shp_names_by_county[county_key] = pct_unique
                shp_uids_by_county[county_key] = None
                shp_uid_to_pct_by_county[county_key] = None
                shp_uses_uid_keys[county_key] = False

            if fips_col and fips_col in county_gdf.columns and not county_gdf[fips_col].dropna().empty:
                shp_fips_by_county[county_key] = str(county_gdf[fips_col].dropna().iloc[0]).strip()

        # Iterate all counties from BOTH sources
        all_county_keys = sorted(
            set(csv_df["_county_key"].unique()) | set(gdf["_county_key"].unique())
        )

        for county_key in all_county_keys:
            county_csv = csv_df[csv_df["_county_key"] == county_key]
            shapefile_names = shp_names_by_county.get(county_key, [])
            fips = shp_fips_by_county.get(county_key, "")
            uses_uid = shp_uses_uid_keys.get(county_key, False)

            report_names = (
                county_csv[csv_pct_col].dropna().astype(str).str.strip().unique().tolist()
                if not county_csv.empty else []
            )

            uid_name_to_pct = shp_uid_to_pct_by_county.get(county_key)
            if uses_uid:
                # UID names are already the primary candidates — shapefile_names
                # IS the UID-name list. Frontend labels display UID names as-is;
                # no pct_to_uid is needed (identifier space is UID).
                result_df = match_precincts(report_names, shapefile_names, fips=fips)
                uid_run_won = True  # semantically: identifiers are UID names
            else:
                unique_ids = shp_uids_by_county.get(county_key)
                result_df = match_precincts(report_names, shapefile_names, fips=fips, unique_ids=unique_ids, uid_name_to_pct=uid_name_to_pct)
                uid_run_won = bool(result_df.attrs.get("uid_run_won", False))
            result_df = _with_sub_polygons(result_df, shapefile_names, fips)
            rows = [_row_from_matcher(r) for r in result_df.to_dict(orient="records")]

            # Only expose UID labels when we actually matched on UIDs.
            # Emitting pct_to_uid on a PCT-run makes the frontend paint PCT
            # values with UID codes — apples-to-oranges.
            pct_to_uid = _emit_pct_to_uid(uid_name_to_pct, uid_run_won, uses_uid)

            counties[county_key] = {
                "county": county_key,
                "rows": rows,
                "shapefile_pcts": shapefile_names,
                "pct_to_uid": pct_to_uid,
                "uses_uid_keys": uses_uid,
                "finalized": False,
            }

    else:
        # No county columns — single "ALL" group
        fips = ""
        if fips_col and fips_col in gdf.columns and not gdf[fips_col].dropna().empty:
            fips = str(gdf[fips_col].dropna().iloc[0]).strip()

        pct_vals = gdf[pct_col].dropna().astype(str).str.strip().tolist()
        pct_unique = list(dict.fromkeys(pct_vals))
        report_names = csv_df[csv_pct_col].dropna().astype(str).str.strip().unique().tolist()

        uid_name_to_pct = None
        uses_uid = False
        uid_run_won = False
        # Same per-county rule as above: guard against an all-null UNIQUE_ID
        # column even when the column exists.
        has_uid_here = (
            "UNIQUE_ID" in gdf.columns and not gdf["UNIQUE_ID"].dropna().empty
        )
        if has_uid_here:
            uid_name_to_pct = {}
            for _, srow in gdf[[pct_col, "UNIQUE_ID"]].dropna().iterrows():
                uid_raw = str(srow["UNIQUE_ID"]).strip()
                uid_name = uid_raw.split("-:-", 1)[1].strip() if "-:-" in uid_raw else uid_raw.strip()
                pct_val = str(srow[pct_col]).strip()
                if uid_name and pct_val:
                    uid_name_to_pct.setdefault(uid_name, pct_val)

            if len(pct_vals) > len(pct_unique):
                # PCT not unique — use UID names as primary
                shapefile_names = list(uid_name_to_pct.keys())
                uses_uid = True
                uid_run_won = True
                result_df = match_precincts(report_names, shapefile_names, fips=fips)
            else:
                shapefile_names = pct_unique
                unique_ids = gdf["UNIQUE_ID"].dropna().astype(str).str.strip().unique().tolist()
                result_df = match_precincts(report_names, shapefile_names, fips=fips, unique_ids=unique_ids, uid_name_to_pct=uid_name_to_pct)
                uid_run_won = bool(result_df.attrs.get("uid_run_won", False))
        else:
            shapefile_names = pct_unique
            result_df = match_precincts(report_names, shapefile_names, fips=fips)

        result_df = _with_sub_polygons(result_df, shapefile_names, fips)
        rows = [_row_from_matcher(r) for r in result_df.to_dict(orient="records")]

        pct_to_uid = _emit_pct_to_uid(uid_name_to_pct, uid_run_won, uses_uid)

        counties["ALL"] = {
            "county": "All Precincts",
            "rows": rows,
            "shapefile_pcts": shapefile_names,
            "pct_to_uid": pct_to_uid,
            "uses_uid_keys": uses_uid,
            "finalized": False,
        }

    session["counties"] = counties

    total_counties = len(counties)
    total_precincts = sum(len(c["rows"]) for c in counties.values())

    return {
        "total_counties": total_counties,
        "total_precincts": total_precincts,
    }
