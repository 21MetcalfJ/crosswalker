# Crosswalker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a standalone local web app that crosswalks election results (CSV) to precinct boundaries (shapefile) with interactive review and GPKG export.

**Architecture:** FastAPI backend serving vanilla HTML/JS/CSS as static files. In-memory session state (Python dict keyed by UUID cookie). Matching engine ported from `2026-pipeline/crosswalk/matcher.py` with FIPS/UID coupling made optional. Consolidator unions geometries for multi-PCT matches; exporter joins geometry + results into a GeoPackage.

**Tech Stack:** FastAPI, uvicorn, geopandas, pandas, rapidfuzz, shapely, fiona, python-multipart

---

## File Structure

```
crosswalker/
├── crosswalker/
│   ├── __init__.py              # Package marker, version string
│   ├── __main__.py              # `python -m crosswalker` entry point
│   ├── app.py                   # FastAPI app, static file mount, session middleware
│   ├── session.py               # In-memory session store (dict by UUID)
│   ├── matcher.py               # Precinct name matching engine (ported)
│   ├── consolidator.py          # Geometry union for multi-PCT matches
│   ├── exporter.py              # GPKG writer — joins geometry + results
│   └── routes/
│       ├── __init__.py          # Package marker
│       ├── upload.py            # POST /api/upload/shapefile, /api/upload/csv
│       ├── configure.py         # POST /api/configure
│       ├── crosswalk.py         # POST /api/crosswalk/run, GET /api/crosswalk/results
│       ├── review.py            # POST /api/crosswalk/update
│       └── export.py            # POST /api/export
├── frontend/
│   ├── index.html               # Single-page app shell
│   ├── app.js                   # Step wizard, API calls, review table
│   └── style.css                # All styling
├── tests/
│   ├── __init__.py
│   ├── test_matcher.py          # Unit tests for matching engine
│   ├── test_consolidator.py     # Unit tests for geometry consolidation
│   ├── test_exporter.py         # Unit tests for GPKG export
│   ├── test_session.py          # Unit tests for session store
│   └── test_routes.py           # Integration tests for API routes
├── pyproject.toml               # Package metadata, dependencies, entry point
└── README.md                    # Usage instructions
```

---

### Task 1: Project Scaffolding

**Files:**
- Create: `pyproject.toml`
- Create: `crosswalker/__init__.py`
- Create: `crosswalker/__main__.py`
- Create: `crosswalker/routes/__init__.py`
- Create: `README.md`

- [ ] **Step 1: Create `pyproject.toml`**

```toml
[build-system]
requires = ["setuptools>=68", "wheel"]
build-backend = "setuptools.backends._legacy:_Backend"

[project]
name = "crosswalker"
version = "0.1.0"
description = "Crosswalk election results (CSV) to precinct boundaries (shapefile)"
requires-python = ">=3.10"
dependencies = [
    "fastapi>=0.100",
    "uvicorn[standard]>=0.20",
    "geopandas>=0.14",
    "pandas>=2.0",
    "rapidfuzz>=3.0",
    "shapely>=2.0",
    "fiona>=1.9",
    "python-multipart>=0.0.6",
]

[project.optional-dependencies]
dev = ["pytest>=7.0", "httpx>=0.24"]

[tool.setuptools.packages.find]
include = ["crosswalker*"]
```

- [ ] **Step 2: Create `crosswalker/__init__.py`**

```python
"""Crosswalker — standalone precinct crosswalk tool."""

__version__ = "0.1.0"
```

- [ ] **Step 3: Create `crosswalker/routes/__init__.py`**

```python
"""Route sub-package."""
```

- [ ] **Step 4: Create `crosswalker/__main__.py`**

```python
"""Entry point: ``python -m crosswalker``."""

import argparse
import threading
import webbrowser

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Crosswalker")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(f"http://localhost:{args.port}",)).start()

    uvicorn.run("crosswalker.app:app", host="127.0.0.1", port=args.port, reload=False)


if __name__ == "__main__":
    main()
```

- [ ] **Step 5: Create `README.md`**

```markdown
# Crosswalker

Standalone local web app for crosswalking election results (CSV) to precinct
boundaries (shapefile).

## Install

```bash
pip install -e .
```

## Run

```bash
python -m crosswalker              # starts on localhost:8765
python -m crosswalker --port 9000  # custom port
```
```

- [ ] **Step 6: Create `tests/__init__.py`**

```python
"""Test suite for crosswalker."""
```

- [ ] **Step 7: Install in editable mode and verify entry point**

```bash
cd C:\Users\joshu\Desktop\Git Projects\crosswalker
pip install -e ".[dev]"
python -c "import crosswalker; print(crosswalker.__version__)"
```

Expected: `0.1.0`

- [ ] **Step 8: Initialize git repo and commit**

```bash
cd C:\Users\joshu\Desktop\Git Projects\crosswalker
git init
git add pyproject.toml crosswalker/__init__.py crosswalker/__main__.py crosswalker/routes/__init__.py tests/__init__.py README.md docs/
git commit -m "scaffold: project skeleton with pyproject.toml and entry point"
```

---

### Task 2: Session Store

**Files:**
- Create: `crosswalker/session.py`
- Create: `tests/test_session.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_session.py
"""Tests for in-memory session store."""

from crosswalker.session import SessionStore


def test_create_and_get():
    store = SessionStore()
    sid = store.create()
    assert isinstance(sid, str) and len(sid) == 36  # UUID format
    data = store.get(sid)
    assert data is not None
    assert data == {}


def test_get_missing_returns_none():
    store = SessionStore()
    assert store.get("nonexistent") is None


def test_set_and_retrieve():
    store = SessionStore()
    sid = store.create()
    store.get(sid)["shapefile_gdf"] = "fake_gdf"
    assert store.get(sid)["shapefile_gdf"] == "fake_gdf"


def test_delete():
    store = SessionStore()
    sid = store.create()
    store.delete(sid)
    assert store.get(sid) is None
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_session.py -v
```

Expected: FAIL with `ModuleNotFoundError` or `ImportError`

- [ ] **Step 3: Write `crosswalker/session.py`**

