"""Tests for GPKG export — keyed by reporting unit."""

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
    """Output is keyed by reporting unit, with base_pcts showing shapefile match."""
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

        # precinct = reporting unit name, not shapefile PCT
        assert set(loaded["precinct"]) == {"rA", "rB"}

        # base_pcts shows shapefile match
        assert "base_pcts" in loaded.columns
        row_a = loaded[loaded["precinct"] == "rA"].iloc[0]
        assert row_a["base_pcts"] == "A"

        # unique_id = reporting name (no county -> just precinct)
        assert "unique_id" in loaded.columns
        assert set(loaded["unique_id"]) == {"rA", "rB"}

        # fid should not be present
        assert "fid" not in loaded.columns


def test_export_with_unmatched():
    """Unmatched reporting precincts are excluded, but their shapefile PCTs
    still appear if they exist in the shapefile (as orphans)."""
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
        # A is matched; rX has no shapefile match so it is excluded
        # but all shapefile PCTs (only A) are still present
        assert len(loaded) == 1


def test_export_shared_pct_separate_rows():
    """Multiple SOS precincts -> same shapefile PCT -> each gets own row.

    Previously results were merged; now each reporting unit is preserved
    as its own row with the same geometry.
    """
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
        # Three reporting units, not two shapefile PCTs
        assert len(loaded) == 3

        row_1a = loaded[loaded["precinct"] == "Ward1A"].iloc[0]
        assert row_1a["votes_dem"] == 100
        assert row_1a["votes_rep"] == 50
        assert row_1a["base_pcts"] == "X"

        row_1b = loaded[loaded["precinct"] == "Ward1B"].iloc[0]
        assert row_1b["votes_dem"] == 60
        assert row_1b["votes_rep"] == 30
        assert row_1b["base_pcts"] == "X"

        row_2 = loaded[loaded["precinct"] == "Ward2"].iloc[0]
        assert row_2["votes_dem"] == 200
        assert row_2["votes_rep"] == 75
        assert row_2["base_pcts"] == "Y"


def test_export_pipe_separated_consolidation():
    """One SOS precinct -> multiple shapefile PCTs (pipe-separated) -> unary_union geometry."""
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
        assert len(loaded) == 2  # r1 and r2

        row_r1 = loaded[loaded["precinct"] == "r1"].iloc[0]
        assert row_r1["votes"] == 100
        assert row_r1["base_pcts"] == "A|B"
        # Geometry should be the union of A and B (wider than either alone)
        assert row_r1.geometry.area > gdf.iloc[0].geometry.area

        row_r2 = loaded[loaded["precinct"] == "r2"].iloc[0]
        assert row_r2["votes"] == 50
        assert row_r2["base_pcts"] == "C"


