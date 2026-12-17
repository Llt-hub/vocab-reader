@echo off
rem vocab-reader launcher for Windows.
rem Keep this file ASCII-only: cmd.exe renders UTF-8 Chinese unreliably,
rem so all user-facing Chinese lives in tools\bootstrap.py instead.
chcp 65001 >nul
cd /d "%~dp0"

set "PY="
py -3 -c "import sys" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>&1 && set "PY=python"

if not defined PY (
  echo.
  echo [vocab-reader] Python not found on this computer.
  echo   1^) Download Python 3.10 or newer: https://www.python.org/downloads/
  echo   2^) During setup, tick "Add python.exe to PATH".
  echo   3^) Then double-click this file again.
  echo.
  start "" "https://www.python.org/downloads/"
  pause
  exit /b 1
)

%PY% "tools\bootstrap.py" %*
if errorlevel 1 pause