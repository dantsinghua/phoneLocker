@echo off
setlocal
cd /d "%~dp0"
set "CABINET_PY=python"
if exist "python\python.exe" set "CABINET_PY=%~dp0python\python.exe"
"%CABINET_PY%" -B -X utf8 tools\verify_release.py --tcp
set "CABINET_RESULT=%ERRORLEVEL%"
if not "%CABINET_RESULT%"=="0" echo Verification reported a failure. Review the output above.
pause
exit /b %CABINET_RESULT%
