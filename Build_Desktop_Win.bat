@echo off
setlocal
cd /d "%~dp0"

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "DESKTOP_DIR=%~dp0desktop"
set "RES_BACKEND_DIR=%DESKTOP_DIR%\src-tauri\resources\backend"
set "PYI_WORK=%~dp0build\pyi-backend"
set "PYI_DIST=%~dp0build\pyi-dist"

if not exist "%VENV_PY%" (
  echo [ERROR] .venv not found. Create Python 3.12 venv and install requirements.txt first.
  exit /b 1
)
if not exist "%DESKTOP_DIR%\src-tauri\icons\icon.ico" (
  echo [ERROR] Missing desktop\src-tauri\icons\icon.ico required for Windows Tauri bundling.
  exit /b 1
)

echo ^>^>^> [1/3] Checking PyInstaller and local OCR models...
"%VENV_PY%" -m pip install -q pyinstaller==6.16.0
if errorlevel 1 goto fail
"%VENV_PY%" -m core.ocr_setup
if errorlevel 1 goto fail

echo ^>^>^> [2/3] Building standalone Python backend sidecar (gradedesk-backend.exe)...
if exist "%PYI_WORK%" rmdir /s /q "%PYI_WORK%"
if exist "%PYI_DIST%" rmdir /s /q "%PYI_DIST%"
if exist "%RES_BACKEND_DIR%" rmdir /s /q "%RES_BACKEND_DIR%"
if not exist "%DESKTOP_DIR%\src-tauri\resources" mkdir "%DESKTOP_DIR%\src-tauri\resources"

"%VENV_PY%" -m PyInstaller ^
  --noconfirm --clean --onedir --console ^
  --name gradedesk-backend ^
  --workpath "%PYI_WORK%" ^
  --distpath "%PYI_DIST%" ^
  --specpath "%PYI_WORK%" ^
  --paths "%~dp0." ^
  --exclude-module tkinter ^
  --exclude-module _tkinter ^
  --exclude-module customtkinter ^
  --exclude-module matplotlib ^
  --exclude-module scipy ^
  --hidden-import uvicorn.logging ^
  --hidden-import uvicorn.loops.auto ^
  --hidden-import uvicorn.protocols.http.auto ^
  --hidden-import uvicorn.protocols.websockets.auto ^
  --hidden-import uvicorn.lifespan.on ^
  --hidden-import server.app ^
  --hidden-import server.session ^
  --hidden-import server.tasks ^
  --hidden-import server.workflow_ops ^
  --hidden-import server.review_print_ops ^
  --collect-submodules core ^
  --collect-all rapidocr ^
  --collect-all onnxruntime ^
  --collect-all pypinyin ^
  --collect-all websockets ^
  server\main.py
if errorlevel 1 goto fail

move "%PYI_DIST%\gradedesk-backend" "%RES_BACKEND_DIR%"
if errorlevel 1 goto fail

echo ^>^>^> [3/3] Building standalone Windows Tauri installer...
pushd "%DESKTOP_DIR%"
call pnpm install
if errorlevel 1 (popd & goto fail)
call pnpm tauri build --config src-tauri\tauri.standalone.conf.json
if errorlevel 1 (popd & goto fail)
popd

echo Build complete! Find installers under desktop\src-tauri\target\release\bundle\
exit /b 0

:fail
echo Build failed. Please inspect the error output above.
exit /b 1
