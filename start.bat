@echo off
cd /d "%~dp0"
rem 1. The portable bundle carries its own Python in .\python
if exist "python\python.exe" (
  "python\python.exe" -m crosswalker %*
  exit /b
)
rem 2. A folder set up with setup.bat
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m crosswalker %*
  exit /b
)
rem 3. The Python on PATH, if it already has the packages (a developer machine)
python -c "import geopandas, fastapi, rapidfuzz" >nul 2>&1 && (
  python -m crosswalker %*
  exit /b
)
echo Crosswalker is not set up yet: double-click setup.bat first.
pause
