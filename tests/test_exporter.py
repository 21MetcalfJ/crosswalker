"""Tests for GPKG export."""

import tempfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

from crosswalker.exporter import export_gpkg


def _make_gdf(pct_names):
    return gpd.GeoDataFrame(
        {"PCT": pct_names},
        geometry=[box(i, 0, i + 1, 1) for i in range(len(pct_names))],
        crs="EPSG:4326",
    )


def test_export_basic():
    gdf = _make_gdf(["A", "B"])
    csv_df = pd.DataFrame({
        "precinct": ["rA", "rB"],
        "votes_dem": [100, 200],
        "votes_rep": [50, 75],
    })
    crosswalk = pd.DataFrame({
        "precinct_report": ["rA", "rB"],
        "pct_matched":     ["A",  "B"],
        "manual_match":    ["",   ""],
    })

    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / "test.gpkg"
        result = export_gpkg(
            crosswalk=crosswalk,
            shapefile_gdf=gdf,
            csv_df=csv_df,
            csv_precinct_col="precinct",
            results_cols=["votes_dem", "votes_rep"],
            shapefile_pct_col="PCT",
            output_path=out_path,
        )
        assert result.exists()
        loaded = gpd.read_file(result)
        assert len(loaded) == 2
        assert "votes_dem" in loaded.columns
        assert "votes_rep" in loaded.columns
        assert loaded["votes_dem"].sum() == 300


def test_export_with_unmatched():
    gdf = _make_gdf(["A"])
    csv_df = pd.DataFrame({
        "precinct": ["rA", "rX"],
        "votes_dem": [100, 50],
    })
    crosswalk = pd.DataFrame({
        "precinct_report": ["rA", "rX"],
        "pct_matched":     ["A",  ""],
        "manual_match":    ["",   ""],
    })

    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / "test.gpkg"
        result = export_gpkg(
            crosswalk=crosswalk,
            shapefile_gdf=gdf,
            csv_df=csv_df,
            csv_precinct_col="precinct",
            results_cols=["votes_dem"],
            shapefile_pct_col="PCT",
            output_path=out_path,
        )
        loaded = gpd.read_file(result)
        # Unmatched rows are excluded from GPKG (no geometry)
        assert len(loaded) == 1
