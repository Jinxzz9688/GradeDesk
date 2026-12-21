#!/usr/bin/env bash
set -euo pipefail

# Build a minimal, FFmpeg-free opencv-python-headless wheel for GradeDesk packaging.
# Keeps only the OpenCV modules used by GradeDesk + RapidOCR:
#   core, imgproc, imgcodecs (PNG/JPEG only), calib3d, features2d, flann, objdetect, python3
# Eliminates ~55 MB of FFmpeg/video codecs and ~15-20 MB of unused OpenCV modules.

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV_PY="${1:-$PROJECT_DIR/.venv/bin/python}"
OPENCV_VERSION="${OPENCV_VERSION:-4.11.0}"
WHEEL_VERSION="${WHEEL_VERSION:-4.11.0.86}"
WORK_DIR="$PROJECT_DIR/build/opencv-slim"
SRC_TAR="$WORK_DIR/opencv-${OPENCV_VERSION}.tar.gz"
SRC_DIR="$WORK_DIR/opencv-${OPENCV_VERSION}"
BUILD_DIR="$WORK_DIR/cmake-build"
STAGE_DIR="$WORK_DIR/stage"
WHEEL_DIR="$PROJECT_DIR/build/wheels"
MACOS_TARGET="${MACOS_DEPLOYMENT_TARGET:-12.0}"

if [ ! -x "$VENV_PY" ]; then
  echo "错误：未找到 Python 解释器 $VENV_PY" >&2
  exit 1
fi
for tool in cmake ninja curl; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "错误：缺少构建工具 $tool，请先安装（例如 brew install cmake ninja）。" >&2
    exit 1
  fi
done

PY_TAG="$("$VENV_PY" -c "import sys; print(f'cp{sys.version_info.major}{sys.version_info.minor}')")"
ARCH="$(uname -m)"
if [ "$(uname -s)" = "Darwin" ]; then
  PLAT_TAG="macosx_${MACOS_TARGET/./_}_${ARCH}"
else
  PLAT_TAG="linux_${ARCH}"
fi
WHEEL_PATH="$WHEEL_DIR/opencv_python_headless-${WHEEL_VERSION}-${PY_TAG}-${PY_TAG}-${PLAT_TAG}.whl"

if [ "${FORCE_REBUILD:-0}" != "1" ] && [ -f "$WHEEL_PATH" ]; then
  echo "已存在精简版 OpenCV wheel：$WHEEL_PATH"
  ls -lh "$WHEEL_PATH"
  exit 0
fi

mkdir -p "$WORK_DIR" "$WHEEL_DIR"

if [ ! -f "$SRC_TAR" ]; then
  echo ">>> [1/4] 下载 OpenCV ${OPENCV_VERSION} 官方源码..."
  curl -fL --retry 3 "https://github.com/opencv/opencv/archive/refs/tags/${OPENCV_VERSION}.tar.gz" -o "$SRC_TAR.part"
  mv "$SRC_TAR.part" "$SRC_TAR"
fi

if [ ! -d "$SRC_DIR" ]; then
  echo ">>> [2/4] 解压源码..."
  tar -xzf "$SRC_TAR" -C "$WORK_DIR"
fi

PY_INC="$("$VENV_PY" -c "import sysconfig; print(sysconfig.get_path('include'))")"
PY_LIB="$("$VENV_PY" -c "import sysconfig, pathlib; d=sysconfig.get_config_var('LIBDIR') or ''; l=sysconfig.get_config_var('LDLIBRARY') or ''; p=pathlib.Path(d)/l; print(p if p.is_file() else '')")"
NP_INC="$("$VENV_PY" -c "import numpy; print(numpy.get_include())")"
JOBS="$(sysctl -n hw.ncpu 2>/dev/null || nproc 2>/dev/null || echo 4)"

echo ">>> [3/4] CMake 配置并编译精简 OpenCV (jobs=${JOBS})..."
if [ "${CLEAN_BUILD:-0}" = "1" ]; then
  rm -rf "$BUILD_DIR"
fi
rm -rf "$STAGE_DIR"
mkdir -p "$BUILD_DIR" "$STAGE_DIR"

