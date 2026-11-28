@echo off
setlocal
cd /d "%~dp0"

REM Prefer of-ps venv Python, then py launcher, then python.
set PY=
if exist "of-ps-main\venv\Scripts\python.exe" set PY=of-ps-main\venv\Scripts\python.exe
if "%PY%"=="" (
  where py >nul 2>&1 && set PY=py -3
)
if "%PY%"=="" set PY=python

echo Starting OverField Launcher...
%PY% launcher_gui.py %*
if errorlevel 1 pause
