@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\build_installer.ps1" %*
set "RESULT=%ERRORLEVEL%"
echo.
if not defined BOINGBOING_NO_PAUSE pause
exit /b %RESULT%
