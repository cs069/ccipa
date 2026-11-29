@echo off
rem Double-click to run CCIPA locally on Windows. All the work is done by run_local.py.
cd /d "%~dp0"
title CCIPA (local)

set "PYEXE="
where py >nul 2>nul && py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul && set "PYEXE=py -3"
if not defined PYEXE (
  where python >nul 2>nul && python -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul && set "PYEXE=python"
)
if not defined PYEXE (
  echo.
  echo Python 3.12 or newer was not found.
  echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
  echo then double-click run-local.bat again.
  echo.
  pause
  exit /b 1
)

%PYEXE% run_local.py
echo.
pause