CMAKE_ARGS=(
  -G Ninja
  -S "$SRC_DIR"
  -B "$BUILD_DIR"
  -DCMAKE_BUILD_TYPE=Release
  "-DCMAKE_C_FLAGS_RELEASE=-Os -DNDEBUG"
  "-DCMAKE_CXX_FLAGS_RELEASE=-Os -DNDEBUG"
  -DBUILD_SHARED_LIBS=OFF
  -DBUILD_LIST=core,imgproc,imgcodecs,calib3d,features2d,flann,objdetect,python_bindings_generator,python3
  -DBUILD_TESTS=OFF
  -DBUILD_PERF_TESTS=OFF
  -DBUILD_EXAMPLES=OFF
  -DBUILD_DOCS=OFF
  -DBUILD_JAVA=OFF
  -DBUILD_opencv_apps=OFF
  -DBUILD_opencv_python2=OFF
  -DBUILD_opencv_python3=ON
  -DBUILD_ZLIB=ON
  -DBUILD_PNG=ON
  -DBUILD_JPEG=ON
  -DWITH_PNG=ON
  -DWITH_JPEG=ON
  -DWITH_TIFF=OFF
  -DWITH_WEBP=OFF
  -DWITH_OPENEXR=OFF
  -DWITH_JASPER=OFF
  -DWITH_OPENJPEG=OFF
  -DWITH_IMGCODEC_HDR=OFF
  -DWITH_IMGCODEC_SUNRASTER=OFF
  -DWITH_IMGCODEC_PXM=OFF
  -DWITH_IMGCODEC_PFM=OFF
  -DWITH_FFMPEG=OFF
  -DWITH_AVFOUNDATION=OFF
  -DWITH_GSTREAMER=OFF
  -DWITH_V4L=OFF
  -DWITH_1394=OFF
  -DWITH_QT=OFF
  -DWITH_GTK=OFF
  -DWITH_VTK=OFF
  -DWITH_EIGEN=OFF
  -DWITH_IPP=OFF
  -DWITH_TBB=OFF
  -DWITH_OPENCL=OFF
  -DWITH_OPENCLAMDFFT=OFF
  -DWITH_OPENCLAMDBLAS=OFF
  -DWITH_VA=OFF
  -DWITH_VA_INTEL=OFF
  -DWITH_PROTOBUF=OFF
  -DWITH_QUIRC=OFF
  -DWITH_FLATBUFFERS=OFF
  -DWITH_OBSENSOR=OFF
  -DWITH_ADE=OFF
  -DWITH_LAPACK=OFF
  -DOPENCV_ENABLE_NONFREE=OFF
  -DOPENCV_GENERATE_PKGCONFIG=OFF
  -DCV_TRACE=OFF
  -DCMAKE_INTERPROCEDURAL_OPTIMIZATION=OFF
  "-DPYTHON3_EXECUTABLE=$VENV_PY"
  "-DPYTHON3_INCLUDE_DIR=$PY_INC"
  "-DPYTHON3_NUMPY_INCLUDE_DIRS=$NP_INC"
  "-DOPENCV_PYTHON3_INSTALL_PATH=$STAGE_DIR"
)

if [ -n "$PY_LIB" ]; then
  CMAKE_ARGS+=("-DPYTHON3_LIBRARY=$PY_LIB")
fi

if [ "$(uname -s)" = "Darwin" ]; then
  CMAKE_ARGS+=(
    "-DCMAKE_OSX_DEPLOYMENT_TARGET=$MACOS_TARGET"
    "-DCMAKE_OSX_ARCHITECTURES=$ARCH"
    "-DCMAKE_IGNORE_PREFIX_PATH=/opt/homebrew;/usr/local"
    "-DCMAKE_MODULE_LINKER_FLAGS=-Wl,-dead_strip -undefined dynamic_lookup"
    "-DCMAKE_SHARED_LINKER_FLAGS=-Wl,-dead_strip -undefined dynamic_lookup"
  )
fi

cmake "${CMAKE_ARGS[@]}"
cmake --build "$BUILD_DIR" --target opencv_python3 -j "$JOBS"
cmake --install "$BUILD_DIR" --component python

