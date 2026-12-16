@echo off
rem Double-click to play RankerSim in your web browser.
cd /d "%~dp0"
python -m rankersim.web
if errorlevel 1 pause
