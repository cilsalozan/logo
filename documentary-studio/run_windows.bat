@echo off
rem Documentary Studio - update to the newest version from GitHub and start it (from source).
rem First run: creates a private Python environment in .venv (a few minutes). Later runs: a few seconds.
rem Needs: Python 3.12+, Git and FFmpeg (see README "Run from source").
setlocal
cd /d "%~dp0"

where git >nul 2>nul || (echo Git is not installed. Run:  winget install Git.Git & pause & exit /b 1)
where py >nul 2>nul || (echo Python is not installed. Run:  winget install Python.Python.3.12 & pause & exit /b 1)

echo Getting the newest version...
git pull --ff-only
if errorlevel 1 (
  echo.
  echo Could not update automatically ^(local changes or no internet^). Starting the version you have.
)

if not exist ".venv\Scripts\python.exe" (
  echo Creating the Python environment ^(first run only^)...
  py -3.12 -m venv .venv || py -3 -m venv .venv || (echo Could not create the environment. & pause & exit /b 1)
)

echo Installing or updating components...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -e . || (echo Installation failed. & pause & exit /b 1)

echo Starting Documentary Studio...
start "" ".venv\Scripts\pythonw.exe" -m documentary_studio
endlocal
