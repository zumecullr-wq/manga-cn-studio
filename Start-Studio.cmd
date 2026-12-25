@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0"
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" studio.py %*
) else if exist "..\.venv\Scripts\python.exe" (
  "..\.venv\Scripts\python.exe" studio.py %*
) else (
  python studio.py %*
)
set "STATUS=%errorlevel%"
if not "%STATUS%"=="0" if "%~1"=="" pause
exit /b %STATUS%
