@echo off
setlocal
cd /d "%~dp0"
set "CABINET_PY=python"
if exist "python\python.exe" set "CABINET_PY=%~dp0python\python.exe"
"%CABINET_PY%" -X utf8 -m cabinet setup --if-needed --db "var\cabinet.sqlite3"
if errorlevel 1 goto failed
"%CABINET_PY%" -X utf8 -m cabinet serve --db "var\cabinet.sqlite3" --port 18769 --open-browser
if errorlevel 1 goto failed
exit /b 0
:failed
echo Startup failed. Review the error above and the deployment guide.
pause
exit /b 1