echo ">>> [4/4] 剥离符号、校验外部依赖并封装 wheel..."
if [ "$(uname -s)" = "Darwin" ]; then
  find "$STAGE_DIR/cv2" -name '*.so' -exec strip -x {} +
  # Verify no non-system dynamic libraries (e.g. Homebrew) leaked into cv2.so
  while IFS= read -r sofile; do
    echo "--- otool -L $sofile ---"
    otool -L "$sofile"
    if otool -L "$sofile" | tail -n +2 | grep -Ev '^\s+(/usr/lib/|/System/Library/|@)' >/dev/null; then
      echo "错误：$sofile 链接了非系统动态库！" >&2
      exit 1
    fi
  done < <(find "$STAGE_DIR/cv2" -name '*.so')
fi

# Normalize cv2 layout to match official portable opencv-python-headless wheel (no hardcoded build paths)
for sofile in "$STAGE_DIR"/cv2/python-*/cv2*.so; do
  [ -f "$sofile" ] && mv "$sofile" "$STAGE_DIR/cv2/"
done
rm -rf "$STAGE_DIR"/cv2/python-* "$STAGE_DIR"/cv2/config-*.py "$STAGE_DIR"/cv2/load_config_py2.py
cat > "$STAGE_DIR/cv2/config.py" <<'PY'
BINARIES_PATHS = [
    LOADER_DIR
] + BINARIES_PATHS
PY
cat > "$STAGE_DIR/cv2/config-3.py" <<'PY'
PYTHON_EXTENSIONS_PATHS = [
    LOADER_DIR
] + PYTHON_EXTENSIONS_PATHS
PY
cat > "$STAGE_DIR/cv2/version.py" <<PY
opencv_version = "${WHEEL_VERSION}"
contrib = False
headless = True
rolling = False
ci_build = False
PY

# Remove stub/typing clutter and empty stub directories not needed at runtime
find "$STAGE_DIR/cv2" -name '*.pyi' -delete 2>/dev/null || true
find "$STAGE_DIR/cv2" -type d -empty -delete 2>/dev/null || true

"$VENV_PY" - "$STAGE_DIR" "$WHEEL_PATH" "$WHEEL_VERSION" "$PY_TAG" "$PLAT_TAG" <<'PY'
import base64
import hashlib
import os
import sys
import zipfile
from pathlib import Path

stage = Path(sys.argv[1])
wheel_path = Path(sys.argv[2])
version = sys.argv[3]
py_tag = sys.argv[4]
plat_tag = sys.argv[5]
dist_info = f'opencv_python_headless-{version}.dist-info'

metadata = f"""Metadata-Version: 2.1
Name: opencv-python-headless
Version: {version}
Summary: Slim FFmpeg-free headless OpenCV build for GradeDesk
License: Apache-2.0
Requires-Dist: numpy>=1.26.0
"""

wheel_meta = f"""Wheel-Version: 1.0
Generator: gradedesk-slim-opencv
Root-Is-Purelib: false
Tag: {py_tag}-{py_tag}-{plat_tag}
"""

records = []

def add_bytes(zf: zipfile.ZipFile, arcname: str, data: bytes, mode: int = 0o644):
    zi = zipfile.ZipInfo(arcname)
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.external_attr = (mode & 0xFFFF) << 16
    zf.writestr(zi, data)
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode('ascii')
    records.append(f'{arcname},sha256={digest},{len(data)}')

tmp_wheel = wheel_path.with_suffix('.whl.tmp')
with zipfile.ZipFile(tmp_wheel, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
    cv2_dir = stage / 'cv2'
    assert cv2_dir.is_dir(), f'cv2 directory missing in {stage}'
    for path in sorted(cv2_dir.rglob('*')):
        if path.is_dir() or '__pycache__' in path.parts:
            continue
        arcname = path.relative_to(stage).as_posix()
        mode = os.stat(path).st_mode & 0o777
        add_bytes(zf, arcname, path.read_bytes(), mode=mode)
    add_bytes(zf, f'{dist_info}/METADATA', metadata.encode('utf-8'))
    add_bytes(zf, f'{dist_info}/WHEEL', wheel_meta.encode('utf-8'))
    add_bytes(zf, f'{dist_info}/top_level.txt', b'cv2\n')
    records.append(f'{dist_info}/RECORD,,')
    zf.writestr(f'{dist_info}/RECORD', ('\n'.join(records) + '\n').encode('utf-8'))

tmp_wheel.replace(wheel_path)
print(f'Built slim wheel: {wheel_path} ({wheel_path.stat().st_size / 1024 / 1024:.2f} MB)')
PY

du -sh "$STAGE_DIR/cv2"
ls -lh "$WHEEL_PATH"
