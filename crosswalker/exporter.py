"""GPKG export — joins geometry with CSV results, consolidating shared PCTs."""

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
) -> Path:
    """Export a GeoPackage keyed by shapefile PCT with summed results.

    When multiple reporting precincts map to the same shapefile PCT,
    their results are summed into one row.  When one reporting precinct
    maps to multiple shapefile PCTs (pipe-separated), the geometry is
    unary_union'd and results are kept as-is.

    Parameters
    ----------
    crosswalk : DataFrame
        Columns: precinct_report, pct_matched, manual_match.
    shapefile_gdf : GeoDataFrame
        Original shapefile with geometry.
    csv_df : DataFrame
        Election results.
    csv_precinct_col : str
        Precinct column in csv_df.
    results_cols : list[str]
        Result columns to include from csv_df.
    shapefile_pct_col : str
        Precinct column in shapefile_gdf.
    output_path : Path
        Where to write the .gpkg file.
    """
    output_path = Path(output_path)

    # 1. Compute effective shapefile PCT for each crosswalk row
    xw = crosswalk.copy()
    manual = xw["manual_match"].fillna("").str.strip()
    matched = xw["pct_matched"].fillna("").str.strip()
    xw["effective_pct"] = manual.where(manual != "", matched)

    # Drop rows with no effective match
    xw = xw[xw["effective_pct"] != ""].copy()

    # 2. Prepare CSV results keyed by precinct_report
    keep_cols = [csv_precinct_col] + [c for c in results_cols if c in csv_df.columns]
    results = csv_df[keep_cols].copy()
    results = results.rename(columns={csv_precinct_col: "precinct_report"})

    # Sum if multiple CSV rows per reporting precinct (long-format data)
    num_cols = [c for c in results_cols if c in results.columns]
    if num_cols:
        results = results.groupby("precinct_report", as_index=False)[num_cols].sum()

    # 3. Join results to crosswalk rows
    merged = xw.merge(results, on="precinct_report", how="left")

    # 4. Group by effective shapefile PCT — sum results across reporting precincts
    agg = {col: "sum" for col in num_cols if col in merged.columns}
    if agg:
        grouped = merged.groupby("effective_pct", as_index=False).agg(agg)
    else:
        grouped = merged[["effective_pct"]].drop_duplicates().reset_index(drop=True)

    # 5. Build geometry: shapefile PCT name → geometry lookup
    pct_to_geom: dict[str, object] = {}
    for _, row in shapefile_gdf.iterrows():
        key = str(row[shapefile_pct_col]).strip()
        pct_to_geom[key] = row.geometry

    geometries = []
    for eff in grouped["effective_pct"]:
        pcts = [p.strip() for p in eff.split("|") if p.strip()]
        geoms = [pct_to_geom[p] for p in pcts if p in pct_to_geom]
        if not geoms:
            geometries.append(None)
        elif len(geoms) == 1:
            geometries.append(geoms[0])
        else:
            geometries.append(unary_union(geoms))

    grouped = gpd.GeoDataFrame(grouped, geometry=geometries, crs=shapefile_gdf.crs)

    # 6. Drop rows with no geometry (unresolved matches)
    grouped = grouped[grouped.geometry.notna()].copy()
    grouped = grouped.rename(columns={"effective_pct": "precinct"})

    # 7. Write GPKG
    output_path.parent.mkdir(parents=True, exist_ok=True)
    grouped.to_file(output_path, driver="GPKG")

    return output_path
