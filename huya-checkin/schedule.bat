@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Creating Windows scheduled task "HuyaDailyCheckin" (runs daily at 09:30)...
schtasks /Create /TN "HuyaDailyCheckin" /TR "\"%~dp0daily.bat\"" /SC DAILY /ST 09:30 /F
echo.
echo To change the time: run  schtasks /Delete /TN "HuyaDailyCheckin" /F  then edit this file and run again.
echo To remove:          schtasks /Delete /TN "HuyaDailyCheckin" /F
pause
