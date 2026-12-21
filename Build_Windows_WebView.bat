@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller pywebview==6.2.1 || exit /b 1
pushd desktop
call npm ci --ignore-scripts || exit /b 1
call npm run build || exit /b 1
popd
if not exist dist mkdir dist
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --onefile --icon assets/logo.png --name GradeDesk --collect-all websockets --collect-all rapidocr --collect-all onnxruntime --collect-all pypinyin --collect-all customtkinter --add-data "使用说明.txt;." --add-data "先读这里.md;." --add-data "assets;assets" --add-data "LICENSE;." --collect-all webview --collect-all pythonnet --collect-all clr_loader --hidden-import clr --collect-submodules uvicorn --add-data "desktop/dist;desktop/dist" --add-data "subjects;subjects" desktop_host.py || exit /b 1
"dist\GradeDesk.exe" --startup-check || exit /b 1
