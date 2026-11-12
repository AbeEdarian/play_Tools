@echo off
chcp 65001 >nul
cd /d "%~dp0"
call _env.bat
if not defined PYEXE exit /b 1
if not exist logs mkdir logs
"%PYEXE%" huya_core.py --once --headless >> logs\scheduled.log 2>&1
exit /b %errorlevel%
