"""GPKG export — joins consolidated geometry with CSV results."""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import pandas as pd

from crosswalker.consolidator import consolidate


def export_gpkg(
    crosswalk: pd.DataFrame,
    shapefile_gdf: gpd.GeoDataFrame,
    csv_df: pd.DataFrame,
    csv_precinct_col: str,
    results_cols: list[str],
    shapefile_pct_col: str,
    output_path: Path | str,
) -> Path:
    """Export a GeoPackage with geometry + results attributes.

    Parameters
    ----------
    crosswalk : DataFrame
        Reviewed crosswalk with precinct_report, pct_matched, manual_match.
    shapefile_gdf : GeoDataFrame
        Original shapefile data.
    csv_df : DataFrame
        Original CSV election results.
    csv_precinct_col : str
        Column name in csv_df that holds precinct identifiers.
    results_cols : list[str]
        Column names from csv_df to include as attributes.
    shapefile_pct_col : str
        Column name in shapefile_gdf for precinct identifiers.
    output_path : Path
        Where to write the .gpkg file.

    Returns
    -------
    Path to the written file.
    """
    output_path = Path(output_path)

    # 1. Consolidate geometry
    geo = consolidate(crosswalk, shapefile_gdf, pct_col=shapefile_pct_col)

    # 2. Prepare CSV results keyed by precinct_report
    keep_cols = [csv_precinct_col] + [c for c in results_cols if c in csv_df.columns]
    results = csv_df[keep_cols].copy()
    results = results.rename(columns={csv_precinct_col: "precinct_report"})

    # If multiple CSV rows per precinct (e.g. long-format), sum numeric columns
    group_cols = [c for c in results_cols if c in results.columns]
    if group_cols:
        results = results.groupby("precinct_report", as_index=False)[group_cols].sum()

    # 3. Join geometry + results
    merged = geo.merge(results, on="precinct_report", how="left")

    # 4. Drop rows with no geometry (unmatched)
    merged = merged[merged.geometry.notna()].copy()
    merged = merged.drop(columns=["_unmatched"], errors="ignore")

    # 5. Write GPKG
    output_path.parent.mkdir(parents=True, exist_ok=True)
    merged.to_file(output_path, driver="GPKG")

    return output_path
