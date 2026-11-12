@echo off
chcp 65001 >nul
cd /d "%~dp0"
call _env.bat
if not defined PYEXE (
  echo [ERROR] Python 3 not found. Please run setup.bat first / install Python 3.10+.
  pause
  exit /b 1
)
"%PYEXE%" launcher.py
if errorlevel 1 (
  echo.
  echo [ERROR] The app exited with an error. See logs\ for details.
  pause
)
