@echo off
chcp 65001 >nul
cd /d "%~dp0"
call _env.bat
if not defined PYEXE (
  echo [ERROR] Python 3 not found. Please install Python 3.10+ and add it to PATH.
  pause
  exit /b 1
)
echo Using Python: %PYEXE%
echo Installing dependencies into vendor\ ...
if exist "wheels" (
  "%PYEXE%" -m pip install --no-index --find-links=wheels --target vendor -r requirements.txt
  if errorlevel 1 "%PYEXE%" -m pip install --target vendor -r requirements.txt -i https://pypi.org/simple
) else (
  "%PYEXE%" -m pip install --target vendor -r requirements.txt -i https://pypi.org/simple
)
echo Verifying ...
"%PYEXE%" -c "import sys; sys.path.insert(0,'vendor'); from playwright.sync_api import sync_playwright; print('OK: Playwright is ready')"
if errorlevel 1 (
  echo [ERROR] Dependency check failed.
) else (
  echo Done. You can now run start.bat
)
pause
