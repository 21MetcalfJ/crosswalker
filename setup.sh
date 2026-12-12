#!/usr/bin/env sh
# One-time setup (macOS / Linux): a private Python environment in .venv with Crosswalker's packages.
# Needs Python 3.10-3.13. Nothing outside this folder is changed.  Run:  sh setup.sh
set -e
cd "$(dirname "$0")"
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,13) else 1)'; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.10 - 3.13 was not found. Install it from https://www.python.org/downloads/ and run this again."
  exit 1
fi
echo "Using: $PY"
[ -x .venv/bin/python ] || "$PY" -m venv .venv
.venv/bin/python -m pip install --upgrade pip --quiet
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
.venv/bin/python -c "import geopandas, pyogrio, fastapi, rapidfuzz; print('Crosswalker is ready. Run:  sh start.sh')"
