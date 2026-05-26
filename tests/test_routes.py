"""Integration tests for API routes using TestClient."""

import io
import zipfile

import pytest
from fastapi.testclient import TestClient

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
