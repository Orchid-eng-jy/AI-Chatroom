@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONHOME=%~dp0runtime"
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "TCL_LIBRARY=%~dp0runtime\Library\lib\tcl8.6"
set "TK_LIBRARY=%~dp0runtime\Library\lib\tk8.6"
set "PATH=%~dp0runtime;%~dp0runtime\DLLs;%PATH%"
"%~dp0runtime\python.exe" -B -s "%~dp0_launcher.py" %*
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" pause
exit /b %RESULT%
