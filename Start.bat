@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: Python 3.12 is required. Creating local environment...
  py -3.12 -m venv .venv 2>nul
  if errorlevel 1 py -3.11 -m venv .venv 2>nul
  if errorlevel 1 python -m venv .venv 2>nul
  if not exist ".venv\Scripts\python.exe" (
    echo Please install Python 3.12 from https://www.python.org/downloads/windows/
    pause
    exit /b 1
  )
)
if not exist ".venv\ready-web.flag" (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Dependency installation failed. Check your network and try again.
    pause
    exit /b 1
  )
  echo ready> .venv\ready-web.flag
)
if not exist "desktop\dist\index.html" (
  echo Building Web panel assets...
  pushd desktop
  call pnpm install --frozen-lockfile || call npm install
  call pnpm build || call npm run build
  popd
)
".venv\Scripts\python.exe" web_launcher.py
if errorlevel 1 pause
