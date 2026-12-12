"""Build NeoForge-Scouting.bat: ONE file that carries the whole app and runs with a double-click.

    python tools/build_launcher.py            # writes dist/NeoForge-Scouting.bat

On Windows the .bat unpacks the app to %USERPROFILE%\\NeoForgeScouting (keeping your .env and
database on updates), installs Python with winget if it is missing, sets up a virtual
environment, opens Notepad for settings on first run, starts the app and opens the browser.
"""
import base64
import io
import pathlib
import subprocess
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
INCLUDE = ("app/", "requirements.txt", ".env.example", "README.md")
MARKER = ":::PAYLOAD:::"

HEAD = r'''@echo off
setlocal EnableExtensions
title NeoForge Scouting Platform
set "APP=%USERPROFILE%\NeoForgeScouting"
echo.
echo  NeoForge Technologies - Scouting Platform
echo  -----------------------------------------
echo.
call :findpython
if not defined PY goto :installpython
:havepython
echo [1/4] Unpacking to %APP%
powershell -NoProfile -ExecutionPolicy Bypass -Command "$l=[IO.File]::ReadAllLines('%~f0'); $i=[Array]::IndexOf($l,'@MARKER@'); $b=($l[($i+1)..($l.Length-1)] -join ''); $z=Join-Path $env:TEMP 'neoforge-scouting.zip'; [IO.File]::WriteAllBytes($z,[Convert]::FromBase64String($b)); Expand-Archive -LiteralPath $z -DestinationPath '%APP%' -Force; Remove-Item $z"
if errorlevel 1 goto :fail
cd /d "%APP%"
echo [2/4] Preparing Python (the first time takes a minute or two)
if exist ".venv\Scripts\python.exe" goto :venvok
%PY% -m venv .venv
if errorlevel 1 goto :fail
:venvok
call ".venv\Scripts\activate.bat"
python -m pip install -q -r requirements.txt
if errorlevel 1 goto :fail
echo [3/4] Settings
if exist ".env" goto :envok
copy ".env.example" ".env" >nul
echo.
echo  A settings file will open in Notepad. Add your keys, SAVE it, then close Notepad.
echo  You can leave everything blank for now and add keys later.
pause
notepad ".env"
:envok
echo [4/4] Starting. Your browser opens in a few seconds.
start "" /min cmd /c "timeout /t 5 >nul & start http://localhost:8000"
echo.
echo  Running at http://localhost:8000
echo  Keep this window open while you use it. Close it to stop.
echo.
python -m uvicorn app.main:app
echo.
echo  The app stopped.
pause
exit /b 0

:findpython
set "PY="
py -3 --version >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY exit /b 0
python --version >nul 2>nul
if not errorlevel 1 set "PY=python"
exit /b 0

:installpython
echo Python was not found. Trying to install it automatically, this takes a few minutes.
winget --version >nul 2>nul
if errorlevel 1 goto :nopython
winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PY goto :havepython
goto :nopython

:nopython
echo.
echo Could not install Python automatically.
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
'''.replace("@MARKER@", MARKER)


def payload() -> bytes:
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.split()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            if f.startswith(INCLUDE):
                z.write(ROOT / f, f)
    return buf.getvalue()


def build() -> pathlib.Path:
    b64 = base64.b64encode(payload()).decode()
    lines = [b64[i:i + 76] for i in range(0, len(b64), 76)]
    text = "\r\n".join(HEAD.replace("\r\n", "\n").split("\n") + [MARKER] + lines) + "\r\n"
    out = ROOT / "dist" / "NeoForge-Scouting.bat"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(text.encode("ascii"))
    return out


if __name__ == "__main__":
    print(build())
