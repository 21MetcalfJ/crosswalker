"""Tests for geometry consolidation."""

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

from crosswalker.consolidator import consolidate


def _make_gdf(pct_names: list[str]) -> gpd.GeoDataFrame:
    """Build a tiny shapefile GeoDataFrame with square polygons."""
    return gpd.GeoDataFrame(
        {"PCT": pct_names},
        geometry=[box(i, 0, i + 1, 1) for i in range(len(pct_names))],
        crs="EPSG:4326",
    )


def test_one_to_one():
    gdf = _make_gdf(["A", "B"])
    xwalk = pd.DataFrame({
        "precinct_report": ["rA", "rB"],
        "pct_matched":     ["A",  "B"],
        "manual_match":    ["",   ""],
    })
    result = consolidate(xwalk, gdf, pct_col="PCT")
    assert len(result) == 2
    assert result.loc[result["precinct_report"] == "rA", "geometry"].iloc[0] is not None


def test_consolidation_many_to_one():
    gdf = _make_gdf(["A", "B", "C"])
    xwalk = pd.DataFrame({
        "precinct_report": ["r_AB"],
        "pct_matched":     [""],
        "manual_match":    ["A|B"],
    })
    result = consolidate(xwalk, gdf, pct_col="PCT")
    assert len(result) == 1
    geom = result.iloc[0].geometry
    # Union of A (box 0,0,1,1) and B (box 1,0,2,1) should span x=0..2
    assert abs(geom.area - 2.0) < 0.01


def test_split_one_to_many():
    gdf = _make_gdf(["A"])
    xwalk = pd.DataFrame({
        "precinct_report": ["r1", "r2"],
        "pct_matched":     ["A",  "A"],
        "manual_match":    ["",   ""],
    })
    result = consolidate(xwalk, gdf, pct_col="PCT")
    assert len(result) == 2
    # Both rows get the same geometry
    assert result.iloc[0].geometry.equals(result.iloc[1].geometry)


def test_unmatched_gets_none_geometry():
    gdf = _make_gdf(["A"])
    xwalk = pd.DataFrame({
        "precinct_report": ["rA", "rX"],
        "pct_matched":     ["A",  ""],
        "manual_match":    ["",   ""],
    })
    result = consolidate(xwalk, gdf, pct_col="PCT")
    assert len(result) == 2
    unmatched = result[result["precinct_report"] == "rX"]
    assert unmatched.iloc[0].geometry is None
    assert unmatched.iloc[0]["_unmatched"] is True
