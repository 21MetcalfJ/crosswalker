# Crosswalker

Standalone local web app for crosswalking election results (CSV) to precinct
boundaries (shapefile). Upload both files, map columns, review the automated
matches, and export a GeoPackage with geometry plus results attributes.

## Install (any computer)

Needs Python 3.10–3.13 ([python.org](https://www.python.org/downloads/); on
Windows tick "Add python.exe to PATH"). Nothing else: no Node, no GDAL, no
compiler, no admin rights.

```bash
git clone https://github.com/21MetcalfJ/crosswalker.git
cd crosswalker
```

Then, once:

| Windows | macOS / Linux |
|---|---|
| double-click `setup.bat` | `sh setup.sh` |

Setup makes a private environment in `.venv\` inside the folder and installs
the packages in `requirements.txt` there, prebuilt wheels only, so nothing on
the rest of the computer changes. It takes a couple of minutes. Delete `.venv`
to undo it.

The compiled frontend ships in `frontend_dist/`, so the app runs straight from
the clone.

## Run

| Windows | macOS / Linux |
|---|---|
| double-click `start.bat` | `sh start.sh` |

The app opens at http://localhost:8766. Options pass through:
`start.bat --port 9000`, `start.bat --no-browser`.

If you already have the packages in your own Python, `python -m crosswalker`
works too (`pip install -e .` installs them).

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
