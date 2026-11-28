@echo off
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 run.py %*
) else (
  python run.py %*
)
if errorlevel 1 (
  echo.
  echo StreamGrab did not start. If Python is missing, install it from python.org
  echo and tick "Add python.exe to PATH" during setup.
  pause
)
