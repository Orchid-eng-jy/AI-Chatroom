@echo off
setlocal
cd /d "%~dp0"
python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if errorlevel 1 goto trylauncher
python -m server.main
goto finish
:trylauncher
py -3 -m server.main
:finish
if errorlevel 1 pause
