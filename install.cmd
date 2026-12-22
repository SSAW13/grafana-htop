@echo off
setlocal
cd /d "%~dp0"
set "RUNTIME=%LOCALAPPDATA%\htop-grafana\python-3.14.6"
if exist "%RUNTIME%\ready" if exist "%RUNTIME%\python.exe" if exist "%RUNTIME%\pythonw.exe" goto install
if not exist "%RUNTIME%" mkdir "%RUNTIME%" || goto fail
if "%GHT_OFFLINE%"=="1" (
  set "ARCHIVE=%~dp0packages\runtime.zip"
  goto verify
)
set "ARCHIVE=%RUNTIME%\runtime.zip"
curl.exe -fL --retry 4 --connect-timeout 30 "https://www.python.org/ftp/python/3.14.6/python-3.14.6-embed-amd64.zip" -o "%ARCHIVE%" || goto fail
:verify
set "PYTHON_SHA256=df901e84a896ff1ee720ad03377e0c8d8c2244fda79808aeeaff6316df1cb75c"
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $sha=[System.Security.Cryptography.SHA256]::Create(); try { $actual=[BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($env:ARCHIVE))).Replace('-','') } finally { $sha.Dispose() }; if ($actual -ne $env:PYTHON_SHA256) { throw 'Python SHA256 mismatch' }" || goto fail
"%SystemRoot%\System32\tar.exe" -xf "%ARCHIVE%" -C "%RUNTIME%" || goto fail
if not exist "%RUNTIME%\python.exe" goto fail
if not exist "%RUNTIME%\pythonw.exe" goto fail
if not "%GHT_OFFLINE%"=="1" del "%ARCHIVE%"
echo ok>"%RUNTIME%\ready"
:install
"%RUNTIME%\python.exe" -X utf8 "%~dp0install.py" %*
if errorlevel 1 goto fail
exit /b 0
:fail
echo Installation failed. See the error above.
if not defined CI pause
exit /b 1