```python
"""In-memory session store — dict keyed by UUID."""

from __future__ import annotations

import uuid


class SessionStore:
    """Thread-safe-ish in-memory session store.

    Each session is a plain dict. The caller stores whatever it wants
    (GeoDataFrames, DataFrames, config dicts, crosswalk results).
    """

    def __init__(self) -> None:
        self._sessions: dict[str, dict] = {}

    def create(self) -> str:
        sid = str(uuid.uuid4())
        self._sessions[sid] = {}
        return sid

    def get(self, sid: str) -> dict | None:
        return self._sessions.get(sid)

    def delete(self, sid: str) -> None:
        self._sessions.pop(sid, None)
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_session.py -v
```

Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add crosswalker/session.py tests/test_session.py
git commit -m "feat: in-memory session store"
```

---

### Task 3: Matcher Engine (Port)

**Files:**
- Create: `crosswalker/matcher.py`
- Create: `tests/test_matcher.py`

Port from `C:\Users\joshu\Desktop\Git Projects\2026-pipeline\crosswalk\matcher.py`. Key changes:

1. Remove `geopandas` dependency from matcher — the public API takes two string lists, not a GeoDataFrame
2. FIPS/UID coupling is optional (empty string = no FIPS)
3. No imports from `shared.*` or any pipeline module
4. Keep admin-bucket detection
5. Keep the dual-approach (PCT vs UNIQUE_ID name) but make it opt-in via an optional `unique_ids` parameter

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_matcher.py
"""Tests for the precinct name matching engine."""

from crosswalker.matcher import match_precincts, CROSSWALK_COLUMNS


def test_exact_match():
    report = ["Precinct 1", "Precinct 2"]
    shapefile = ["Precinct 1", "Precinct 2", "Precinct 3"]
    df = match_precincts(report, shapefile)
    assert list(df.columns) == CROSSWALK_COLUMNS
    assert len(df) == 2
    row1 = df[df["precinct_report"] == "Precinct 1"].iloc[0]
    assert row1["pct_matched"] == "Precinct 1"
    assert row1["match_method"] == "exact_pct"
    assert row1["confidence"] == 100


def test_case_insensitive_exact():
    df = match_precincts(["precinct 1"], ["Precinct 1"])
    assert df.iloc[0]["pct_matched"] == "Precinct 1"
    assert df.iloc[0]["match_method"] == "exact_pct"


def test_normalized_match():
    df = match_precincts(["PCT 001"], ["Precinct 1"])
    row = df.iloc[0]
    assert row["pct_matched"] == "Precinct 1"
    assert row["match_method"] == "normalized_pct"


def test_numeric_id_match():
    df = match_precincts(["01  Grace Fellowship Church"], ["Precinct 1"])
    row = df.iloc[0]
    assert row["pct_matched"] == "Precinct 1"
    assert row["match_method"] == "numeric_id"


def test_fuzzy_match():
    df = match_precincts(["Springfeld Township"], ["Springfield Township"])
    row = df.iloc[0]
    assert row["pct_matched"] == "Springfield Township"
    assert "fuzzy" in row["match_method"]
    assert row["confidence"] >= 80


def test_no_match():
    df = match_precincts(["ZZZZZ"], ["Alpha", "Beta"])
    row = df.iloc[0]
    assert row["pct_matched"] == ""
    assert row["match_method"] == "none"


def test_admin_bucket_detected():
    df = match_precincts(["Provisional Ballots", "Precinct 1"], ["Precinct 1"])
    admin_row = df[df["precinct_report"] == "Provisional Ballots"].iloc[0]
    assert admin_row["match_method"] == "admin_bucket"


def test_fips_uid_matching():
    report = ["Downtown"]
    shapefile = ["Downtown", "Uptown"]
    df = match_precincts(report, shapefile, fips="12345")
    row = df.iloc[0]
    assert row["pct_matched"] == "Downtown"
    assert row["unique_id_matched"] == "12345-:-Downtown"


def test_empty_shapefile_returns_all_unmatched():
    df = match_precincts(["A", "B"], [])
    assert len(df) == 2
    assert all(df["match_method"] == "none")


def test_compass_expansion():
    df = match_precincts(["1NE"], ["1 Northeast"])
    row = df.iloc[0]
    assert row["pct_matched"] == "1 Northeast"


def test_sequence_prefix_strip():
    """Nebraska-style: '11 1-A' should match '1A'."""
    df = match_precincts(["11 1-A"], ["1A"])
    row = df.iloc[0]
    assert row["pct_matched"] == "1A"
    assert row["match_method"] in ("normalized_pct", "exact_pct")
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_matcher.py -v
```

Expected: FAIL — module doesn't exist yet

- [ ] **Step 3: Write `crosswalker/matcher.py`**

Port the full matcher from `2026-pipeline/crosswalk/matcher.py`. The file is 449 lines. Copy and adapt as follows:

- Replace `match_precincts(report_precincts, shapefile_gdf, fips)` signature with `match_precincts(report_names: list[str], shapefile_names: list[str], fips: str = "", unique_ids: list[str] | None = None) -> pd.DataFrame`
- Remove the `import geopandas` line
- Instead of extracting `pct_values` from a GeoDataFrame, accept `shapefile_names` directly
- Instead of checking for `UNIQUE_ID` column in GDF, accept optional `unique_ids` parameter
- Keep every internal function: `_normalize_name`, `_normalize_uid`, `_extract_numeric_id`, `_expand_compass`, `_is_admin_bucket`, `_fuzzy_match`, `_match_against_candidates`, `_score_run`, `_fill`, `_empty_row`, `_to_df`, `_add_fuzzy_candidates`
- Keep all regex constants: `_ADMIN_BUCKET_RE`, `_STRIP_WORDS_RE`, `_LEADING_ZEROS_RE`, `_SEQ_PREFIX_RE`, `_COMPASS_ABBR_RE`, `_COMPASS_MAP`
- Keep `CROSSWALK_COLUMNS` and `FUZZY_THRESHOLD = 80`
- The only structural change is the public API function — everything else stays identical

The new `match_precincts` function:

```python
def match_precincts(
    report_names: list[str],
    shapefile_names: list[str],
    fips: str = "",
    unique_ids: list[str] | None = None,
) -> pd.DataFrame:
    """Match report precinct names to shapefile precinct names.

    Tries matching against shapefile_names directly. If unique_ids is
    provided and its name portions differ from shapefile_names, also
    tries matching against those — whichever run produces more (and
    higher-confidence) matches wins.
    """
    if not shapefile_names:
        rows = [
            _empty_row(p, fips, notes="shapefile returned 0 precincts")
            for p in report_names
        ]
        return _to_df(rows)

    # Run 1: match against shapefile PCT names
    rows_pct = _match_against_candidates(report_names, shapefile_names, fips)

    # Run 2: match against UNIQUE_ID name portions (if provided and different)
    rows_uid_name: list[dict] | None = None
    if unique_ids is not None:
        uid_names: list[str] = []
        for uid in unique_ids:
            name = uid.split("-:-", 1)[1] if "-:-" in uid else uid
            name = name.strip()
            if name:
                uid_names.append(name)
        uid_names = list(dict.fromkeys(uid_names))  # dedupe, preserve order

        if set(uid_names) != set(shapefile_names) and uid_names:
            rows_uid_name = _match_against_candidates(report_names, uid_names, fips)

    # Pick the better run
    if rows_uid_name is not None:
        score_pct = _score_run(rows_pct)
        score_uid = _score_run(rows_uid_name)
        if score_uid > score_pct:
            return _to_df(rows_uid_name)

    return _to_df(rows_pct)
```

