@echo off
rem One-time setup: a private Python environment in .venv with Crosswalker's packages.
rem Needs Python 3.10-3.13 (python.org installer). Nothing outside this folder is changed.
setlocal
cd /d "%~dp0"

set "PY="
for %%V in (3.13 3.12 3.11 3.10) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,13) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo.
  echo Python 3.10 - 3.13 was not found.
  echo Install it from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^),
  echo then run setup.bat again.
  pause
  exit /b 1
)

echo Using: %PY%
if not exist ".venv\Scripts\python.exe" (
  %PY% -m venv .venv || goto :fail
)
".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet || goto :fail
".venv\Scripts\python.exe" -m pip install --only-binary=:all: -r requirements.txt || goto :fail
".venv\Scripts\python.exe" -c "import geopandas, pyogrio, fastapi, rapidfuzz; print('Crosswalker is ready. Double-click start.bat to run it.')" || goto :fail
pause
exit /b 0

:fail
echo.
echo Setup failed - see the messages above.
pause
exit /b 1
