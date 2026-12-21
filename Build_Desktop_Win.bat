@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PROJECT_DIR=%~dp0"
set "VENV_PY=%PROJECT_DIR%.venv\Scripts\python.exe"
set "DESKTOP_DIR=%PROJECT_DIR%desktop"
set "PYI_WORK=%PROJECT_DIR%build\pyi-web"
set "PYI_DIST=%PROJECT_DIR%dist"
set "APP_DIR=%PYI_DIST%\GradeDesk"
set "PACK_VENV="
set "SLIM_WHL="

if not defined GRADEDESK_BUNDLE_OCR set "GRADEDESK_BUNDLE_OCR=0"
if not defined GRADEDESK_SLIM_OPENCV set "GRADEDESK_SLIM_OPENCV=1"

:parse_args
if "%~1"=="" goto args_done
if /i "%~1"=="--bundle-ocr" (
  set "GRADEDESK_BUNDLE_OCR=1"
  shift
  goto parse_args
)
if /i "%~1"=="--stock-opencv" (
  set "GRADEDESK_SLIM_OPENCV=0"
  shift
  goto parse_args
)
echo [ERROR] Unknown option: %~1 ^(supported: --bundle-ocr / --stock-opencv^)
exit /b 1

:args_done
if not exist "%VENV_PY%" (
  echo [ERROR] .venv not found. Create Python 3.12 venv and install requirements.txt first.
  exit /b 1
)

echo ^>^>^> [1/5] Building Web panel static bundle ^(desktop\dist^)...
pushd "%DESKTOP_DIR%"
call pnpm install --frozen-lockfile
if errorlevel 1 (popd & goto fail)
call pnpm build
if errorlevel 1 (popd & goto fail)
popd

echo ^>^>^> [2/5] Checking PyInstaller and slim OpenCV packaging environment...
"%VENV_PY%" -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
  "%VENV_PY%" -m pip install -q pyinstaller==6.16.0
  if errorlevel 1 goto fail
)

set "PACK_PY=%VENV_PY%"
if not "%GRADEDESK_SLIM_OPENCV%"=="1" goto after_slim_opencv

"%VENV_PY%" "%PROJECT_DIR%scripts\prune_win_backend.py" --find-wheel "%PROJECT_DIR%build\wheels" > "%TEMP%\gd_slim_whl.tmp"
if errorlevel 1 goto fail
set "SLIM_WHL="
set /p SLIM_WHL=<"%TEMP%\gd_slim_whl.tmp"
del /f /q "%TEMP%\gd_slim_whl.tmp" >nul 2>&1
if defined SLIM_WHL goto install_slim_opencv

where cmake >nul 2>&1
if errorlevel 1 (
  echo ^>^>^> Note: CMake not found; using stock OpenCV and pruning unreferenced FFmpeg/Haar files.
  goto after_slim_opencv
)
echo ^>^>^> No cached slim OpenCV wheel found; building FFmpeg-free OpenCV wheel...
powershell -NoProfile -ExecutionPolicy Bypass -File "%PROJECT_DIR%scripts\build_slim_opencv.ps1" -PythonExe "%VENV_PY%"
if errorlevel 1 goto fail

"%VENV_PY%" "%PROJECT_DIR%scripts\prune_win_backend.py" --find-wheel "%PROJECT_DIR%build\wheels" > "%TEMP%\gd_slim_whl.tmp"
if errorlevel 1 goto fail
set "SLIM_WHL="
set /p SLIM_WHL=<"%TEMP%\gd_slim_whl.tmp"
del /f /q "%TEMP%\gd_slim_whl.tmp" >nul 2>&1
if not defined SLIM_WHL (
  echo [ERROR] Slim OpenCV build finished but wheel was not found under %PROJECT_DIR%build\wheels
  goto fail
)

:install_slim_opencv
echo ^>^>^> Preparing isolated packaging venv with slim OpenCV: %SLIM_WHL%
set "PACK_VENV=%TEMP%\gradedesk_pack_venv_%RANDOM%_%RANDOM%"
robocopy "%PROJECT_DIR%.venv" "%PACK_VENV%" /E /NFL /NDL /NJH /NJS /NC /NS /NP >nul
if errorlevel 8 goto fail
set "PACK_PY=%PACK_VENV%\Scripts\python.exe"
"%PACK_PY%" -m pip install --quiet --no-deps --force-reinstall "%SLIM_WHL%"
if errorlevel 1 goto fail
"%PACK_PY%" -c "import cv2; assert hasattr(cv2, 'SIFT_create') and hasattr(cv2, 'QRCodeEncoder_create')"
if errorlevel 1 goto fail