def test_export_orphan_shapefile_pcts_included():
    """Shapefile PCTs not referenced by any crosswalk row still appear
    in the output with zeroed results."""
    gdf = _make_gdf(["A", "B", "C"])
    csv_df = pd.DataFrame({
        "precinct": ["rA"],
        "votes": [100],
    })
    crosswalk = pd.DataFrame({
        "precinct_report": ["rA"],
        "pct_matched":     ["A"],
        "manual_match":    [""],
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
        # Matched report precinct + 2 orphan shapefile PCTs
        assert len(loaded) == 3
        assert set(loaded["precinct"]) == {"rA", "B", "C"}

        row_a = loaded[loaded["precinct"] == "rA"].iloc[0]
        assert row_a["votes"] == 100
        assert row_a["base_pcts"] == "A"

        # Orphans: precinct = shapefile name, base_pcts = same
        row_b = loaded[loaded["precinct"] == "B"].iloc[0]
        assert row_b["votes"] == 0
        assert row_b["base_pcts"] == "B"

        # All rows have geometry
        assert loaded.geometry.notna().all()


def test_export_with_county_column():
    """When crosswalk includes a county column, output includes county
    and unique_id = county-:-precinct_report."""
    gdf = _make_gdf(["A", "B"])
    csv_df = pd.DataFrame({
        "precinct": ["rA", "rB"],
        "votes": [100, 200],
    })
    crosswalk = pd.DataFrame({
        "precinct_report": ["rA", "rB"],
        "pct_matched":     ["A",  "B"],
        "manual_match":    ["",   ""],
        "county":          ["WAKE", "WAKE"],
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
        assert len(loaded) == 2
        assert "county" in loaded.columns
        assert "unique_id" in loaded.columns
        assert set(loaded["county"]) == {"WAKE"}
        # unique_id uses reporting name
        assert set(loaded["unique_id"]) == {"WAKE-:-rA", "WAKE-:-rB"}


def test_export_orphan_with_county_map():
    """Orphan PCTs get county from orphan_county_map in crosswalk.attrs
    (simple-key mode, no shapefile_county_col)."""
    gdf = _make_gdf(["A", "B"])
    csv_df = pd.DataFrame({
        "precinct": ["rA"],
        "votes": [100],
    })
    crosswalk = pd.DataFrame({
        "precinct_report": ["rA"],
        "pct_matched":     ["A"],
        "manual_match":    [""],
        "county":          ["WAKE"],
    })
    crosswalk.attrs["orphan_county_map"] = {"B": "DURHAM"}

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
        assert len(loaded) == 2

        # Matched: precinct = reporting name
        row_a = loaded[loaded["precinct"] == "rA"].iloc[0]
        assert row_a["county"] == "WAKE"
        assert row_a["unique_id"] == "WAKE-:-rA"
        assert row_a["base_pcts"] == "A"

        # Orphan: precinct = shapefile name (no reporting unit)
        row_b = loaded[loaded["precinct"] == "B"].iloc[0]
        assert row_b["county"] == "DURHAM"
        assert row_b["unique_id"] == "DURHAM-:-B"
        assert row_b["votes"] == 0
        assert row_b["base_pcts"] == "B"


def test_export_duplicate_pct_names_across_counties():
    """Duplicate PCT names in different counties must each get their own
    geometry — the compound (county, pct) key prevents overwrites.
    Output is keyed by reporting unit, not shapefile PCT."""
    # "Town Hall" in two counties with different geometries
    gdf = gpd.GeoDataFrame(
        {"CTY": ["ALPHA", "ALPHA", "BETA", "BETA"],
         "PCT": ["Town Hall", "Library", "Town Hall", "School"]},
        geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1),
                  box(10, 10, 11, 11), box(11, 10, 12, 11)],
        crs="EPSG:4326",
    )
    csv_df = pd.DataFrame({
        "precinct": ["rTH_A", "rLib", "rTH_B", "rSch"],
        "votes": [100, 200, 300, 400],
    })
    crosswalk = pd.DataFrame({
        "precinct_report": ["rTH_A", "rLib", "rTH_B", "rSch"],
        "pct_matched":     ["Town Hall", "Library", "Town Hall", "School"],
        "manual_match":    ["", "", "", ""],
        "county":          ["ALPHA", "ALPHA", "BETA", "BETA"],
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
            shapefile_county_col="CTY",
        )
        loaded = gpd.read_file(result)
        assert len(loaded) == 4  # all four reporting units

        # Precinct = reporting name, base_pcts = shapefile name
        alpha_th = loaded[loaded["precinct"] == "rTH_A"].iloc[0]
        beta_th = loaded[loaded["precinct"] == "rTH_B"].iloc[0]
        assert alpha_th["votes"] == 100
        assert beta_th["votes"] == 300
        assert alpha_th["base_pcts"] == "Town Hall"
        assert beta_th["base_pcts"] == "Town Hall"
        # Different geometries (one near origin, one near (10,10))
        assert alpha_th.geometry.centroid.x < 5
        assert beta_th.geometry.centroid.x > 5

        # unique_id uses reporting name
        assert alpha_th["unique_id"] == "ALPHA-:-rTH_A"
        assert beta_th["unique_id"] == "BETA-:-rTH_B"


def test_export_duplicate_csv_precinct_names_no_double_count():
    """When the same precinct name appears in different counties in both
    the CSV and crosswalk, each county must get only its own votes —
    not the combined total from all counties (double-counting bug)."""
    gdf = gpd.GeoDataFrame(
        {"CTY": ["ALPHA", "BETA"],
         "PCT": ["Town Hall", "Town Hall"]},
        geometry=[box(0, 0, 1, 1), box(10, 10, 11, 11)],
        crs="EPSG:4326",
    )
    # Same precinct name in both counties' CSV rows
    csv_df = pd.DataFrame({
        "precinct": ["Town Hall", "Town Hall"],
        "csv_county": ["ALPHA", "BETA"],
        "votes": [100, 300],
    })
    crosswalk = pd.DataFrame({
        "precinct_report": ["Town Hall", "Town Hall"],
        "pct_matched":     ["Town Hall", "Town Hall"],
        "manual_match":    ["", ""],
        "county":          ["ALPHA", "BETA"],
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
            shapefile_county_col="CTY",
            csv_county_col="csv_county",
        )
        loaded = gpd.read_file(result)
        assert len(loaded) == 2

        alpha = loaded[loaded["county"] == "ALPHA"].iloc[0]
        beta = loaded[loaded["county"] == "BETA"].iloc[0]

        # Each county should get ONLY its own votes, not the combined total
        assert alpha["votes"] == 100
        assert beta["votes"] == 300


def test_export_duplicate_pct_orphan_across_counties():
    """Orphan PCTs with duplicate names across counties each get their
    own row with correct county and geometry."""
    gdf = gpd.GeoDataFrame(
        {"CTY": ["ALPHA", "BETA"],
         "PCT": ["Town Hall", "Town Hall"]},
        geometry=[box(0, 0, 1, 1), box(10, 10, 11, 11)],
        crs="EPSG:4326",
    )
    csv_df = pd.DataFrame({"precinct": pd.Series([], dtype=str), "votes": pd.Series([], dtype=float)})
    crosswalk = pd.DataFrame({
        "precinct_report": pd.Series([], dtype=str),
        "pct_matched": pd.Series([], dtype=str),
        "manual_match": pd.Series([], dtype=str),
        "county": pd.Series([], dtype=str),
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
            shapefile_county_col="CTY",
        )
        loaded = gpd.read_file(result)
        # Both orphan "Town Hall" rows must appear
        assert len(loaded) == 2
        assert loaded.geometry.notna().all()
        assert set(loaded["unique_id"]) == {"ALPHA-:-Town Hall", "BETA-:-Town Hall"}


def test_export_duplicate_shapefile_rows_union_geometry():
    """When a shapefile has duplicate rows for the same (county, pct) key
    (e.g. a real polygon plus slivers), all geometries must be unioned
    rather than last-write-wins overwriting the real polygon."""
    # Brooklyn scenario: 1 real polygon + 2 slivers for same key
    real_geom = box(0, 0, 10, 10)  # area = 100
    sliver1 = box(0, 0, 0.001, 0.001)  # area ≈ 0
    sliver2 = box(0.001, 0, 0.002, 0.001)  # area ≈ 0
    gdf = gpd.GeoDataFrame(
        {"CTY": ["BROOK", "BROOK", "BROOK", "POMFRET"],
         "PCT": ["Town Hall", "Town Hall", "Town Hall", "School"]},
        geometry=[sliver1, real_geom, sliver2, box(20, 20, 30, 30)],
        crs="EPSG:4326",
    )
    csv_df = pd.DataFrame({
        "precinct": ["rTH", "rSch"],
        "votes": [100, 200],
    })
    crosswalk = pd.DataFrame({
        "precinct_report": ["rTH", "rSch"],
        "pct_matched":     ["Town Hall", "School"],
        "manual_match":    ["", ""],
        "county":          ["BROOK", "POMFRET"],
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
            shapefile_county_col="CTY",
        )
        loaded = gpd.read_file(result)
        assert len(loaded) == 2

        # precinct = reporting name, not shapefile name
        row_th = loaded[loaded["precinct"] == "rTH"].iloc[0]
        assert row_th["base_pcts"] == "Town Hall"
        # Geometry must include the real polygon, not just slivers.
        # Union of real + slivers should have area >= the real polygon.
        assert row_th.geometry.area >= real_geom.area
        assert row_th["votes"] == 100
