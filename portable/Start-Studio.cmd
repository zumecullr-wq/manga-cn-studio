@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
title Manga CN Studio
pushd "%~dp0" || goto :badfolder
if not exist "runtime\python.exe" goto :incomplete
if not exist "runtime\python312._pth" goto :incomplete
if not exist "launch.py" goto :incomplete
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUSERBASE="
set "VIRTUAL_ENV="
set "CONDA_PREFIX="
echo Manga CN Studio - Starting local workspace...
"runtime\python.exe" -I -B -X utf8 -u "launch.py" %*
set "STATUS=%errorlevel%"
popd
if "%STATUS%"=="0" exit /b 0
echo Startup failed. See README.md for troubleshooting.
if "%~1"=="" pause
exit /b %STATUS%
:incomplete
popd
:badfolder
echo Please extract the entire ZIP to a writable folder before starting.
if "%~1"=="" pause
exit /b 1
