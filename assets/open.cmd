@echo off
call "%~dp0start.cmd"
for /L %%i in (1,1,60) do (
  curl.exe --noproxy "*" -fs --max-time 1 http://localhost:3000/api/health >nul && goto open
  timeout /t 1 /nobreak >nul
)
echo Check state\monitor.log
pause
exit /b 1
:open
start "" "http://localhost:3000/d/fedora-htop/monitor?orgId=1&kiosk"