All other functions (`_match_against_candidates`, `_fuzzy_match`, `_normalize_name`, `_extract_numeric_id`, etc.) are copied verbatim from `2026-pipeline/crosswalk/matcher.py` (lines 33-449 of that file).

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_matcher.py -v
```

Expected: all 11 tests pass

- [ ] **Step 5: Commit**

```bash
git add crosswalker/matcher.py tests/test_matcher.py
git commit -m "feat: port precinct matching engine from 2026-pipeline"
```

---

### Task 4: Consolidator Module

**Files:**
- Create: `crosswalker/consolidator.py`
- Create: `tests/test_consolidator.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_consolidator.py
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_consolidator.py -v
```

Expected: FAIL — module doesn't exist

- [ ] **Step 3: Write `crosswalker/consolidator.py`**

```python
"""Geometry consolidation for reviewed crosswalk matches.

Takes a reviewed crosswalk DataFrame and a shapefile GeoDataFrame,
produces a GeoDataFrame keyed by reported precinct with geometry:

- 1:1 match: geometry copied directly
- Many-shapefile-to-one-report (consolidation): unary_union
- One-shapefile-to-many-report (split): same geometry on each row
- Unmatched: None geometry + _unmatched flag
"""

from __future__ import annotations

import geopandas as gpd
import pandas as pd
from shapely.ops import unary_union


def consolidate(
    crosswalk: pd.DataFrame,
    shapefile_gdf: gpd.GeoDataFrame,
    pct_col: str = "PCT",
) -> gpd.GeoDataFrame:
    """Build a GeoDataFrame keyed by reported precinct.

    Parameters
    ----------
    crosswalk : DataFrame
        Must have columns: precinct_report, pct_matched, manual_match.
        ``manual_match`` can contain pipe-separated PCTs for consolidation.
    shapefile_gdf : GeoDataFrame
        Must have ``pct_col`` and ``geometry`` columns.
    pct_col : str
        Column name in shapefile_gdf that holds precinct identifiers.

    Returns
    -------
    GeoDataFrame
        One row per reported precinct, with geometry and an ``_unmatched`` flag.
    """
    # Build a lookup: shapefile PCT name -> geometry
    pct_to_geom: dict[str, object] = {}
    for _, row in shapefile_gdf.iterrows():
        key = str(row[pct_col]).strip()
        pct_to_geom[key] = row.geometry

    out_rows: list[dict] = []

    for _, xrow in crosswalk.iterrows():
        precinct_report = xrow["precinct_report"]
        manual = str(xrow.get("manual_match", "") or "").strip()
        matched = str(xrow.get("pct_matched", "") or "").strip()

        # Effective match: manual_match overrides pct_matched
        effective = manual if manual else matched
        if not effective:
            out_rows.append({
                "precinct_report": precinct_report,
                "geometry": None,
                "_unmatched": True,
            })
            continue

        # Parse pipe-separated PCTs
        pcts = [p.strip() for p in effective.split("|") if p.strip()]

        # Collect geometries
        geoms = [pct_to_geom[p] for p in pcts if p in pct_to_geom]

        if not geoms:
            out_rows.append({
                "precinct_report": precinct_report,
                "geometry": None,
                "_unmatched": True,
            })
            continue

        if len(geoms) == 1:
            geom = geoms[0]
        else:
            geom = unary_union(geoms)

        out_rows.append({
            "precinct_report": precinct_report,
            "geometry": geom,
            "_unmatched": False,
        })

    result = gpd.GeoDataFrame(out_rows, crs=shapefile_gdf.crs)
    return result
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_consolidator.py -v
```

Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add crosswalker/consolidator.py tests/test_consolidator.py
git commit -m "feat: geometry consolidation module"
```

---

### Task 5: Exporter Module

**Files:**
- Create: `crosswalker/exporter.py`
- Create: `tests/test_exporter.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_exporter.py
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_exporter.py -v
```

Expected: FAIL — module doesn't exist

- [ ] **Step 3: Write `crosswalker/exporter.py`**

