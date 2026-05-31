"""Integration tests for API routes using TestClient."""

import io
import json
import tempfile
import zipfile
from pathlib import Path

import geopandas as gpd
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import box

from crosswalker.app import app


@pytest.fixture
def client():
    return TestClient(app)


def _make_csv_bytes(rows):
    """Build a CSV file from a list of dicts."""
    import csv
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def test_upload_csv(client):
    csv_bytes = _make_csv_bytes([
        {"precinct": "PCT1", "votes_dem": 100, "votes_rep": 50},
        {"precinct": "PCT2", "votes_dem": 200, "votes_rep": 75},
    ])
    resp = client.post(
        "/api/upload/csv",
        files={"file": ("test.csv", csv_bytes, "text/csv")},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["rows"] == 2
    assert "precinct" in data["columns"]


def _make_shapefile_zip():
    """Create a tiny shapefile .zip in memory."""
    gdf = gpd.GeoDataFrame(
        {"PCT": ["Alpha", "Beta", "Gamma"]},
        geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1), box(2, 0, 3, 1)],
        crs="EPSG:4326",
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        shp_path = Path(tmpdir) / "test.shp"
        gdf.to_file(shp_path)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for f in Path(tmpdir).glob("test.*"):
                zf.write(f, f.name)
        return buf.getvalue()


def test_full_flow(client):
    """Upload → configure → crosswalk/run → counties → county/{name} → export."""
    # 1. Upload shapefile
    shp_zip = _make_shapefile_zip()
    resp = client.post(
        "/api/upload/shapefile",
        files={"file": ("test.zip", shp_zip, "application/zip")},
    )
    assert resp.status_code == 200

    # 2. Upload CSV
    csv_bytes = _make_csv_bytes([
        {"precinct": "Alpha", "votes_dem": 100, "votes_rep": 50},
        {"precinct": "Beta",  "votes_dem": 200, "votes_rep": 75},
        {"precinct": "Delta", "votes_dem": 10,  "votes_rep": 5},
    ])
    resp = client.post(
        "/api/upload/csv",
        files={"file": ("results.csv", csv_bytes, "text/csv")},
    )
    assert resp.status_code == 200

    # 3. Configure
    resp = client.post("/api/configure", json={
        "shapefile_pct_col": "PCT",
        "csv_precinct_col": "precinct",
        "results_cols": ["votes_dem", "votes_rep"],
    })
    assert resp.status_code == 200

    # 4. Run crosswalk — new response shape
    resp = client.post("/api/crosswalk/run")
    assert resp.status_code == 200
    data = resp.json()
    assert "total_counties" in data
    assert "total_precincts" in data
    assert data["total_counties"] == 1           # no county columns → "ALL"
    assert data["total_precincts"] == 3          # Alpha, Beta, Delta

    # 5. GET /api/counties — county summary
    resp = client.get("/api/counties")
    assert resp.status_code == 200
    counties = resp.json()["counties"]
    assert len(counties) == 1
    summary = counties[0]
    assert summary["county"] == "ALL"
    assert summary["precincts"] == 3
    assert summary["status"] in ("red", "yellow", "green")
    assert "orphan_count" in summary
    assert "finalized" in summary

    # 6. GET /api/county/{name}
    resp = client.get("/api/county/ALL")
    assert resp.status_code == 200
    county_data = resp.json()
    assert "rows" in county_data
    assert "shapefile_pcts" in county_data
    assert len(county_data["rows"]) == 3

    # Check row shape
    row = county_data["rows"][0]
    for field in ("precinct_sos", "pct_matched", "match_method", "confidence",
                  "override", "skip", "absentee", "fuzzy_candidate_2", "fuzzy_candidate_3"):
        assert field in row, f"Missing field: {field}"

    # 7. POST /api/county/{name} — save edited rows (set an override)
    rows = county_data["rows"]
    rows[0]["override"] = "Alpha"
    resp = client.post("/api/county/ALL", json={"rows": rows})
    assert resp.status_code == 200
    assert resp.json()["rows_saved"] == 3

    # 8. POST /api/county/{name}/finalize
    resp = client.post("/api/county/ALL/finalize")
    assert resp.status_code == 200
    assert resp.json()["finalized"] is True

    # Toggle back
    resp = client.post("/api/county/ALL/finalize")
    assert resp.status_code == 200
    assert resp.json()["finalized"] is False

    # 9. Export
    resp = client.post("/api/export")
    assert resp.status_code == 200
    assert len(resp.content) > 0  # Should get a binary GPKG file


