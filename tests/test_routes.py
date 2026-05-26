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
    """Upload → configure → crosswalk → results → export."""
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

    # 4. Run crosswalk
    resp = client.post("/api/crosswalk/run")
    assert resp.status_code == 200
    data = resp.json()
    assert data["matched"] >= 2  # Alpha and Beta should match

    # 5. Get results
    resp = client.get("/api/crosswalk/results")
    assert resp.status_code == 200
    rows = resp.json()["rows"]
    assert len(rows) == 3

    # 6. Export
    resp = client.post("/api/export")
    assert resp.status_code == 200
    assert len(resp.content) > 0  # Should get a binary GPKG file
