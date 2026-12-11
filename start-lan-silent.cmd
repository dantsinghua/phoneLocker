@echo off
setlocal
cd /d "%~dp0"
set "CABINET_PY=python"
set "CABINET_PYW=pythonw"
if exist "python\python.exe" set "CABINET_PY=%~dp0python\python.exe"
if exist "python\pythonw.exe" set "CABINET_PYW=%~dp0python\pythonw.exe"
"%CABINET_PY%" -X utf8 -m cabinet setup --if-needed --db "var\cabinet.sqlite3"
if errorlevel 1 goto failed
if exist "var\cabinet.pid" (
  echo Checking existing background service...
  for /f "usebackq tokens=*" %%P in ("var\cabinet.pid") do taskkill /PID %%P /F >nul 2>nul
  del /f /q "var\cabinet.pid" >nul 2>nul
)
start "" "%CABINET_PYW%" -X utf8 -m cabinet serve --db "var\cabinet.sqlite3" --host 0.0.0.0 --port 18769 --pid-file "var\cabinet.pid" --log-file "var\cabinet.log" --open-browser
echo Phone Cabinet LAN Service started silently in background (port 18769).
"%CABINET_PY%" -X utf8 -m cabinet lan-info --port 18769
echo Log file: var\cabinet.log
timeout /t 4 >nul
exit /b 0
:failed
echo Startup failed. Review the error above and the deployment guide.
pause
exit /b 1
