@echo off
setlocal
cd /d "%~dp0"
if exist "e2e\run.mjs" goto ready
cd /d ".."
:ready
set "CABINET_NODE=node"
if exist "e2e-support\node\node.exe" set "CABINET_NODE=%CD%\e2e-support\node\node.exe"
if exist "e2e-support\playwright-core\package.json" set "CABINET_PLAYWRIGHT_ROOT=%CD%\e2e-support\playwright-core"
if exist "python\python.exe" set "CABINET_E2E_PYTHON=%CD%\python\python.exe"
"%CABINET_NODE%" "e2e\run.mjs" --show-report %*
set "CABINET_TEST_EXIT=%ERRORLEVEL%"
echo Playwright exit code: %CABINET_TEST_EXIT%
pause
exit /b %CABINET_TEST_EXIT%
