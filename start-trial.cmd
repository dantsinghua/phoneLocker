@echo off
setlocal
cd /d "%~dp0"
set "CABINET_PY=python"
if exist "python\python.exe" set "CABINET_PY=%~dp0python\python.exe"
"%CABINET_PY%" -X utf8 -m cabinet trial --if-needed --db "var\trial.sqlite3"
if errorlevel 1 goto failed
"%CABINET_PY%" -X utf8 -m cabinet serve --db "var\trial.sqlite3" --port 18770 --open-browser
if errorlevel 1 goto failed
exit /b 0
:failed
echo Startup failed. Review the error above and the deployment guide.
pause
exit /b 1
