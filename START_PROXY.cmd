@echo off
setlocal
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if errorlevel 1 goto trylauncher
python -u tools\tcp_fragment_proxy.py %*
goto finish
:trylauncher
py -3 -u tools\tcp_fragment_proxy.py %*
:finish
if errorlevel 1 pause
