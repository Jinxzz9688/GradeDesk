#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_PY="$PROJECT_DIR/.venv/bin/python"
DESKTOP_DIR="$PROJECT_DIR/desktop"
PYI_WORK="$PROJECT_DIR/build/pyi-web"
PYI_DIST="$PROJECT_DIR/dist"
APP_BUNDLE="$PYI_DIST/GradeDesk.app"
LOGO_PNG="$PROJECT_DIR/assets/logo.png"

BUNDLE_OCR="${GRADEDESK_BUNDLE_OCR:-0}"
USE_SLIM_OPENCV="${GRADEDESK_SLIM_OPENCV:-1}"
MAKE_DMG=1

TMP_CLEANUP=()
cleanup_tmp() {
  for p in "${TMP_CLEANUP[@]:-}"; do
    [ -n "$p" ] && rm -rf "$p" 2>/dev/null || true
  done
}
trap cleanup_tmp EXIT

for arg in "$@"; do
  case "$arg" in
    --bundle-ocr) BUNDLE_OCR=1 ;;
    --stock-opencv) USE_SLIM_OPENCV=0 ;;
    --app-only) MAKE_DMG=0 ;;
    *)
      echo "未知参数：$arg（支持 --bundle-ocr / --stock-opencv / --app-only）" >&2
      exit 1
      ;;
  esac
done

if [ ! -x "$VENV_PY" ]; then
  echo "错误：未找到 $VENV_PY，请先创建 Python 3.12 虚拟环境并安装 requirements.txt。" >&2
  exit 1
fi

build_icns() {
  local out_icns="$1"
  local tmp_dir
  tmp_dir="$(mktemp -d "${TMPDIR:-/tmp}/gradedesk_icon.XXXXXX")"
  TMP_CLEANUP+=("$tmp_dir")
  local iconset="$tmp_dir/AppIcon.iconset"
  mkdir -p "$iconset"
  if [ -f "$LOGO_PNG" ] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
    for sz in 16 32 128 256 512; do
      sips -z "$sz" "$sz" "$LOGO_PNG" --out "$iconset/icon_${sz}x${sz}.png" >/dev/null
      local sz2=$((sz * 2))
      sips -z "$sz2" "$sz2" "$LOGO_PNG" --out "$iconset/icon_${sz}x${sz}@2x.png" >/dev/null
    done
    iconutil -c icns "$iconset" -o "$out_icns"
  fi
}

echo ">>> [1/5] 构建 Web 面板静态资源 (desktop/dist)..."
(
  cd "$DESKTOP_DIR"
  if [ ! -d node_modules ]; then
    pnpm install --frozen-lockfile
  fi
  pnpm build
)

echo ">>> [2/5] 检查 PyInstaller 与精简 OpenCV 打包环境..."
if ! "$VENV_PY" -c "import PyInstaller" >/dev/null 2>&1; then
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$VENV_PY" pyinstaller==6.16.0
  else
    "$VENV_PY" -m pip install pyinstaller==6.16.0
  fi
fi

PACK_PY="$VENV_PY"
if [ "$USE_SLIM_OPENCV" = "1" ]; then
  PY_TAG="$("$VENV_PY" -c "import sys; print(f'cp{sys.version_info.major}{sys.version_info.minor}')")"
  SLIM_WHL="$(ls -t "$PROJECT_DIR"/build/wheels/opencv_python_headless-*-"${PY_TAG}"-*.whl 2>/dev/null | head -n 1 || true)"
  if [ -z "$SLIM_WHL" ] && command -v cmake >/dev/null 2>&1 && command -v ninja >/dev/null 2>&1; then
    echo ">>> 未发现缓存的精简版 OpenCV wheel，开始编译无 FFmpeg 精简版..."
    bash "$PROJECT_DIR/scripts/build_slim_opencv.sh" "$VENV_PY"
    SLIM_WHL="$(ls -t "$PROJECT_DIR"/build/wheels/opencv_python_headless-*-"${PY_TAG}"-*.whl 2>/dev/null | head -n 1 || true)"
  fi
  if [ -n "$SLIM_WHL" ] && [ -f "$SLIM_WHL" ]; then
    echo ">>> 准备隔离打包虚拟环境并安装精简 OpenCV：$(basename "$SLIM_WHL")"
    PACK_VENV="$(mktemp -d "${TMPDIR:-/tmp}/gradedesk_pack_venv.XXXXXX")/venv"
    TMP_CLEANUP+=("$(dirname "$PACK_VENV")")
    if ! cp -cR "$PROJECT_DIR/.venv" "$PACK_VENV" 2>/dev/null; then
      cp -a "$PROJECT_DIR/.venv" "$PACK_VENV"
    fi
    PACK_PY="$PACK_VENV/bin/python"
    "$PACK_PY" -m pip install --quiet --no-deps --force-reinstall "$SLIM_WHL"
    "$PACK_PY" -c "import cv2; assert hasattr(cv2, 'SIFT_create') and hasattr(cv2, 'QRCodeEncoder_create')"
  else
    echo ">>> 提示：未启用精简 OpenCV（缺少 cmake/ninja 或 wheel），回退使用 .venv 原版 OpenCV。"
  fi
