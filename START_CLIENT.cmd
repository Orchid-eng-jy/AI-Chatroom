@echo off
setlocal
cd /d "%~dp0"
python -c "import tkinter" >nul 2>nul
if errorlevel 1 goto trylauncher
python -m client %*
goto finish
:trylauncher
py -3 -m client %*
:finish
if errorlevel 1 pause
