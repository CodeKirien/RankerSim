@echo off
rem Plays the browser version of RankerSim on this computer.
rem Browsers won't run the game straight from a file, so this starts a tiny
rem local web server (it comes with Python) and opens the game in your browser.
rem Leave this window open while you play; close it to stop.
cd /d "%~dp0"
set PORT=8765
where py >nul 2>nul && (set PY=py) || (set PY=python)
%PY% --version >nul 2>nul || (
  echo Python was not found. Install it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" during the install. Then run this again.
  pause
  exit /b 1
)
echo RankerSim is running at http://127.0.0.1:%PORT%/
echo Leave this window open while you play. Close it to stop.
start "" http://127.0.0.1:%PORT%/
%PY% -m http.server %PORT% --bind 127.0.0.1
