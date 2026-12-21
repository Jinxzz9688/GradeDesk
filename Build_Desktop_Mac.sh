#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_PY="$PROJECT_DIR/.venv/bin/python"
DESKTOP_DIR="$PROJECT_DIR/desktop"
RES_BACKEND_DIR="$DESKTOP_DIR/src-tauri/resources/backend"
PYI_WORK="$PROJECT_DIR/build/pyi-backend"
PYI_DIST="$PROJECT_DIR/build/pyi-dist"

if [ "${1:-}" = "--fast" ]; then
  echo ">>> 快速模式：构建轻量本地 Tauri .app（复用本机 .venv）..."
  (cd "$DESKTOP_DIR" && pnpm tauri build --bundles app)
  echo "完成：$DESKTOP_DIR/src-tauri/target/release/bundle/macos/GradeDesk.app"
  exit 0
fi

if [ ! -x "$VENV_PY" ]; then
  echo "错误：未找到 $VENV_PY，请先创建 Python 3.12 虚拟环境并安装 requirements.txt。" >&2
  exit 1
fi

echo ">>> [1/4] 检查 PyInstaller 与本地 OCR 模型..."
if ! "$VENV_PY" -c "import PyInstaller" >/dev/null 2>&1; then
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$VENV_PY" pyinstaller==6.16.0
  else
    "$VENV_PY" -m pip install pyinstaller==6.16.0
  fi
fi
"$VENV_PY" -m core.ocr_setup

echo ">>> [2/4] 打包精简 Python 后端 sidecar (gradedesk-backend)..."
rm -rf "$PYI_WORK" "$PYI_DIST" "$RES_BACKEND_DIR"
mkdir -p "$DESKTOP_DIR/src-tauri/resources"

(
  cd "$PROJECT_DIR"
  "$VENV_PY" -m PyInstaller \
    --noconfirm --clean --onedir --console \
    --name gradedesk-backend \
    --workpath "$PYI_WORK" \
    --distpath "$PYI_DIST" \
    --specpath "$PYI_WORK" \
    --paths "$PROJECT_DIR" \
    --exclude-module tkinter \
    --exclude-module _tkinter \
    --exclude-module customtkinter \
    --exclude-module matplotlib \
    --exclude-module scipy \
    --hidden-import uvicorn.logging \
    --hidden-import uvicorn.loops.auto \
    --hidden-import uvicorn.protocols.http.auto \
    --hidden-import uvicorn.protocols.websockets.auto \
    --hidden-import uvicorn.lifespan.on \
    --hidden-import server.app \
    --hidden-import server.session \
    --hidden-import server.tasks \
    --hidden-import server.workflow_ops \
    --hidden-import server.review_print_ops \
    --add-data "$PROJECT_DIR/LICENSE:." \
    --add-data "$PROJECT_DIR/subjects:subjects" \
    --add-data "$PROJECT_DIR/assets:assets" \
    --collect-submodules core \
    --collect-all rapidocr \
    --collect-all onnxruntime \
    --collect-all pypinyin \
    --collect-all websockets \
    server/main.py
)

mv "$PYI_DIST/gradedesk-backend" "$RES_BACKEND_DIR"

echo ">>> [3/4] 验证独立后端 sidecar 握手与 /api/health..."
"$VENV_PY" - "$RES_BACKEND_DIR/gradedesk-backend" <<'PY'
import json, subprocess, sys, time
from urllib import request

exe = sys.argv[1]
proc = subprocess.Popen(
    [exe, "--host", "127.0.0.1", "--port", "0", "--token", "build-smoke-token"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
)
try:
    line = proc.stdout.readline().strip()
    if not line:
        raise RuntimeError("sidecar exited early: " + proc.stderr.read())
    info = json.loads(line)
    assert info.get("ready") and info.get("port", 0) > 0, f"bad handshake: {info}"
    base = f"http://{info['host']}:{info['port']}"
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            with request.urlopen(base + "/api/health", timeout=2) as r:
                if r.status == 200:
                    break
        except OSError:
            time.sleep(0.1)
    else:
        raise RuntimeError("sidecar /api/health timeout")
    req = request.Request(base + "/api/system/info", headers={"Authorization": "Bearer build-smoke-token"})
    with request.urlopen(req, timeout=3) as r:
        data = json.loads(r.read().decode("utf-8"))
        assert len(data.get("steps", [])) == 5, "unexpected system info"
    print(f"Sidecar 自检通过：{base} (platform={data.get('platform')})")
finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
PY

echo ">>> [4/4] 构建独立版 macOS Tauri .app 与 .dmg..."
BUNDLES="${GRADEDESK_MAC_BUNDLES:-app,dmg}"
MACOS_BUNDLE_DIR="$DESKTOP_DIR/src-tauri/target/release/bundle/macos"
DMG_BUNDLE_DIR="$DESKTOP_DIR/src-tauri/target/release/bundle/dmg"
rm -f "$MACOS_BUNDLE_DIR"/rw.*.GradeDesk_*.dmg 2>/dev/null || true

if [[ "$BUNDLES" == *"dmg"* ]]; then
  (
    cd "$DESKTOP_DIR"
    pnpm tauri build --bundles app
  )
  # Preserve PyInstaller framework symlinks and executable bits.
  ditto "$RES_BACKEND_DIR" "$MACOS_BUNDLE_DIR/GradeDesk.app/Contents/Resources/backend"
  codesign --force --deep --sign - "$MACOS_BUNDLE_DIR/GradeDesk.app"
  codesign --verify --deep --strict "$MACOS_BUNDLE_DIR/GradeDesk.app"
  ARCH_TAG="$(uname -m)"
  [ "$ARCH_TAG" = "arm64" ] && ARCH_TAG="aarch64"
  APP_VERSION="$("$VENV_PY" -c "from core.version import APP_VERSION; print(APP_VERSION)")"
  DMG_OUT="$DMG_BUNDLE_DIR/GradeDesk_${APP_VERSION}_${ARCH_TAG}.dmg"
  mkdir -p "$DMG_BUNDLE_DIR"
  STAGE_DMG="$(mktemp -d "${TMPDIR:-/tmp}/gradedesk_dmg.XXXXXX")"
  trap 'rm -rf "$STAGE_DMG"' EXIT
  cp -R "$MACOS_BUNDLE_DIR/GradeDesk.app" "$STAGE_DMG/GradeDesk.app"
  ln -s /Applications "$STAGE_DMG/Applications"
  rm -f "$DMG_OUT"
  hdiutil create -volname "GradeDesk" -srcfolder "$STAGE_DMG" -ov -format UDZO "$DMG_OUT"
  rm -rf "$STAGE_DMG"
  trap - EXIT
else
  (
    cd "$DESKTOP_DIR"
    pnpm tauri build --config src-tauri/tauri.standalone.conf.json --bundles "$BUNDLES"
  )
  if [ -d "$MACOS_BUNDLE_DIR/GradeDesk.app" ]; then
    codesign --force --deep --sign - "$MACOS_BUNDLE_DIR/GradeDesk.app"
    codesign --verify --deep --strict "$MACOS_BUNDLE_DIR/GradeDesk.app"
  fi
fi

echo ">>> 独立版 macOS 分发包构建完成："
ls -lh "$DESKTOP_DIR/src-tauri/target/release/bundle/macos/" 2>/dev/null || true
ls -lh "$DESKTOP_DIR/src-tauri/target/release/bundle/dmg/" 2>/dev/null || true
