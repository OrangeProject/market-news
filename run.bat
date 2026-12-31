@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -m marketnews daily
if exist "%LOCALAPPDATA%\market-news\report.html" start "" "%LOCALAPPDATA%\market-news\report.html"
pause
