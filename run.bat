@echo off
cd /d "%~dp0"
title NeoForge Scouting Platform
where python >nul 2>nul
if errorlevel 1 goto :nopython
if not exist .venv\Scripts\activate.bat (
  echo Setting up for the first time, this takes a minute...
  python -m venv .venv
  if errorlevel 1 goto :fail
)
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
if errorlevel 1 goto :fail
if not exist .env (
  copy .env.example .env >nul
  echo.
  echo A settings file was created. Notepad will open: add your keys, save, and close it.
  pause
  notepad .env
)
start "" /min cmd /c "timeout /t 4 >nul & start http://localhost:8000"
echo.
echo NeoForge Scouting is running at http://localhost:8000
echo Keep this window open. Close it, or press Ctrl+C, to stop.
echo.
uvicorn app.main:app
pause
exit /b 0
:nopython
echo Python is not installed.
echo 1. Install it from https://www.python.org/downloads/
echo 2. Tick "Add python.exe to PATH" on the first screen
echo 3. Double-click this file again
pause
exit /b 1
:fail
echo.
echo Something went wrong. Copy the message above and send it to Claude.
pause
exit /b 1