:after_slim_opencv
if "%GRADEDESK_BUNDLE_OCR%"=="1" (
  echo Bundling local OCR models ^(GRADEDESK_BUNDLE_OCR=1^)...
  "%PACK_PY%" -m core.ocr_setup --bundled
  if errorlevel 1 goto fail
) else (
  echo Skipping bundled 30 MB OCR models ^(downloaded on demand to %%LOCALAPPDATA%%\GradeDesk\ocr-models^).
)

echo ^>^>^> [3/5] Building standalone Windows Python + Web package ^(dist\GradeDesk\GradeDesk.exe^)...
if exist "%PYI_WORK%" rmdir /s /q "%PYI_WORK%"
if exist "%APP_DIR%" rmdir /s /q "%APP_DIR%"

"%PACK_PY%" -m PyInstaller ^
  --noconfirm --clean --onedir --windowed ^
  --name GradeDesk ^
  --icon "%PROJECT_DIR%assets\logo.png" ^
  --workpath "%PYI_WORK%" ^
  --distpath "%PYI_DIST%" ^
  --specpath "%PYI_WORK%" ^
  --paths "%PROJECT_DIR%." ^
  --exclude-module tkinter ^
  --exclude-module _tkinter ^
  --exclude-module customtkinter ^
  --exclude-module darkdetect ^
  --exclude-module matplotlib ^
  --exclude-module scipy ^
  --exclude-module pypinyin ^
  --exclude-module PIL._avif ^
  --exclude-module PIL.AvifImagePlugin ^
  --exclude-module PIL._imagingtk ^
  --exclude-module PIL.ImageTk ^
  --exclude-module setuptools ^
  --exclude-module pkg_resources ^
  --exclude-module pip ^
  --exclude-module pydoc_data ^
  --exclude-module PyInstaller ^
  --exclude-module torch ^
  --exclude-module paddle ^
  --exclude-module openvino ^
  --hidden-import uvicorn.logging ^
  --hidden-import uvicorn.loops.auto ^
  --hidden-import uvicorn.protocols.http.auto ^
  --hidden-import uvicorn.protocols.websockets.auto ^
  --hidden-import uvicorn.lifespan.on ^
  --hidden-import server.app ^
  --hidden-import server.main ^
  --hidden-import server.session ^
  --hidden-import server.tasks ^
  --hidden-import server.workflow_ops ^
  --hidden-import server.review_print_ops ^
  --hidden-import core.pinyin_lite ^
  --hidden-import core.ocr_setup ^
  --hidden-import core.app_log ^
  --hidden-import core.native_dialog ^
  --hidden-import core.scan_capture ^
  --add-data "%PROJECT_DIR%desktop\dist;desktop\dist" ^
  --add-data "%PROJECT_DIR%LICENSE;." ^
  --add-data "%PROJECT_DIR%subjects;subjects" ^
  --add-data "%PROJECT_DIR%assets;assets" ^
  --collect-submodules core ^
  --collect-all rapidocr ^
  --collect-all onnxruntime ^
  --collect-all websockets ^
  web_launcher.py
if errorlevel 1 goto fail

echo ^>^>^> [4/5] Pruning verified-unused files and running live startup check...
set "PRUNE_FLAGS=--startup-check"
if "%GRADEDESK_BUNDLE_OCR%"=="1" set "PRUNE_FLAGS=--bundle-ocr --startup-check"
"%VENV_PY%" "%PROJECT_DIR%scripts\prune_win_backend.py" "%APP_DIR%" %PRUNE_FLAGS%
if errorlevel 1 goto fail

echo ^>^>^> [5/5] Creating portable Windows distribution archive...
"%VENV_PY%" -c "import pathlib, zipfile; from core.version import APP_VERSION; src=pathlib.Path('dist/GradeDesk'); out=pathlib.Path(f'dist/GradeDesk_{APP_VERSION}_x64.zip'); zf=zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9); [zf.write(p, pathlib.Path('GradeDesk')/p.relative_to(src)) for p in sorted(src.rglob('*')) if p.is_file()]; zf.close(); print(f'Created {out} ({out.stat().st_size/1024/1024:.2f} MB)')"
if errorlevel 1 goto fail

if defined PACK_VENV if exist "%PACK_VENV%" rmdir /s /q "%PACK_VENV%"
echo Build complete! Output under dist\
exit /b 0

:fail
if defined PACK_VENV if exist "%PACK_VENV%" rmdir /s /q "%PACK_VENV%"
echo Build failed. Please inspect the error output above.
exit /b 1
