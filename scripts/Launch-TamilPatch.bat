@echo off
setlocal
cd /d "%~dp0\.."

if exist "TamilPatchUniversal.exe" (
    start "" "TamilPatchUniversal.exe"
    exit /b 0
)

if not exist ".venv\Scripts\pythonw.exe" (
    echo Setting up TamilPatch Universal Python environment...
    py -3 -m venv .venv
    if errorlevel 1 (
        echo Python 3.11+ was not found. Please install Python from https://www.python.org/downloads/
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -e .
)

start "" ".venv\Scripts\pythonw.exe" -m tamilpatch.ui.app
endlocal
