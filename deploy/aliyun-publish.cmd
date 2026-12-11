@echo off
setlocal
wsl.exe -d Ubuntu-24.04 --cd "%~dp0." --exec python3 -B publish.py --via-vps
set "PUBLISH_EXIT=%ERRORLEVEL%"
if not "%PUBLISH_EXIT%"=="0" echo Publish or public verification did not complete. Exit %PUBLISH_EXIT%.
pause
exit /b %PUBLISH_EXIT%
