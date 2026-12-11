@echo off
setlocal EnableExtensions DisableDelayedExpansion
if "%~1"=="" goto usage
set "CABINET_SELECTED_DB=%~f1"
if not exist "%CABINET_SELECTED_DB%" goto missing
pushd "%~dp0" || exit /b 2
set "CABINET_PY=python"
if exist "python\python.exe" set "CABINET_PY=%CD%\python\python.exe"
"%CABINET_PY%" -B -X utf8 -m cabinet migrate --db "%CABINET_SELECTED_DB%"
set "CABINET_RESULT=%ERRORLEVEL%"
popd
exit /b %CABINET_RESULT%
:usage
echo Usage: migrate-database.cmd "path-to-existing-database"
exit /b 2
:missing
echo Database file not found.
exit /b 2
