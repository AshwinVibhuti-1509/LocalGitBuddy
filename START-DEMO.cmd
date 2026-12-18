@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto fallback
py -3 -B studio\demo_server.py
if errorlevel 1 pause
exit /b
:fallback
python -B studio\demo_server.py
if errorlevel 1 (echo Python unavailable or preview failed. Open web\index.html directly in a browser or use a static web server. & pause)