```python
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
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_exporter.py -v
```

Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add crosswalker/exporter.py tests/test_exporter.py
git commit -m "feat: GPKG exporter with geometry consolidation"
```

---

### Task 6: FastAPI App Shell + Session Middleware

**Files:**
- Create: `crosswalker/app.py`

- [ ] **Step 1: Write `crosswalker/app.py`**

```python
"""FastAPI application — serves API routes and static frontend."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

from crosswalker.session import SessionStore
from crosswalker.routes import upload, configure, crosswalk, review, export

app = FastAPI(title="Crosswalker")

# Global session store — lives for the duration of the process
sessions = SessionStore()

# --- Session cookie middleware ---

_COOKIE_NAME = "crosswalker_session"


@app.middleware("http")
async def session_middleware(request: Request, call_next):
    sid = request.cookies.get(_COOKIE_NAME)
    if not sid or sessions.get(sid) is None:
        sid = sessions.create()
    request.state.session_id = sid
    request.state.session = sessions.get(sid)
    response: Response = await call_next(request)
    response.set_cookie(_COOKIE_NAME, sid, httponly=True, samesite="lax")
    return response


# --- API routes ---

app.include_router(upload.router, prefix="/api")
app.include_router(configure.router, prefix="/api")
app.include_router(crosswalk.router, prefix="/api")
app.include_router(review.router, prefix="/api")
app.include_router(export.router, prefix="/api")

# --- Static files (frontend) ---

_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if _FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")
```

- [ ] **Step 2: Verify the app object can be imported**

```bash
python -c "from crosswalker.app import app; print(app.title)"
```

Expected: `Crosswalker` (will fail until route stubs exist — that's fine, we write them in the next tasks)

- [ ] **Step 3: Commit**

```bash
git add crosswalker/app.py
git commit -m "feat: FastAPI app shell with session middleware"
```

---

### Task 7: Upload Routes

**Files:**
- Create: `crosswalker/routes/upload.py`
- Create: `tests/test_routes.py` (start of integration tests)

- [ ] **Step 1: Write `crosswalker/routes/upload.py`**

```python
"""Upload routes — POST /api/upload/shapefile, POST /api/upload/csv."""

from __future__ import annotations

import io
import tempfile
import zipfile
from pathlib import Path

import fiona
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
```

- [ ] **Step 2: Write initial integration test**

```python
# tests/test_routes.py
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
```

- [ ] **Step 3: Run the test**

```bash
pytest tests/test_routes.py::test_upload_csv -v
```

Expected: PASS

- [ ] **Step 4: Commit**

```bash
git add crosswalker/routes/upload.py tests/test_routes.py
git commit -m "feat: upload routes for shapefile and CSV"
```

---

### Task 8: Configure Route

**Files:**
- Create: `crosswalker/routes/configure.py`

- [ ] **Step 1: Write `crosswalker/routes/configure.py`**

```python
"""Configure route — POST /api/configure."""

from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter()

# Common precinct-ID column name patterns for auto-detection
_PCT_PATTERNS = [
    re.compile(r"^(PCT|PRECINCT|PREC|VTD|NAME20|UNIQUE_ID)$", re.I),
    re.compile(r"(precinct|pct|vtd)", re.I),
]


class ConfigureRequest(BaseModel):
    shapefile_pct_col: str
    shapefile_county_col: str | None = None
    shapefile_fips_col: str | None = None
    csv_precinct_col: str
    csv_county_col: str | None = None
    results_cols: list[str]


@router.post("/configure")
def configure(request: Request, body: ConfigureRequest):
    """Save column mapping configuration to session."""
    session = request.state.session

    if "shapefile_gdf" not in session:
        raise HTTPException(422, "Upload a shapefile first")
    if "csv_df" not in session:
        raise HTTPException(422, "Upload a CSV first")

    config = body.model_dump()
    session["config"] = config

    return {"status": "ok", "config": config}


@router.get("/configure/auto-detect")
def auto_detect(request: Request):
    """Return auto-detected column candidates for both files."""
    session = request.state.session

    shp_cols = session.get("shapefile_columns", [])
    csv_cols = session.get("csv_columns", [])

    return {
        "shapefile_pct_candidates": _detect_pct_cols(shp_cols),
        "csv_precinct_candidates": _detect_pct_cols(csv_cols),
    }


def _detect_pct_cols(columns: list[str]) -> list[str]:
    """Return columns that look like precinct identifiers, best first."""
    matches: list[tuple[int, str]] = []
    for col in columns:
        for priority, pat in enumerate(_PCT_PATTERNS):
            if pat.search(col):
                matches.append((priority, col))
                break
    matches.sort(key=lambda x: x[0])
    return [col for _, col in matches]
```

- [ ] **Step 2: Commit**

```bash
git add crosswalker/routes/configure.py
git commit -m "feat: configure route with column auto-detection"
```

---

### Task 9: Crosswalk Route

**Files:**
- Create: `crosswalker/routes/crosswalk.py`

- [ ] **Step 1: Write `crosswalker/routes/crosswalk.py`**

```python
"""Crosswalk routes — POST /api/crosswalk/run, GET /api/crosswalk/results."""

from __future__ import annotations

import pandas as pd
from fastapi import APIRouter, HTTPException, Request

from crosswalker.matcher import match_precincts

router = APIRouter()


@router.post("/crosswalk/run")
def run_crosswalk(request: Request):
    """Run the matching engine and store results in session."""
    session = request.state.session

    gdf = session.get("shapefile_gdf")
    csv_df = session.get("csv_df")
    config = session.get("config")

    if gdf is None:
        raise HTTPException(422, "No shapefile uploaded")
    if csv_df is None:
        raise HTTPException(422, "No CSV uploaded")
    if config is None:
        raise HTTPException(422, "Column configuration not set")

    pct_col = config["shapefile_pct_col"]
    csv_pct_col = config["csv_precinct_col"]
    county_col_shp = config.get("shapefile_county_col")
    county_col_csv = config.get("csv_county_col")
    fips_col = config.get("shapefile_fips_col")

    # Extract precinct lists
    shapefile_names = gdf[pct_col].dropna().astype(str).str.strip().unique().tolist()
    report_names = csv_df[csv_pct_col].dropna().astype(str).str.strip().unique().tolist()

    # If both have county columns, run per-county for better matching
    if county_col_shp and county_col_csv:
        result_df = _run_per_county(
            gdf, csv_df, pct_col, csv_pct_col,
            county_col_shp, county_col_csv, fips_col,
        )
    else:
        fips = ""
        if fips_col and fips_col in gdf.columns and not gdf[fips_col].dropna().empty:
            fips = str(gdf[fips_col].dropna().iloc[0]).strip()

        result_df = match_precincts(report_names, shapefile_names, fips=fips)

    session["crosswalk_df"] = result_df
    session["shapefile_pcts"] = shapefile_names

    return {
        "total": len(result_df),
        "matched": int((result_df["pct_matched"] != "").sum()),
        "unmatched": int((result_df["pct_matched"] == "").sum()),
        "methods": result_df["match_method"].value_counts().to_dict(),
    }


def _run_per_county(
    gdf, csv_df, pct_col, csv_pct_col,
    county_col_shp, county_col_csv, fips_col,
) -> pd.DataFrame:
    """Run the matcher separately for each county, then concatenate."""
    frames: list[pd.DataFrame] = []

    csv_df["_county_key"] = csv_df[county_col_csv].astype(str).str.upper().str.strip()
    gdf["_county_key"] = gdf[county_col_shp].astype(str).str.upper().str.strip()

    for county_key in csv_df["_county_key"].unique():
        county_csv = csv_df[csv_df["_county_key"] == county_key]
        county_gdf = gdf[gdf["_county_key"] == county_key]

        report_names = county_csv[csv_pct_col].dropna().astype(str).str.strip().unique().tolist()
        shapefile_names = county_gdf[pct_col].dropna().astype(str).str.strip().unique().tolist()

        fips = ""
        if fips_col and fips_col in county_gdf.columns and not county_gdf[fips_col].dropna().empty:
            fips = str(county_gdf[fips_col].dropna().iloc[0]).strip()

        result = match_precincts(report_names, shapefile_names, fips=fips)
        frames.append(result)

    csv_df.drop(columns=["_county_key"], inplace=True)
    gdf.drop(columns=["_county_key"], inplace=True)

    if not frames:
        return pd.DataFrame(columns=["precinct_report"])

    return pd.concat(frames, ignore_index=True)


@router.get("/crosswalk/results")
def get_results(request: Request):
    """Return the crosswalk results as JSON."""
    session = request.state.session
    df = session.get("crosswalk_df")
    if df is None:
        raise HTTPException(422, "No crosswalk results — run the crosswalk first")

    shapefile_pcts = session.get("shapefile_pcts", [])

    records = df.where(df.notna(), "").to_dict(orient="records")
    return {
        "rows": records,
        "shapefile_pcts": shapefile_pcts,
    }
```

- [ ] **Step 2: Commit**

```bash
git add crosswalker/routes/crosswalk.py
git commit -m "feat: crosswalk run/results routes with per-county support"
```

---

### Task 10: Review Route

**Files:**
- Create: `crosswalker/routes/review.py`

- [ ] **Step 1: Write `crosswalker/routes/review.py`**

```python
"""Review route — POST /api/crosswalk/update."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter()


class UpdateRow(BaseModel):
    precinct_report: str
    pct_matched: str | None = None
    manual_match: str | None = None
    verified: str | None = None
    skip: bool = False
    absentee: bool = False
    notes: str | None = None


class UpdateRequest(BaseModel):
    rows: list[UpdateRow]


@router.post("/crosswalk/update")
def update_crosswalk(request: Request, body: UpdateRequest):
    """Apply manual edits from the review table to session crosswalk."""
    session = request.state.session
    df = session.get("crosswalk_df")
    if df is None:
        raise HTTPException(422, "No crosswalk results to update")

    # Index the DataFrame by precinct_report for fast lookup
    df = df.set_index("precinct_report", drop=False)

    for row_update in body.rows:
        pct = row_update.precinct_report
        if pct not in df.index:
            continue
        if row_update.manual_match is not None:
            df.loc[pct, "manual_match"] = row_update.manual_match
        if row_update.verified is not None:
            df.loc[pct, "verified"] = row_update.verified
        if row_update.notes is not None:
            df.loc[pct, "notes"] = row_update.notes
        if row_update.skip:
            df.loc[pct, "notes"] = (df.loc[pct, "notes"] or "") + " [SKIP]"
        if row_update.absentee:
            df.loc[pct, "notes"] = (df.loc[pct, "notes"] or "") + " [ABSENTEE]"

    df = df.reset_index(drop=True)
    session["crosswalk_df"] = df

    return {"status": "ok", "updated": len(body.rows)}
