@echo off
setlocal
cd /d "%~dp0"
if exist "e2e\fixture_service.py" goto ready
cd /d ".."
:ready
set "CABINET_PY=python"
if exist "python\python.exe" set "CABINET_PY=%CD%\python\python.exe"
if exist "e2e-training\training.sqlite3" goto inspect
"%CABINET_PY%" -B -X utf8 -m e2e.fixture_service --make-training "e2e-training"
if errorlevel 1 goto failed
:inspect
"%CABINET_PY%" -B -X utf8 -m cabinet check --db "e2e-training\training.sqlite3"
if errorlevel 1 goto failed
"%CABINET_PY%" -B -X utf8 -m cabinet serve --db "e2e-training\training.sqlite3" --port 18771 --open-browser
if errorlevel 1 goto failed
exit /b 0
:failed
echo Training startup failed. See the error above.
pause
exit /b 1
