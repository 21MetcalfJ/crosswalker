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


def test_export_shared_pct_consolidation():
    """Multiple SOS precincts → same shapefile PCT → results summed."""
    gdf = _make_gdf(["X", "Y"])
    csv_df = pd.DataFrame({
        "precinct": ["Ward1A", "Ward1B", "Ward2"],
        "votes_dem": [100, 60, 200],
        "votes_rep": [50, 30, 75],
    })
    crosswalk = pd.DataFrame({
        "precinct_report": ["Ward1A", "Ward1B", "Ward2"],
        "pct_matched":     ["",       "",       "Y"],
        "manual_match":    ["X",      "X",      ""],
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
        loaded = gpd.read_file(result)
        assert len(loaded) == 2  # X and Y

        row_x = loaded[loaded["precinct"] == "X"].iloc[0]
        assert row_x["votes_dem"] == 160  # 100 + 60
        assert row_x["votes_rep"] == 80   # 50 + 30

        row_y = loaded[loaded["precinct"] == "Y"].iloc[0]
        assert row_y["votes_dem"] == 200
        assert row_y["votes_rep"] == 75


def test_export_pipe_separated_consolidation():
    """One SOS precinct → multiple shapefile PCTs (pipe-separated) → unary_union geometry."""
    gdf = _make_gdf(["A", "B", "C"])
    csv_df = pd.DataFrame({
        "precinct": ["r1", "r2"],
        "votes": [100, 50],
    })
    crosswalk = pd.DataFrame({
        "precinct_report": ["r1",   "r2"],
        "pct_matched":     ["",     "C"],
        "manual_match":    ["A|B",  ""],
    })

    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / "test.gpkg"
        result = export_gpkg(
            crosswalk=crosswalk,
            shapefile_gdf=gdf,
            csv_df=csv_df,
            csv_precinct_col="precinct",
            results_cols=["votes"],
            shapefile_pct_col="PCT",
            output_path=out_path,
        )
        loaded = gpd.read_file(result)
        assert len(loaded) == 2  # "A|B" and "C"

        row_ab = loaded[loaded["precinct"] == "A|B"].iloc[0]
        assert row_ab["votes"] == 100
        # Geometry should be the union of A and B (wider than either alone)
        assert row_ab.geometry.area > gdf.iloc[0].geometry.area