fi

if [ "$BUNDLE_OCR" = "1" ]; then
  echo ">>> 预下载内置 OCR 模型（--bundle-ocr）..."
  "$PACK_PY" -m core.ocr_setup --bundled
else
  echo ">>> 默认不内置 30 MB OCR 模型（首次使用离线 OCR 时自动下载到用户缓存目录）。"
fi

echo ">>> [3/5] 使用 PyInstaller 构建纯 Python + Web 独立 macOS 应用 (dist/GradeDesk.app)..."
rm -rf "$PYI_WORK" "$APP_BUNDLE" "$PYI_DIST/GradeDesk"
mkdir -p "$PYI_DIST"

ICON_TMP="$(mktemp -d "${TMPDIR:-/tmp}/gradedesk_icns.XXXXXX")/AppIcon.icns"
TMP_CLEANUP+=("$(dirname "$ICON_TMP")")
build_icns "$ICON_TMP"
ICON_ARG=()
if [ -f "$ICON_TMP" ]; then
  ICON_ARG=(--icon "$ICON_TMP")
fi

(
  cd "$PROJECT_DIR"
  "$PACK_PY" -m PyInstaller \
    --noconfirm --clean --onedir --windowed \
    --name GradeDesk \
    --osx-bundle-identifier com.gradedesk.app \
    "${ICON_ARG[@]}" \
    --workpath "$PYI_WORK" \
    --distpath "$PYI_DIST" \
    --specpath "$PYI_WORK" \
    --paths "$PROJECT_DIR" \
    --exclude-module tkinter \
    --exclude-module _tkinter \
    --exclude-module customtkinter \
    --exclude-module darkdetect \
    --exclude-module matplotlib \
    --exclude-module scipy \
    --exclude-module pypinyin \
    --exclude-module PIL._avif \
    --exclude-module PIL.AvifImagePlugin \
    --exclude-module PIL._imagingtk \
    --exclude-module PIL.ImageTk \
    --exclude-module setuptools \
    --exclude-module pkg_resources \
    --exclude-module pip \
    --exclude-module pydoc_data \
    --exclude-module PyInstaller \
    --exclude-module torch \
    --exclude-module paddle \
    --exclude-module openvino \
    --hidden-import uvicorn.logging \
    --hidden-import uvicorn.loops.auto \
    --hidden-import uvicorn.protocols.http.auto \
    --hidden-import uvicorn.protocols.websockets.auto \
    --hidden-import uvicorn.lifespan.on \
    --hidden-import server.app \
    --hidden-import server.main \
    --hidden-import server.session \
    --hidden-import server.tasks \
    --hidden-import server.workflow_ops \
    --hidden-import server.review_print_ops \
    --hidden-import core.pinyin_lite \
    --hidden-import core.ocr_setup \
    --hidden-import core.app_log \
    --hidden-import core.native_dialog \
    --hidden-import core.scan_capture \
    --add-data "$PROJECT_DIR/desktop/dist:desktop/dist" \
    --add-data "$PROJECT_DIR/LICENSE:." \
    --add-data "$PROJECT_DIR/subjects:subjects" \
    --add-data "$PROJECT_DIR/assets:assets" \
    --collect-submodules core \
    --collect-all rapidocr \
    --collect-all onnxruntime \
    --collect-all websockets \
    web_launcher.py
)

# PyInstaller --windowed --onedir also creates a non-bundle dist/GradeDesk directory; remove it.
rm -rf "$PYI_DIST/GradeDesk"