```

- [ ] **Step 2: Commit**

```bash
git add crosswalker/routes/review.py
git commit -m "feat: review route for manual match edits"
```

---

### Task 11: Export Route

**Files:**
- Create: `crosswalker/routes/export.py`

- [ ] **Step 1: Write `crosswalker/routes/export.py`**

```python
"""Export route — POST /api/export."""

from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from crosswalker.exporter import export_gpkg

router = APIRouter()


@router.post("/export")
def export_geopackage(request: Request):
    """Build and return a GPKG file for download."""
    session = request.state.session

    gdf = session.get("shapefile_gdf")
    csv_df = session.get("csv_df")
    config = session.get("config")
    crosswalk_df = session.get("crosswalk_df")

    if gdf is None:
        raise HTTPException(422, "No shapefile uploaded")
    if csv_df is None:
        raise HTTPException(422, "No CSV uploaded")
    if config is None:
        raise HTTPException(422, "Column configuration not set")
    if crosswalk_df is None:
        raise HTTPException(422, "No crosswalk results — run the crosswalk first")

    # Build the export
    tmp_dir = tempfile.mkdtemp()
    output_path = Path(tmp_dir) / "crosswalked.gpkg"

    try:
        export_gpkg(
            crosswalk=crosswalk_df,
            shapefile_gdf=gdf,
            csv_df=csv_df,
            csv_precinct_col=config["csv_precinct_col"],
            results_cols=config["results_cols"],
            shapefile_pct_col=config["shapefile_pct_col"],
            output_path=output_path,
        )
    except Exception as exc:
        raise HTTPException(500, f"Export failed: {exc}")

    return FileResponse(
        output_path,
        media_type="application/geopackage+sqlite3",
        filename="crosswalked.gpkg",
    )
```

- [ ] **Step 2: Verify the app can now start (all routes importable)**

```bash
python -c "from crosswalker.app import app; print('Routes:', [r.path for r in app.routes])"
```

Expected: prints a list of route paths including `/api/upload/shapefile`, `/api/upload/csv`, etc.

- [ ] **Step 3: Commit**

```bash
git add crosswalker/routes/export.py
git commit -m "feat: export route — GPKG file download"
```

---

### Task 12: Frontend — HTML Shell and CSS

**Files:**
- Create: `frontend/index.html`
- Create: `frontend/style.css`

- [ ] **Step 1: Create `frontend/index.html`**

```html
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Crosswalker</title>
    <link rel="stylesheet" href="/style.css">
</head>
<body>
    <div id="app">
        <header>
            <h1>Crosswalker</h1>
            <p class="subtitle">Crosswalk election results to precinct boundaries</p>
        </header>

        <!-- Step indicators -->
        <nav id="steps">
            <span class="step active" data-step="1">1. Upload</span>
            <span class="step" data-step="2">2. Configure</span>
            <span class="step" data-step="3">3. Crosswalk</span>
            <span class="step" data-step="4">4. Review</span>
            <span class="step" data-step="5">5. Export</span>
        </nav>

        <!-- Step 1: Upload -->
        <section id="step-upload" class="panel active">
            <h2>Upload Files</h2>
            <div class="upload-row">
                <div class="upload-box" id="drop-shapefile">
                    <p class="upload-label">Shapefile (.zip or .shp)</p>
                    <input type="file" id="input-shapefile" accept=".zip,.shp">
                    <p class="upload-status" id="status-shapefile"></p>
                </div>
                <div class="upload-box" id="drop-csv">
                    <p class="upload-label">CSV Results (.csv or .txt)</p>
                    <input type="file" id="input-csv" accept=".csv,.txt">
                    <p class="upload-status" id="status-csv"></p>
                </div>
            </div>
            <button id="btn-to-configure" class="btn primary" disabled>
                Continue to Configure &rarr;
            </button>
        </section>

        <!-- Step 2: Configure -->
        <section id="step-configure" class="panel">
            <h2>Configure Columns</h2>
            <div class="config-grid">
                <div class="config-section">
                    <h3>Shapefile</h3>
                    <label>Precinct column <select id="sel-shp-pct"></select></label>
                    <label>County column (optional) <select id="sel-shp-county"><option value="">— none —</option></select></label>
                    <label>FIPS column (optional) <select id="sel-shp-fips"><option value="">— none —</option></select></label>
                </div>
                <div class="config-section">
                    <h3>CSV</h3>
                    <label>Precinct column <select id="sel-csv-pct"></select></label>
                    <label>County column (optional) <select id="sel-csv-county"><option value="">— none —</option></select></label>
                    <h4>Results columns</h4>
                    <div id="results-checkboxes" class="checkbox-grid"></div>
                </div>
            </div>
            <div class="btn-row">
                <button id="btn-back-upload" class="btn">Back</button>
                <button id="btn-run-crosswalk" class="btn primary">Run Crosswalk &rarr;</button>
            </div>
        </section>

        <!-- Step 3: Running -->
        <section id="step-running" class="panel">
            <h2>Running Crosswalk...</h2>
            <p class="running-msg">Matching precincts. This may take a moment.</p>
            <div class="spinner"></div>
        </section>

        <!-- Step 4: Review -->
        <section id="step-review" class="panel">
            <h2>Review Matches</h2>
            <div id="review-summary" class="summary-bar"></div>
            <div id="review-controls">
                <input type="text" id="filter-input" placeholder="Filter precincts..." class="filter-input">
                <select id="filter-method">
                    <option value="">All methods</option>
                    <option value="exact_pct">Exact</option>
                    <option value="normalized_pct">Normalized</option>
                    <option value="numeric_id">Numeric ID</option>
                    <option value="fuzzy_pct">Fuzzy</option>
                    <option value="none">Unmatched</option>
                    <option value="admin_bucket">Admin bucket</option>
                </select>
            </div>
            <div class="table-wrapper">
                <table id="review-table">
                    <thead>
                        <tr>
                            <th>Reported Precinct</th>
                            <th>Matched PCT</th>
                            <th>Method</th>
                            <th>Conf.</th>
                            <th>Alt 1</th>
                            <th>Alt 2</th>
                            <th>Manual Match</th>
                            <th>Notes</th>
                        </tr>
                    </thead>
                    <tbody id="review-body"></tbody>
                </table>
            </div>
            <div id="orphan-panel" class="orphan-panel" style="display:none">
                <button id="orphan-toggle" class="orphan-toggle"></button>
                <div id="orphan-list" class="orphan-list" style="display:none"></div>
            </div>
            <div class="btn-row">
                <button id="btn-back-configure" class="btn">Back</button>
                <button id="btn-save-review" class="btn">Save Changes</button>
                <button id="btn-export" class="btn primary">Export GPKG &rarr;</button>
            </div>
        </section>

        <!-- Step 5: Export -->
        <section id="step-export" class="panel">
            <h2>Export Complete</h2>
            <p id="export-status"></p>
            <button id="btn-start-over" class="btn">Start Over</button>
        </section>
    </div>

    <script src="/app.js"></script>
