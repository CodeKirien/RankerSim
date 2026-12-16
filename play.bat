@echo off
rem Double-click to play RankerSim in your web browser.
cd /d "%~dp0"

rem Find Python: the "py" launcher, then the usual install folder, then plain "python".
set "PY="
where py >nul 2>nul && set "PY=py"
if not defined PY for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-3*") do if exist "%%D\python.exe" set "PY=%%D\python.exe"
if not defined PY for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%D\python.exe" set "PY=%%D\python.exe"
if not defined PY set "PY=python"

"%PY%" -m rankersim.web
if errorlevel 1 pause