# Stage, prune, strip, sign, self-test, and package DMG in TMPDIR so iCloud Desktop
# FileProvider never injects extended attributes during codesign.
STAGE_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/gradedesk_stage.XXXXXX")"
TMP_CLEANUP+=("$STAGE_ROOT")
STAGE_APP="$STAGE_ROOT/GradeDesk.app"
ditto --norsrc "$APP_BUNDLE" "$STAGE_APP"

echo ">>> [4/5] 裁剪冗余文件、剥离符号、签名并执行自检..."
for BASE_DIR in "$STAGE_APP/Contents/Frameworks" "$STAGE_APP/Contents/Resources"; do
  [ -d "$BASE_DIR" ] || continue
  if [ "$BUNDLE_OCR" != "1" ]; then
    rm -rf "$BASE_DIR/rapidocr/models"
  fi
  rm -rf \
    "$BASE_DIR/onnxruntime/transformers" \
    "$BASE_DIR/onnxruntime/quantization" \
    "$BASE_DIR/onnxruntime/tools" \
    "$BASE_DIR/onnxruntime/datasets" \
    "$BASE_DIR/onnxruntime/backend" \
    "$BASE_DIR/onnxruntime/ThirdPartyNotices.txt" \
    "$BASE_DIR/onnxruntime/Privacy.md"

  ORT_PYBIND="$BASE_DIR/onnxruntime/capi/onnxruntime_pybind11_state.so"
  if [ -f "$ORT_PYBIND" ] && ! otool -L "$ORT_PYBIND" | grep -q "libonnxruntime"; then
    rm -f "$BASE_DIR"/onnxruntime/capi/libonnxruntime*.dylib
    rm -f "$BASE_DIR"/libonnxruntime*.dylib
  fi
  if ! ls "$BASE_DIR"/PIL/_avif*.so >/dev/null 2>&1; then
    rm -f "$BASE_DIR"/PIL/.dylibs/libavif*.dylib
    rm -f "$BASE_DIR"/libavif*.dylib
  fi
  find "$BASE_DIR" -name '*.pyi' -delete 2>/dev/null || true
done

# Remove any dangling symlinks left after pruning
find "$STAGE_APP" -type l ! -exec test -e {} \; -delete 2>/dev/null || true

# Strip local symbols from Mach-O shared libraries before signing
while IFS= read -r binfile; do
  chmod u+w "$binfile" 2>/dev/null || true
  strip -x "$binfile" 2>/dev/null || true
done < <(find "$STAGE_APP/Contents/Frameworks" -type f \( -name '*.so' -o -name '*.dylib' \) 2>/dev/null || true)

find "$STAGE_APP" -name '.DS_Store' -delete 2>/dev/null || true
xattr -cr "$STAGE_APP" 2>/dev/null || true
codesign --force --deep --sign - "$STAGE_APP"
codesign --verify --deep --strict "$STAGE_APP"

echo ">>> 瘦身后 .app 体积：$(du -sh "$STAGE_APP" | awk '{print $1}')"
"$STAGE_APP/Contents/MacOS/GradeDesk" --startup-check

rm -rf "$APP_BUNDLE"
ditto --norsrc "$STAGE_APP" "$APP_BUNDLE"

if [ "$MAKE_DMG" = "1" ]; then
  echo ">>> [5/5] 压制 ULMO (LZMA) DMG 安装镜像..."
  ARCH_TAG="$(uname -m)"
  [ "$ARCH_TAG" = "arm64" ] && ARCH_TAG="aarch64"
  APP_VERSION="$("$VENV_PY" -c "from core.version import APP_VERSION; print(APP_VERSION)")"
  DMG_OUT="$PYI_DIST/GradeDesk_${APP_VERSION}_${ARCH_TAG}.dmg"
  STAGE_DMG="$STAGE_ROOT/dmg"
  mkdir -p "$STAGE_DMG"
  ditto --norsrc "$STAGE_APP" "$STAGE_DMG/GradeDesk.app"
  ln -s /Applications "$STAGE_DMG/Applications"
  rm -f "$DMG_OUT"
  hdiutil create -volname "GradeDesk" -srcfolder "$STAGE_DMG" -ov -format ULMO "$DMG_OUT"
  hdiutil verify "$DMG_OUT"
fi

echo ">>> 构建完成："
du -sh "$APP_BUNDLE" 2>/dev/null || true
ls -lh "$PYI_DIST"/*.dmg 2>/dev/null || true
