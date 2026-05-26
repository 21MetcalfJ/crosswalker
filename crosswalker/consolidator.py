"""Geometry consolidation for reviewed crosswalk matches.

Takes a reviewed crosswalk DataFrame and a shapefile GeoDataFrame,
produces a GeoDataFrame keyed by reported precinct with geometry:

- 1:1 match: geometry copied directly
- Many-shapefile-to-one-report (consolidation): unary_union
- One-shapefile-to-many-report (split): same geometry on each row
- Unmatched: None geometry + _unmatched flag
"""

from __future__ import annotations

import geopandas as gpd
import pandas as pd
from shapely.ops import unary_union


def consolidate(
    crosswalk: pd.DataFrame,
    shapefile_gdf: gpd.GeoDataFrame,
    pct_col: str = "PCT",
) -> gpd.GeoDataFrame:
    """Build a GeoDataFrame keyed by reported precinct.

    Parameters
    ----------
    crosswalk : DataFrame
        Must have columns: precinct_report, pct_matched, manual_match.
        ``manual_match`` can contain pipe-separated PCTs for consolidation.
    shapefile_gdf : GeoDataFrame
        Must have ``pct_col`` and ``geometry`` columns.
    pct_col : str
        Column name in shapefile_gdf that holds precinct identifiers.

    Returns
    -------
    GeoDataFrame
        One row per reported precinct, with geometry and an ``_unmatched`` flag.
    """
    # Build a lookup: shapefile PCT name -> geometry
    pct_to_geom: dict[str, object] = {}
    for _, row in shapefile_gdf.iterrows():
        key = str(row[pct_col]).strip()
        pct_to_geom[key] = row.geometry

    out_rows: list[dict] = []

    for _, xrow in crosswalk.iterrows():
        precinct_report = xrow["precinct_report"]
        manual = str(xrow.get("manual_match", "") or "").strip()
        matched = str(xrow.get("pct_matched", "") or "").strip()

        # Effective match: manual_match overrides pct_matched
        effective = manual if manual else matched
        if not effective:
            out_rows.append({
                "precinct_report": precinct_report,
                "geometry": None,
                "_unmatched": True,
            })
            continue

        # Parse pipe-separated PCTs
        pcts = [p.strip() for p in effective.split("|") if p.strip()]

        # Collect geometries
        geoms = [pct_to_geom[p] for p in pcts if p in pct_to_geom]

        if not geoms:
            out_rows.append({
                "precinct_report": precinct_report,
                "geometry": None,
                "_unmatched": True,
            })
            continue

        if len(geoms) == 1:
            geom = geoms[0]
        else:
            geom = unary_union(geoms)

        out_rows.append({
            "precinct_report": precinct_report,
            "geometry": geom,
            "_unmatched": False,
        })

    result = gpd.GeoDataFrame(out_rows, crs=shapefile_gdf.crs)

    # Cast _unmatched back to Python object dtype so that identity checks
    # like ``value is True`` pass (pandas may upcast to numpy bool otherwise).
    result["_unmatched"] = result["_unmatched"].astype(object)

    return result
