@echo off
setlocal
cd /d "%~dp0"
if not exist "var\cabinet.pid" (
  echo No active background PID file found at var\cabinet.pid.
  exit /b 0
)
for /f "usebackq tokens=*" %%P in ("var\cabinet.pid") do (
  echo Stopping Phone Cabinet background service PID %%P...
  taskkill /PID %%P /F
)
del /f /q "var\cabinet.pid" >nul 2>nul
echo Service stopped.
exit /b 0