</body>
</html>
```

- [ ] **Step 2: Create `frontend/style.css`**

```css
/* -- Reset & base --------------------------------------------------------- */
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: #f5f5f5; color: #222; line-height: 1.5;
}

#app { max-width: 1100px; margin: 0 auto; padding: 32px 24px; }

header { text-align: center; margin-bottom: 28px; }
header h1 { font-size: 28px; font-weight: 700; }
.subtitle { color: #666; font-size: 14px; margin-top: 4px; }

/* -- Step indicators ------------------------------------------------------ */
#steps {
    display: flex; justify-content: center; gap: 8px;
    margin-bottom: 32px; flex-wrap: wrap;
}
.step {
    padding: 6px 16px; border-radius: 20px; font-size: 13px;
    background: #e0e0e0; color: #888; font-weight: 600;
    transition: all 0.2s;
}
.step.active { background: #1a1a1a; color: #fff; }
.step.done { background: #c8e6c9; color: #2e7d32; }

/* -- Panels --------------------------------------------------------------- */
.panel { display: none; background: #fff; border-radius: 8px; padding: 28px; box-shadow: 0 1px 3px rgba(0,0,0,0.08); }
.panel.active { display: block; }

/* -- Upload --------------------------------------------------------------- */
.upload-row { display: flex; gap: 20px; margin-bottom: 24px; flex-wrap: wrap; }
.upload-box {
    flex: 1; min-width: 260px; border: 2px dashed #ccc; border-radius: 8px;
    padding: 32px 20px; text-align: center; cursor: pointer;
    transition: border-color 0.2s, background 0.2s;
}
.upload-box:hover, .upload-box.dragover { border-color: #666; background: #fafafa; }
.upload-box.uploaded { border-color: #4caf50; background: #f1f8e9; }
.upload-label { font-weight: 600; margin-bottom: 12px; }
.upload-status { font-size: 13px; color: #555; margin-top: 10px; }

/* -- Configure ------------------------------------------------------------ */
.config-grid { display: flex; gap: 32px; margin-bottom: 24px; flex-wrap: wrap; }
.config-section { flex: 1; min-width: 280px; }
.config-section h3 { margin-bottom: 12px; font-size: 16px; }
.config-section label { display: block; margin-bottom: 10px; font-size: 13px; color: #555; }
.config-section select { display: block; width: 100%; padding: 6px 10px; border: 1px solid #ccc; border-radius: 4px; font-size: 14px; margin-top: 4px; }
.checkbox-grid { display: flex; flex-wrap: wrap; gap: 6px 16px; max-height: 200px; overflow-y: auto; }
.checkbox-grid label { font-size: 13px; cursor: pointer; }

/* -- Review table --------------------------------------------------------- */
.summary-bar { display: flex; gap: 16px; margin-bottom: 16px; font-size: 13px; color: #555; flex-wrap: wrap; }
.summary-bar span { padding: 4px 10px; border-radius: 4px; background: #f5f5f5; }

#review-controls { display: flex; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
.filter-input { padding: 6px 12px; border: 1px solid #ccc; border-radius: 4px; font-size: 13px; flex: 1; min-width: 180px; }
#filter-method { padding: 6px 10px; border: 1px solid #ccc; border-radius: 4px; font-size: 13px; }

.table-wrapper { overflow-x: auto; margin-bottom: 16px; }

#review-table { width: 100%; border-collapse: collapse; font-size: 13px; }
#review-table th {
    text-align: left; padding: 8px 10px; border-bottom: 2px solid #ccc;
    font-size: 12px; font-weight: 600; color: #555; position: sticky; top: 0; background: #fff;
}
#review-table td { padding: 6px 10px; border-bottom: 1px solid #eee; }
#review-table tr.exact   { background: #e8f5e9; }
#review-table tr.normalized { background: #e8f5e9; }
#review-table tr.numeric_id { background: #e8f5e9; }
#review-table tr.fuzzy   { background: #fff8e1; }
#review-table tr.none    { background: #ffebee; }
#review-table tr.admin   { background: #e3f2fd; }

#review-table td input,
#review-table td select {
    width: 100%; padding: 3px 6px; border: 1px solid #ddd; border-radius: 3px;
    font-size: 12px; background: #fff;
}

/* Orphan panel */
.orphan-panel { border: 1px solid #ffe0b2; border-radius: 4px; margin-bottom: 16px; }
.orphan-toggle { width: 100%; padding: 10px 14px; text-align: left; background: #fff8f0; border: none; cursor: pointer; font-size: 13px; font-weight: 600; color: #e65100; }
.orphan-list { padding: 10px 14px; font-family: monospace; font-size: 12px; color: #555; line-height: 1.8; }

/* -- Buttons -------------------------------------------------------------- */
.btn { padding: 10px 22px; font-size: 14px; border-radius: 4px; border: 1px solid #aaa; cursor: pointer; background: #fff; transition: all 0.15s; }
.btn:hover { background: #f5f5f5; }
.btn:disabled { opacity: 0.5; cursor: not-allowed; }
.btn.primary { background: #1a1a1a; color: #fff; border-color: #1a1a1a; }
.btn.primary:hover { background: #333; }
.btn-row { display: flex; gap: 10px; margin-top: 20px; }

/* -- Spinner -------------------------------------------------------------- */
.spinner {
    width: 40px; height: 40px; border: 4px solid #eee; border-top: 4px solid #1a1a1a;
    border-radius: 50%; animation: spin 0.8s linear infinite; margin: 24px auto;
}
@keyframes spin { to { transform: rotate(360deg); } }

/* -- Running -------------------------------------------------------------- */
.running-msg { text-align: center; color: #666; margin-bottom: 8px; }
```

- [ ] **Step 3: Commit**

```bash
git add frontend/index.html frontend/style.css
git commit -m "feat: frontend HTML shell and CSS"
```

---

### Task 13: Frontend — JavaScript (app.js)

**Files:**
- Create: `frontend/app.js`

This is the largest single file. It handles: step navigation, file uploads with drag-drop, column configuration UI, crosswalk execution, the interactive review table with editing, orphan panel, and GPKG export download.

- [ ] **Step 1: Create `frontend/app.js`**

```javascript
/* Crosswalker — frontend app.js */
/* global fetch */

// ── State ─────────────────────────────────────────────────────────────────
const state = {
    shapefileUploaded: false,
    csvUploaded: false,
    shapefileColumns: [],
    csvColumns: [],
    crosswalkRows: [],
    shapefilePcts: [],
}

// ── Step Navigation ───────────────────────────────────────────────────────
const panels = {
    upload: document.getElementById('step-upload'),
    configure: document.getElementById('step-configure'),
    running: document.getElementById('step-running'),
    review: document.getElementById('step-review'),
    export: document.getElementById('step-export'),
}
const stepIndicators = document.querySelectorAll('#steps .step')

function showStep(name) {
    Object.values(panels).forEach(p => p.classList.remove('active'))
    panels[name].classList.add('active')

    const stepMap = { upload: 1, configure: 2, running: 3, review: 4, export: 5 }
    const current = stepMap[name] || 1
    stepIndicators.forEach(el => {
        const n = parseInt(el.dataset.step)
        el.classList.toggle('active', n === current)
        el.classList.toggle('done', n < current)
    })
}

// ── API helpers ───────────────────────────────────────────────────────────
async function api(method, path, body, isFile = false) {
    const opts = { method, credentials: 'same-origin' }
    if (isFile) {
        opts.body = body  // FormData
    } else if (body) {
        opts.headers = { 'Content-Type': 'application/json' }
        opts.body = JSON.stringify(body)
    }
    const resp = await fetch('/api' + path, opts)
    if (!resp.ok) {
        const err = await resp.json().catch(() => ({ detail: resp.statusText }))
        throw new Error(err.detail || resp.statusText)
    }
    return resp
}

async function apiJson(method, path, body) {
    const resp = await api(method, path, body)
    return resp.json()
}

// ── Upload ────────────────────────────────────────────────────────────────
function setupUpload(inputId, dropId, statusId, endpoint, onSuccess) {
    const input = document.getElementById(inputId)
    const dropZone = document.getElementById(dropId)
    const statusEl = document.getElementById(statusId)

    async function handleFile(file) {
        statusEl.textContent = `Uploading ${file.name}...`
        const fd = new FormData()
        fd.append('file', file)
        try {
            const resp = await api('POST', endpoint, fd, true)
            const data = await resp.json()
            statusEl.textContent = `${data.filename} — ${data.rows} rows, ${data.columns.length} columns`
            dropZone.classList.add('uploaded')
            onSuccess(data)
        } catch (err) {
            statusEl.textContent = `Error: ${err.message}`
        }
    }

    input.addEventListener('change', () => { if (input.files[0]) handleFile(input.files[0]) })
    dropZone.addEventListener('click', (e) => { if (e.target !== input) input.click() })
    dropZone.addEventListener('dragover', (e) => { e.preventDefault(); dropZone.classList.add('dragover') })
    dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'))
    dropZone.addEventListener('drop', (e) => {
        e.preventDefault()
        dropZone.classList.remove('dragover')
        if (e.dataTransfer.files[0]) handleFile(e.dataTransfer.files[0])
    })
}

function checkUploadReady() {
    document.getElementById('btn-to-configure').disabled =
        !(state.shapefileUploaded && state.csvUploaded)
}

setupUpload('input-shapefile', 'drop-shapefile', 'status-shapefile', '/upload/shapefile', (data) => {
    state.shapefileUploaded = true
    state.shapefileColumns = data.columns
    checkUploadReady()
})
setupUpload('input-csv', 'drop-csv', 'status-csv', '/upload/csv', (data) => {
    state.csvUploaded = true
    state.csvColumns = data.columns
    checkUploadReady()
})

document.getElementById('btn-to-configure').addEventListener('click', () => {
    populateConfigSelects()
    showStep('configure')
})

// ── Configure ─────────────────────────────────────────────────────────────
function populateConfigSelects() {
    const shpCols = state.shapefileColumns
    const csvCols = state.csvColumns

    fillSelect('sel-shp-pct', shpCols)
    fillSelect('sel-shp-county', shpCols, true)
    fillSelect('sel-shp-fips', shpCols, true)
    fillSelect('sel-csv-pct', csvCols)
    fillSelect('sel-csv-county', csvCols, true)

    // Auto-detect precinct columns
    apiJson('GET', '/configure/auto-detect').then(data => {
        autoSelect('sel-shp-pct', data.shapefile_pct_candidates)
        autoSelect('sel-csv-pct', data.csv_precinct_candidates)
    }).catch(() => {})

    // Results checkboxes
    const container = document.getElementById('results-checkboxes')
    container.innerHTML = ''
    csvCols.forEach(col => {
        const label = document.createElement('label')
        const cb = document.createElement('input')
        cb.type = 'checkbox'
        cb.value = col
        cb.name = 'results_col'
        label.appendChild(cb)
        label.appendChild(document.createTextNode(' ' + col))
        container.appendChild(label)
    })
}

function fillSelect(id, cols, optional = false) {
    const sel = document.getElementById(id)
    const current = sel.value
    sel.innerHTML = ''
    if (optional) {
        const opt = document.createElement('option')
        opt.value = ''
        opt.textContent = '— none —'
        sel.appendChild(opt)
    }
    cols.forEach(c => {
        const opt = document.createElement('option')
        opt.value = c
        opt.textContent = c
        sel.appendChild(opt)
    })
    if (current && cols.includes(current)) sel.value = current
}

function autoSelect(id, candidates) {
    if (candidates.length > 0) {
        document.getElementById(id).value = candidates[0]
    }
}

document.getElementById('btn-back-upload').addEventListener('click', () => showStep('upload'))

document.getElementById('btn-run-crosswalk').addEventListener('click', async () => {
    const resultsCols = Array.from(
        document.querySelectorAll('input[name="results_col"]:checked')
    ).map(cb => cb.value)

    const config = {
        shapefile_pct_col: document.getElementById('sel-shp-pct').value,
        shapefile_county_col: document.getElementById('sel-shp-county').value || null,
        shapefile_fips_col: document.getElementById('sel-shp-fips').value || null,
        csv_precinct_col: document.getElementById('sel-csv-pct').value,
        csv_county_col: document.getElementById('sel-csv-county').value || null,
        results_cols: resultsCols,
    }

    showStep('running')

    try {
        await apiJson('POST', '/configure', config)
        const summary = await apiJson('POST', '/crosswalk/run')
        const results = await apiJson('GET', '/crosswalk/results')
        state.crosswalkRows = results.rows
        state.shapefilePcts = results.shapefile_pcts
        renderReviewTable()
        showStep('review')
    } catch (err) {
        alert('Crosswalk failed: ' + err.message)
        showStep('configure')
    }
})

// ── Review Table ──────────────────────────────────────────────────────────
function renderReviewTable() {
    const tbody = document.getElementById('review-body')
    tbody.innerHTML = ''

    const rows = state.crosswalkRows
    const matched = rows.filter(r => r.pct_matched).length
    const unmatched = rows.filter(r => !r.pct_matched && r.match_method !== 'admin_bucket').length
    const admin = rows.filter(r => r.match_method === 'admin_bucket').length

    document.getElementById('review-summary').innerHTML =
        `<span><strong>${rows.length}</strong> precincts</span>` +
        `<span style="background:#e8f5e9"><strong>${matched}</strong> matched</span>` +
        `<span style="background:#ffebee"><strong>${unmatched}</strong> unmatched</span>` +
        (admin ? `<span style="background:#e3f2fd"><strong>${admin}</strong> admin</span>` : '')

    rows.forEach((row, idx) => {
        const tr = document.createElement('tr')
        tr.className = getRowClass(row)
        tr.dataset.idx = idx

        tr.innerHTML = `
            <td>${esc(row.precinct_report)}</td>
            <td>${esc(row.pct_matched)}</td>
            <td>${esc(row.match_method)}</td>
            <td>${row.confidence ?? ''}</td>
            <td class="alt-cell" title="${esc(row.fuzzy_candidate_2)}">${esc(row.fuzzy_candidate_2)}</td>
            <td class="alt-cell" title="${esc(row.fuzzy_candidate_3)}">${esc(row.fuzzy_candidate_3)}</td>
            <td><input type="text" value="${esc(row.manual_match || '')}" data-field="manual_match" data-idx="${idx}" list="pct-datalist"></td>
            <td><input type="text" value="${esc(row.notes || '')}" data-field="notes" data-idx="${idx}" style="width:120px"></td>
        `
        tbody.appendChild(tr)
    })

    // Build datalist for PCT autocomplete
    let datalist = document.getElementById('pct-datalist')
    if (!datalist) {
        datalist = document.createElement('datalist')
        datalist.id = 'pct-datalist'
        document.body.appendChild(datalist)
    }
    datalist.innerHTML = state.shapefilePcts.map(p => `<option value="${esc(p)}">`).join('')

    // Handle input changes
    tbody.addEventListener('change', (e) => {
        if (e.target.matches('input[data-field]')) {
            const idx = parseInt(e.target.dataset.idx)
            const field = e.target.dataset.field
            state.crosswalkRows[idx][field] = e.target.value
        }
    })

    // Orphan panel
    renderOrphans()

    // Filters
    setupFilters()
}

function getRowClass(row) {
    const m = row.match_method
    if (m === 'admin_bucket') return 'admin'
    if (m === 'none') return 'none'
    if (m.startsWith('fuzzy')) return 'fuzzy'
    if (m.startsWith('normalized') || m === 'numeric_id') return 'normalized'
    if (m.startsWith('exact')) return 'exact'
    return ''
}

function renderOrphans() {
    const claimed = new Set()
    state.crosswalkRows.forEach(r => {
        const eff = r.manual_match || r.pct_matched
        if (eff) eff.split('|').forEach(p => claimed.add(p.trim()))
    })
    const orphans = state.shapefilePcts.filter(p => !claimed.has(p))

    const panel = document.getElementById('orphan-panel')
    const toggle = document.getElementById('orphan-toggle')
    const list = document.getElementById('orphan-list')

    if (orphans.length === 0) {
        panel.style.display = 'none'
        return
    }
    panel.style.display = 'block'
    toggle.textContent = `${orphans.length} shapefile PCT${orphans.length !== 1 ? 's' : ''} not matched to any reported precinct`
    list.textContent = orphans.join('  ·  ')

    toggle.onclick = () => {
        list.style.display = list.style.display === 'none' ? 'block' : 'none'
    }
}

function setupFilters() {
    const filterInput = document.getElementById('filter-input')
    const filterMethod = document.getElementById('filter-method')

    function applyFilters() {
        const text = filterInput.value.toLowerCase()
        const method = filterMethod.value
        const rows = document.querySelectorAll('#review-body tr')
        rows.forEach(tr => {
            const idx = parseInt(tr.dataset.idx)
            const row = state.crosswalkRows[idx]
            const textMatch = !text || row.precinct_report.toLowerCase().includes(text)
            const methodMatch = !method || row.match_method === method ||
                (method === 'fuzzy_pct' && row.match_method.startsWith('fuzzy')) ||
                (method === 'exact_pct' && row.match_method.startsWith('exact')) ||
                (method === 'normalized_pct' && (row.match_method.startsWith('normalized') || row.match_method === 'numeric_id'))
            tr.style.display = (textMatch && methodMatch) ? '' : 'none'
        })
    }

    filterInput.addEventListener('input', applyFilters)
    filterMethod.addEventListener('change', applyFilters)
}

function esc(s) {
    if (s == null) return ''
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
}

// ── Save / Export ─────────────────────────────────────────────────────────
document.getElementById('btn-save-review').addEventListener('click', async () => {
    const btn = document.getElementById('btn-save-review')
    btn.disabled = true
    btn.textContent = 'Saving...'
    try {
        await apiJson('POST', '/crosswalk/update', { rows: state.crosswalkRows })
        btn.textContent = 'Saved!'
        setTimeout(() => { btn.textContent = 'Save Changes'; btn.disabled = false }, 1500)
    } catch (err) {
        alert('Save failed: ' + err.message)
        btn.textContent = 'Save Changes'
        btn.disabled = false
    }
})

document.getElementById('btn-export').addEventListener('click', async () => {
    const btn = document.getElementById('btn-export')
    btn.disabled = true
    btn.textContent = 'Exporting...'
    try {
        // Save first
        await apiJson('POST', '/crosswalk/update', { rows: state.crosswalkRows })
        // Then export
        const resp = await api('POST', '/export')
        const blob = await resp.blob()
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = 'crosswalked.gpkg'
        a.click()
        URL.revokeObjectURL(url)

        document.getElementById('export-status').textContent =
            'GPKG file downloaded. You can close this tab or start over.'
        showStep('export')
    } catch (err) {
        alert('Export failed: ' + err.message)
    } finally {
        btn.textContent = 'Export GPKG →'
        btn.disabled = false
    }
})

document.getElementById('btn-back-configure').addEventListener('click', () => showStep('configure'))
document.getElementById('btn-start-over').addEventListener('click', () => location.reload())
```

- [ ] **Step 2: Commit**

```bash
git add frontend/app.js
git commit -m "feat: frontend JavaScript — step wizard, review table, export"
```

---

### Task 14: End-to-End Smoke Test

**Files:**
- Modify: `tests/test_routes.py`

- [ ] **Step 1: Add integration test that exercises the full flow**

Append to `tests/test_routes.py`:

```python
import json
import tempfile
from pathlib import Path

import geopandas as gpd
from shapely.geometry import box


def _make_shapefile_zip():
    """Create a tiny shapefile .zip in memory."""
    import zipfile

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
```

- [ ] **Step 2: Run the full test suite**

```bash
pytest tests/ -v
```

Expected: all tests pass

- [ ] **Step 3: Commit**

```bash
git add tests/test_routes.py
git commit -m "test: end-to-end smoke test for full crosswalk flow"
```

---

### Task 15: Manual Verification

- [ ] **Step 1: Start the server**

```bash
cd C:\Users\joshu\Desktop\Git Projects\crosswalker
python -m crosswalker --no-browser
```

- [ ] **Step 2: Open browser and walk through the UI**

Open `http://localhost:8765` in a browser. Verify:
1. Upload page shows with two drag-drop zones
2. Step indicators work
3. Both file types upload successfully
4. Configure page populates dropdowns with columns from uploaded files
5. Auto-detection pre-selects likely precinct columns
6. Crosswalk runs and shows results in the review table
7. Review table has color-coded rows by match method
8. Manual match input works with autocomplete
9. Orphan panel shows unmatched shapefile PCTs
10. Export downloads a .gpkg file

- [ ] **Step 3: Fix any issues found during manual testing**

- [ ] **Step 4: Final commit**

```bash
git add -A
git commit -m "polish: fixes from manual testing"
```

---

### Task 16: Run Full Test Suite and Clean Up

- [ ] **Step 1: Run all tests**

```bash
pytest tests/ -v --tb=short
```

Expected: all tests pass

- [ ] **Step 2: Verify clean import**

```bash
python -c "from crosswalker.app import app; print('OK')"
```

- [ ] **Step 3: Tag initial release**

```bash
git tag v0.1.0
```
