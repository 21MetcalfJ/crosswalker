# Crosswalker

Standalone local web app for crosswalking election results (CSV) to precinct
boundaries (shapefile). Upload both files, map columns, review the automated
matches, and export a GeoPackage with geometry plus results attributes.

## Install

Requires Python 3.10+.

```bash
pip install -e .
```

That pulls FastAPI, GeoPandas, Shapely, Fiona, pandas, RapidFuzz, and Uvicorn.
The compiled frontend ships in `frontend_dist/` — no Node toolchain needed to
run the app.

## Run

```bash
python -m crosswalker              # starts on http://localhost:8766
python -m crosswalker --port 9000  # custom port
python -m crosswalker --no-browser # don't auto-open the browser
```

On Windows you can also double-click `start.bat`.

## Workflow

1. **Upload** — drop in a shapefile (`.zip` of `.shp/.dbf/.shx/.prj`, or a
   loose `.shp` with siblings) and a results CSV.
2. **Configure** — pick the precinct-ID column on each side, plus the results
   columns to carry through. Optional county/FIPS columns enable per-county
   matching when precinct names collide across counties.
3. **Crosswalk** — the matcher runs an exact → normalized → numeric-ID →
   fuzzy cascade and returns a table with method, confidence, and top
   alternatives.
4. **Review** — edit matches inline: accept, reject, override, consolidate
   (`PCT1|PCT2|PCT3`), or split. Green = exact/normalized, yellow = fuzzy,
   red = unmatched. Absentee/provisional rows are flagged for allocation.
5. **Export** — download a GeoPackage with one feature per reported precinct,
   geometry pulled (and unioned where needed) from the shapefile, and the
   selected CSV columns as attributes.

State lives in an in-memory session keyed by cookie. Closing the server drops
everything — this is a desktop tool, not a service.

## Project layout

```
crosswalker/          FastAPI app, matcher, consolidator, exporter, routes
frontend/             Vite + React source (only needed if you edit the UI)
frontend_dist/        Built UI served by the app — committed, no Node required
docs/design.md        Full design spec
tests/                pytest suite
```

## Developing the frontend

If you change anything under `frontend/src`, rebuild before committing so the
shipped bundle stays in sync:

```bash
cd frontend
npm install
npm run build        # writes to ../frontend_dist
```

Commit the updated `frontend_dist/` alongside the source change — that's what
keeps the repo runnable on a fresh clone without Node installed.

## Tests

```bash
pip install -e ".[dev]"
pytest
```
