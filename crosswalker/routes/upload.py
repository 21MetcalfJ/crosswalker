"""Upload routes — POST /api/upload/shapefile, POST /api/upload/csv."""

from __future__ import annotations

import io
import tempfile
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
from fastapi import APIRouter, HTTPException, Request, UploadFile

router = APIRouter()


@router.post("/upload/shapefile")
async def upload_shapefile(request: Request, file: UploadFile):
    """Accept a .zip or .shp upload, read with GeoPandas, store in session."""
    session = request.state.session

    content = await file.read()
    filename = file.filename or ""

    try:
        if filename.lower().endswith(".zip") or zipfile.is_zipfile(io.BytesIO(content)):
            gdf = _read_shapefile_zip(content)
        elif filename.lower().endswith(".shp"):
            gdf = _read_shapefile_bytes(content, filename)
        else:
            raise HTTPException(400, "Upload a .zip or .shp file")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, f"Failed to read shapefile: {exc}")

    session["shapefile_gdf"] = gdf
    session["shapefile_columns"] = list(gdf.columns)

    return {
        "filename": filename,
        "rows": len(gdf),
        "columns": [c for c in gdf.columns if c != "geometry"],
        "crs": str(gdf.crs) if gdf.crs else None,
    }


def _read_shapefile_zip(content: bytes) -> gpd.GeoDataFrame:
    """Read shapefile from a zip archive in memory."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        zf = zipfile.ZipFile(io.BytesIO(content))
        zf.extractall(tmp)

        # Find .shp file (may be nested in a subdirectory)
        shp_files = list(tmp.rglob("*.shp"))
        if not shp_files:
            raise HTTPException(422, "No .shp file found in zip archive")

        return gpd.read_file(shp_files[0])


def _read_shapefile_bytes(content: bytes, filename: str) -> gpd.GeoDataFrame:
    """Read a standalone .shp from raw bytes."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        (tmp / filename).write_bytes(content)
        return gpd.read_file(tmp / filename)


@router.post("/upload/csv")
async def upload_csv(request: Request, file: UploadFile):
    """Accept a .csv or .txt upload, read with Pandas, store in session."""
    session = request.state.session

    content = await file.read()
    filename = file.filename or ""

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = content.decode("latin-1")
        except Exception:
            raise HTTPException(422, "Could not decode file (tried UTF-8 and Latin-1)")

    try:
        df = pd.read_csv(io.StringIO(text))
    except Exception as exc:
        raise HTTPException(422, f"Failed to parse CSV: {exc}")

    session["csv_df"] = df
    session["csv_columns"] = list(df.columns)

    return {
        "filename": filename,
        "rows": len(df),
        "columns": list(df.columns),
    }