def test_full_flow_with_counties(client):
    """Test per-county matching when county columns are configured."""
    # Build a shapefile with two counties
    gdf = gpd.GeoDataFrame(
        {
            "PCT": ["Alpha", "Beta", "Gamma", "Delta"],
            "COUNTY": ["ADAMS", "ADAMS", "BAKER", "BAKER"],
        },
        geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1), box(2, 0, 3, 1), box(3, 0, 4, 1)],
        crs="EPSG:4326",
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        shp_path = Path(tmpdir) / "test.shp"
        gdf.to_file(shp_path)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for f in Path(tmpdir).glob("test.*"):
                zf.write(f, f.name)
        shp_zip = buf.getvalue()

    resp = client.post(
        "/api/upload/shapefile",
        files={"file": ("test.zip", shp_zip, "application/zip")},
    )
    assert resp.status_code == 200

    csv_bytes = _make_csv_bytes([
        {"precinct": "Alpha", "county": "Adams", "votes_dem": 100},
        {"precinct": "Beta",  "county": "Adams", "votes_dem": 200},
        {"precinct": "Gamma", "county": "Baker", "votes_dem": 50},
        {"precinct": "Delta", "county": "Baker", "votes_dem": 75},
    ])
    resp = client.post(
        "/api/upload/csv",
        files={"file": ("results.csv", csv_bytes, "text/csv")},
    )
    assert resp.status_code == 200

    resp = client.post("/api/configure", json={
        "shapefile_pct_col": "PCT",
        "shapefile_county_col": "COUNTY",
        "csv_precinct_col": "precinct",
        "csv_county_col": "county",
        "results_cols": ["votes_dem"],
    })
    assert resp.status_code == 200

    resp = client.post("/api/crosswalk/run")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_counties"] == 2
    assert data["total_precincts"] == 4

    resp = client.get("/api/counties")
    assert resp.status_code == 200
    counties = resp.json()["counties"]
    assert len(counties) == 2
    county_names = {c["county"] for c in counties}
    assert "ADAMS" in county_names
    assert "BAKER" in county_names

    # Each county should have 2 precincts
    for c in counties:
        assert c["precincts"] == 2


def test_csv_leading_zeros_preserved(client):
    """CSV columns with leading-zero values (e.g. county FIPS '007')
    must be kept as strings, not coerced to integers."""
    csv_bytes = _make_csv_bytes([
        {"precinct": "001", "county": "007", "votes": 100},
        {"precinct": "002", "county": "007", "votes": 200},
        {"precinct": "010", "county": "013", "votes": 50},
    ])
    resp = client.post(
        "/api/upload/csv",
        files={"file": ("test.csv", csv_bytes, "text/csv")},
    )
    assert resp.status_code == 200

    # Verify session state via the crosswalk route — need a shapefile first
    gdf = gpd.GeoDataFrame(
        {"PCT": ["001", "002", "010"], "CTY": ["007", "007", "013"]},
        geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1), box(2, 0, 3, 1)],
        crs="EPSG:4326",
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        shp_path = Path(tmpdir) / "test.shp"
        gdf.to_file(shp_path)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for f in Path(tmpdir).glob("test.*"):
                zf.write(f, f.name)
        shp_zip = buf.getvalue()

    resp = client.post(
        "/api/upload/shapefile",
        files={"file": ("test.zip", shp_zip, "application/zip")},
    )
    assert resp.status_code == 200

    resp = client.post("/api/configure", json={
        "shapefile_pct_col": "PCT",
        "shapefile_county_col": "CTY",
        "csv_precinct_col": "precinct",
        "csv_county_col": "county",
        "results_cols": ["votes"],
    })
    assert resp.status_code == 200

    resp = client.post("/api/crosswalk/run")
    assert resp.status_code == 200
    data = resp.json()
    # Two counties: "007" and "013"
    assert data["total_counties"] == 2
    assert data["total_precincts"] == 3

    resp = client.get("/api/counties")
    counties = {c["county"]: c for c in resp.json()["counties"]}
    # County keys must be "007" and "013", not "7" and "13"
    assert "007" in counties, f"Expected '007', got {list(counties.keys())}"
    assert "013" in counties, f"Expected '013', got {list(counties.keys())}"

    # Verify matching works — precincts should match exactly
    for c in counties.values():
        assert c["unmatched"] == 0, f"County {c['county']} has unmatched precincts"
