@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: Python 3.11 or 3.12 is required. Creating local environment...
  py -3.12 -m venv .venv 2>nul
  if errorlevel 1 py -3.11 -m venv .venv 2>nul
  if not exist ".venv\Scripts\python.exe" (
    echo Please install Python 3.12 from https://www.python.org/downloads/windows/
    echo Keep Python Launcher and Tcl/Tk enabled during installation.
    pause
    exit /b 1
  )
)
if not exist ".venv\ready-v105.flag" (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Dependency installation failed. Check your network and try again.
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m core.ocr_setup
  if errorlevel 1 (
    echo Local OCR setup failed. Check the error above, then restart Start.bat.
    pause
    exit /b 1
  )
  echo ready> .venv\ready-v105.flag
)
".venv\Scripts\python.exe" -c "import openpyxl" 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install openpyxl==3.1.5
  if errorlevel 1 echo Excel roster import is unavailable. CSV import is still available.
)
".venv\Scripts\python.exe" -c "import pypinyin" 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install pypinyin==0.55.0
  if errorlevel 1 echo Full pinyin comparison is unavailable. Exact-name and roster-number matching are still available.
)
".venv\Scripts\python.exe" -c "import websockets.sync.client" 2>nul
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install websockets==15.0.1
  if errorlevel 1 echo Optional Hanvon WebScan is unavailable. NAPS2 scanning still works.
)
".venv\Scripts\python.exe" app.py
if errorlevel 1 pause
