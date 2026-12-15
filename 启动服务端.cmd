@echo off
chcp 65001 >nul
call "%~dp0一键启动.cmd" --server
exit /b %errorlevel%
