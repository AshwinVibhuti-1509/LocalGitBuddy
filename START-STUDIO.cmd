@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto fallback
py -3 -c "import sys; assert sys.version_info >= (3,13)" >nul 2>nul
if errorlevel 1 goto fallback
py -3 -B studio\backend.py --choose
if errorlevel 1 pause
exit /b
:fallback
python -c "import sys; assert sys.version_info >= (3,13)" >nul 2>nul
if errorlevel 1 (echo Python 3.13 or newer and Git are required. & pause & exit /b 3)
python -B studio\backend.py --choose
if errorlevel 1 pause
