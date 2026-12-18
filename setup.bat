@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup.ps1" %*
set "RESULT=%ERRORLEVEL%"
echo.
if not defined BOINGBOING_NO_PAUSE pause
exit /b %RESULT%
