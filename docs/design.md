# Crosswalker — Design Spec

**Date:** 2026-05-26
**Status:** Approved

## Purpose

Standalone local web app for crosswalking election results (CSV) to precinct
boundaries (shapefile). User uploads both files, maps columns via UI,
reviews/fixes automated matches interactively, and exports a GeoPackage with
geometry + results attributes in wide format.

Zero dependency on the 2026-pipeline repo. One repo, one `pip install`, one
command to run.

## Architecture

```
crosswalker/
├── crosswalker/
│   ├── __init__.py
│   ├── __main__.py          # `python -m crosswalker` entry point
│   ├── app.py               # FastAPI app, static file serving
│   ├── matcher.py           # Precinct name matching engine
│   ├── consolidator.py      # Geometry union for multi-PCT matches
│   ├── exporter.py          # GPKG writer — joins geometry + results
│   └── routes/
│       ├── upload.py         # POST /api/upload/shapefile, /api/upload/csv
│       ├── configure.py      # POST /api/configure — column mapping
│       ├── crosswalk.py      # POST /api/crosswalk/run, GET /api/crosswalk/results
│       ├── review.py         # POST /api/crosswalk/update — manual match edits
│       └── export.py         # POST /api/export — produce GPKG
├── frontend/
│   ├── index.html            # Single-page app
│   ├── app.js
│   └── style.css
├── pyproject.toml
└── README.md
```

## User Flow

### Step 1: Upload

Drag-drop or file-browse for:
- **Shapefile** — `.zip` containing `.shp`/`.dbf`/`.shx`/`.prj`, or a loose
  `.shp` (with siblings in the same upload).
- **CSV** — any `.csv` or `.txt` with tabular election results.

Backend reads both with GeoPandas/Pandas, returns column lists to the frontend.

### Step 2: Configure Columns

UI shows column pickers for both files:

| File      | Required picks                              | Optional picks           |
|-----------|---------------------------------------------|--------------------------|
| Shapefile | Precinct ID column (auto-detect PCT/NAME)   | County column, FIPS col  |
| CSV       | Precinct name column                        | County column            |
| CSV       | Results columns (multi-select checkboxes)   |                          |

Auto-detection heuristic: scan column names for common precinct-ID patterns
(`PCT`, `PRECINCT`, `PREC`, `VTD`, `NAME20`, `UNIQUE_ID`). Pre-select the
best candidate. User can override.

If both files have a county/FIPS column, the tool can run the crosswalk
per-county (better matching when precinct names collide across counties).

### Step 3: Run Crosswalk

Backend runs the matcher. Match cascade (first wins):

1. **Exact** — case-insensitive string match
2. **Normalized** — strip "precinct"/"pct"/"ward"/leading zeros/punctuation,
   expand compass abbreviations, strip sequence-number prefixes
3. **Numeric ID** — extract the single numeric precinct identifier from both
   sides and compare
4. **Fuzzy** — best of `token_sort_ratio`, `ratio`, `partial_ratio`
   (threshold ≥ 80)

Returns a crosswalk table: one row per CSV precinct, with matched shapefile
precinct, method, confidence score, and top 2 fuzzy alternatives.

### Step 4: Review

In-browser editable table (same UX as the 2026 pipeline review step):

- Columns: reported precinct, matched PCT, method, confidence, alt 1, alt 2,
  verified (Y/N), manual match, notes
- User can:
  - Accept a match (set verified = Y)
  - Reject (clear match, set verified = N)
  - Override with manual match (type or pick from dropdown)
  - Enter pipe-separated PCTs for consolidation (`PCT1|PCT2|PCT3`)
  - Enter multiple reported precincts mapping to one shapefile PCT (split)
- Color-coding: green = exact/normalized, yellow = fuzzy, red = unmatched
- Filter/sort controls

### Step 5: Export

Click export → backend:

1. Reads the reviewed crosswalk (with manual overrides applied)
2. For each reported precinct:
   - Looks up the matched shapefile polygon(s)
   - If multiple PCTs (consolidation): union the geometries via Shapely
   - Joins the CSV results columns for that precinct
3. Writes a GeoPackage (`.gpkg`) with one feature per reported precinct,
   geometry from the shapefile, and all selected results columns as attributes
4. Browser downloads the file

Wide format: each results column from the CSV stays as-is — no pivoting.

## Core Modules

### `matcher.py`

Ported from `2026-pipeline/crosswalk/matcher.py`. The match engine is
domain-agnostic — it matches string lists, not election-specific data.

Changes from the 2026 version:
- FIPS/UID coupling is optional (works with or without FIPS prefix)
- No dependency on `shared.config` or any pipeline module
- `match_precincts(report_names, shapefile_names)` is the public API
- Admin-bucket detection (provisional/absentee/mail-ballot) stays — flags
  non-geographic precincts so the user can handle them

### `consolidator.py`

New module. Input: reviewed crosswalk DataFrame + shapefile GeoDataFrame.
Output: GeoDataFrame keyed by reported precinct with unioned geometry.

Handles:
- 1:1 match — geometry copied directly
- Many-shapefile-to-one-report (consolidation) — `shapely.ops.unary_union`
- One-shapefile-to-many-report (split) — same geometry assigned to each
- Unmatched precincts — included with `None` geometry + a flag column

### `exporter.py`

Joins consolidated geometry with CSV results. Aggregation rule for splits:
if two reported precincts share one shapefile polygon, both get the polygon
geometry and their own results (no vote aggregation — that's the user's data).

Output format: GeoPackage via `geopandas.to_file(path, driver="GPKG")`.

## State Management

In-memory server-side session (Python dict keyed by session UUID, set via
cookie). Stores:

- Uploaded shapefile GeoDataFrame
- Uploaded CSV DataFrame
- Column configuration dict
- Crosswalk results DataFrame
- Review edits

No database. No persistence beyond the process. Closing the server loses
all state. This is a tool, not a platform.

## Dependencies

```
fastapi
uvicorn[standard]
geopandas
pandas
rapidfuzz
shapely
fiona
python-multipart   # for file uploads
```

No React, no npm, no build step. Frontend is vanilla HTML/JS/CSS served as
FastAPI static files.

## Entry Point

```bash
pip install -e .
python -m crosswalker          # starts server on localhost:8765
python -m crosswalker --port 9000  # custom port
```

Opens browser automatically on launch.
