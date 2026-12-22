@echo off
setlocal
cd /d "%~dp0"
set "RUNTIME=%LOCALAPPDATA%\htop-grafana\python-3.14.6"
if exist "%RUNTIME%\ready" if exist "%RUNTIME%\python.exe" if exist "%RUNTIME%\pythonw.exe" goto install
if not exist "%RUNTIME%" mkdir "%RUNTIME%" || goto fail
set "ARCHIVE=%RUNTIME%\runtime.zip"
curl.exe -fL --retry 4 --connect-timeout 30 "https://www.python.org/ftp/python/3.14.6/python-3.14.6-embed-amd64.zip" -o "%ARCHIVE%" || goto fail
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; if ((Get-FileHash -LiteralPath $env:ARCHIVE -Algorithm SHA256).Hash -ne 'df901e84a896ff1ee720ad03377e0c8d8c2244fda79808aeeaff6316df1cb75c') { throw 'Python SHA256 mismatch' }; Expand-Archive -LiteralPath $env:ARCHIVE -DestinationPath $env:RUNTIME -Force" || goto fail
del "%ARCHIVE%"
echo ok>"%RUNTIME%\ready"
:install
"%RUNTIME%\python.exe" -X utf8 "%~dp0install.py" %*
if errorlevel 1 goto fail
exit /b 0
:fail
echo Installation failed. See the error above.
if not defined CI pause
exit /b 1
