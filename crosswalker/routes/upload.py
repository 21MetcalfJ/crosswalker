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

# Extensions GeoPandas can read directly (no unzipping needed).
_DIRECT_GEO_EXTS = {".geojson", ".json", ".gpkg", ".shp"}


@router.post("/upload/shapefile")
async def upload_shapefile(request: Request, file: UploadFile):
    """Accept a geodata upload and store in session.

    Supported formats:
    - Shapefile (.shp) — standalone or zipped
    - Zipped shapefile (.zip containing .shp + sidecars)
    - GeoJSON (.geojson or .json) — standalone or zipped
    - GeoPackage (.gpkg) — standalone or zipped
    """
    session = request.state.session

    content = await file.read()
    filename = file.filename or ""
    ext = Path(filename).suffix.lower()

    try:
        if ext == ".zip" or zipfile.is_zipfile(io.BytesIO(content)):
            gdf = _read_from_zip(content)
        elif ext in _DIRECT_GEO_EXTS:
            gdf = _read_geo_bytes(content, filename)
        else:
            raise HTTPException(
                400,
                "Unsupported format. Upload a shapefile (.shp/.zip), "
                "GeoJSON (.geojson/.json), or GeoPackage (.gpkg).",
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, f"Failed to read geodata: {exc}")

    # Coerce all non-geometry attribute columns to string so that
    # identifier columns (county FIPS, precinct codes) with leading
    # zeros are not silently truncated by integer inference.
    for col in gdf.columns:
        if col != "geometry":
            gdf[col] = gdf[col].astype(str)

    session["shapefile_gdf"] = gdf
    session["shapefile_columns"] = list(gdf.columns)

    return {
        "filename": filename,
        "rows": len(gdf),
        "columns": [c for c in gdf.columns if c != "geometry"],
        "crs": str(gdf.crs) if gdf.crs else None,
    }


def _read_from_zip(content: bytes) -> gpd.GeoDataFrame:
    """Read geodata from a zip archive.

    Searches for shapefiles first, then GeoJSON, then GeoPackage.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        zf = zipfile.ZipFile(io.BytesIO(content))
        zf.extractall(tmp)

        # Priority order: .shp → .geojson/.json → .gpkg
        for pattern in ("*.shp", "*.geojson", "*.json", "*.gpkg"):
            hits = list(tmp.rglob(pattern))
            if hits:
                return gpd.read_file(hits[0])

        raise HTTPException(
            422,
            "No supported geodata file found in zip archive "
            "(looked for .shp, .geojson, .json, .gpkg)",
        )


def _read_geo_bytes(content: bytes, filename: str) -> gpd.GeoDataFrame:
    """Read a standalone geodata file from raw bytes."""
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
        df = pd.read_csv(io.StringIO(text), dtype=str)
    except Exception as exc:
        raise HTTPException(422, f"Failed to parse CSV: {exc}")

    session["csv_df"] = df
    session["csv_columns"] = list(df.columns)

    return {
        "filename": filename,
        "rows": len(df),
        "columns": list(df.columns),
    }
