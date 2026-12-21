<#
.SYNOPSIS
Build a minimal, FFmpeg-free opencv-python-headless wheel on Windows (x64) for GradeDesk packaging.

.DESCRIPTION
Compiles OpenCV 4.11.0 statically with only the modules required by GradeDesk + RapidOCR:
  core, imgproc, imgcodecs (PNG/JPEG only), calib3d, features2d, flann, objdetect, python3
Eliminates ~27 MB of FFmpeg DLLs, ~9 MB of Haar cascades, and ~60 MB of unused OpenCV modules,
shrinking cv2 from ~108 MB uncompressed down to ~9-12 MB.
#>
[CmdletBinding()]
param(
    [string]$PythonExe = "",
    [string]$OpenCVVersion = "4.11.0",
    [string]$WheelVersion = "4.11.0.86",
    [switch]$ForceRebuild,
    [switch]$CleanBuild
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
Set-StrictMode -Version Latest

function To-CMakePath([string]$PathValue) {
    if ([string]::IsNullOrWhiteSpace($PathValue)) { return "" }
    return $PathValue.Replace('\', '/')
}

$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    $PythonExe = Join-Path $ProjectDir ".venv\Scripts\python.exe"
}
if (-not (Test-Path $PythonExe)) {
    throw "Python interpreter not found: $PythonExe"
}
if (-not (Get-Command cmake -ErrorAction SilentlyContinue)) {
    throw "CMake is required to build slim OpenCV (install via Visual Studio / winget install Kitware.CMake)."
}

$PyInfoCode = @'
import json, pathlib, sys, sysconfig, numpy
ver = f"{sys.version_info.major}{sys.version_info.minor}"
base = pathlib.Path(sys.base_prefix)
lib = base / "libs" / f"python{ver}.lib"
print(json.dumps({
    "py_tag": f"cp{ver}",
    "include": sysconfig.get_path("include"),
    "library": str(lib) if lib.is_file() else "",
    "numpy_include": numpy.get_include(),
}))
'@
$PyInfoJson = $PyInfoCode | & $PythonExe -
if ($LASTEXITCODE -ne 0) { throw "Failed to query Python build metadata ($LASTEXITCODE)" }
$PyInfo = $PyInfoJson | ConvertFrom-Json
$PyTag = $PyInfo.py_tag
$PlatTag = "win_amd64"

$WorkDir = Join-Path $ProjectDir "build\opencv-slim-win"
$SrcArchive = Join-Path $WorkDir "opencv-$OpenCVVersion.tar.gz"
$SrcDir = Join-Path $WorkDir "opencv-$OpenCVVersion"
$BuildDir = Join-Path $WorkDir "cmake-build"
$StageDir = Join-Path $WorkDir "stage"
$WheelDir = Join-Path $ProjectDir "build\wheels"
$WheelPath = Join-Path $WheelDir "opencv_python_headless-$WheelVersion-$PyTag-$PyTag-$PlatTag.whl"

if (-not $ForceRebuild -and (Test-Path $WheelPath)) {
    Write-Host "Slim OpenCV wheel already exists: $WheelPath"
    Get-Item $WheelPath | Select-Object Name, Length
    exit 0
}

New-Item -ItemType Directory -Force -Path $WorkDir, $WheelDir | Out-Null

if (-not (Test-Path $SrcArchive)) {
    Write-Host ">>> [1/4] Downloading OpenCV $OpenCVVersion source archive..."
    $TmpArchive = "$SrcArchive.part"
    $Url = "https://github.com/opencv/opencv/archive/refs/tags/$OpenCVVersion.tar.gz"
    if (Get-Command curl.exe -ErrorAction SilentlyContinue) {
        & curl.exe -fL --retry 3 --silent --show-error $Url -o $TmpArchive
        if ($LASTEXITCODE -ne 0) { throw "curl.exe download failed ($LASTEXITCODE)" }
    } else {
        Invoke-WebRequest -Uri $Url -OutFile $TmpArchive -UseBasicParsing
    }
    Move-Item -Force $TmpArchive $SrcArchive
}

if (-not (Test-Path $SrcDir)) {
    Write-Host ">>> [2/4] Extracting OpenCV source..."
    if (Get-Command tar.exe -ErrorAction SilentlyContinue) {
        & tar.exe -xzf $SrcArchive -C $WorkDir
        if ($LASTEXITCODE -ne 0) { throw "tar.exe extract failed ($LASTEXITCODE)" }
    } else {
        & $PythonExe -c "import tarfile, sys; tarfile.open(sys.argv[1], 'r:gz').extractall(sys.argv[2])" $SrcArchive $WorkDir
        if ($LASTEXITCODE -ne 0) { throw "Python tarfile extract failed ($LASTEXITCODE)" }
    }
}

if ($CleanBuild -and (Test-Path $BuildDir)) {
    Remove-Item -Recurse -Force $BuildDir
}
if (Test-Path $StageDir) {
    Remove-Item -Recurse -Force $StageDir
}
New-Item -ItemType Directory -Force -Path $BuildDir, $StageDir | Out-Null

$Jobs = [Math]::Max(2, [Environment]::ProcessorCount)
Write-Host ">>> [3/4] Configuring and building slim OpenCV (jobs=$Jobs)..."

$UseNinja = [bool]((Get-Command ninja -ErrorAction SilentlyContinue) -and (Get-Command cl -ErrorAction SilentlyContinue))
$GeneratorArgs = @()
if ($UseNinja) {
    $GeneratorArgs = @("-G", "Ninja")
} else {
    $GeneratorArgs = @("-A", "x64")
}

$CmakeArgs = @(
    "-S", (To-CMakePath $SrcDir),
    "-B", (To-CMakePath $BuildDir),
    "-DCMAKE_BUILD_TYPE=Release",
    "-DCMAKE_C_FLAGS_RELEASE=/O1 /Ob2 /DNDEBUG /MD /Gy /MP",
    "-DCMAKE_CXX_FLAGS_RELEASE=/O1 /Ob2 /DNDEBUG /MD /Gy /EHsc /MP",
    "-DCMAKE_MODULE_LINKER_FLAGS_RELEASE=/OPT:REF /OPT:ICF",
    "-DCMAKE_SHARED_LINKER_FLAGS_RELEASE=/OPT:REF /OPT:ICF",
    "-DBUILD_SHARED_LIBS=OFF",
    "-DBUILD_LIST=core,imgproc,imgcodecs,calib3d,features2d,flann,objdetect,python_bindings_generator,python3",
    "-DBUILD_TESTS=OFF",
    "-DBUILD_PERF_TESTS=OFF",
    "-DBUILD_EXAMPLES=OFF",
    "-DBUILD_DOCS=OFF",
    "-DBUILD_JAVA=OFF",
    "-DBUILD_opencv_apps=OFF",
    "-DBUILD_opencv_python2=OFF",
    "-DBUILD_opencv_python3=ON",
    "-DBUILD_ZLIB=ON",
    "-DBUILD_PNG=ON",
    "-DBUILD_JPEG=ON",
    "-DWITH_PNG=ON",
    "-DWITH_JPEG=ON",
    "-DWITH_TIFF=OFF",
    "-DWITH_WEBP=OFF",
    "-DWITH_OPENEXR=OFF",
    "-DWITH_JASPER=OFF",
    "-DWITH_OPENJPEG=OFF",
    "-DWITH_IMGCODEC_HDR=OFF",
    "-DWITH_IMGCODEC_SUNRASTER=OFF",
    "-DWITH_IMGCODEC_PXM=OFF",
    "-DWITH_IMGCODEC_PFM=OFF",
    "-DWITH_FFMPEG=OFF",
    "-DWITH_MSMF=OFF",
    "-DWITH_MSMF_DXVA=OFF",
    "-DWITH_DSHOW=OFF",
    "-DWITH_GSTREAMER=OFF",
    "-DWITH_WIN32UI=OFF",
    "-DWITH_QT=OFF",
    "-DWITH_VTK=OFF",
    "-DWITH_EIGEN=OFF",
    "-DWITH_IPP=OFF",
    "-DWITH_TBB=OFF",
    "-DWITH_OPENCL=OFF",
    "-DWITH_OPENCLAMDFFT=OFF",
    "-DWITH_OPENCLAMDBLAS=OFF",
    "-DWITH_PROTOBUF=OFF",
    "-DWITH_QUIRC=OFF",
    "-DWITH_FLATBUFFERS=OFF",
    "-DWITH_OBSENSOR=OFF",
    "-DWITH_ADE=OFF",
    "-DWITH_LAPACK=OFF",
    "-DOPENCV_ENABLE_NONFREE=OFF",
    "-DOPENCV_GENERATE_PKGCONFIG=OFF",
    "-DCV_TRACE=OFF",
    "-DPYTHON3_LIMITED_API=OFF",
    "-DPYTHON3_EXECUTABLE=$(To-CMakePath $PythonExe)",
    "-DPYTHON3_INCLUDE_DIR=$(To-CMakePath $PyInfo.include)",
    "-DPYTHON3_NUMPY_INCLUDE_DIRS=$(To-CMakePath $PyInfo.numpy_include)",
    "-DOPENCV_PYTHON3_INSTALL_PATH=$(To-CMakePath $StageDir)"
)
if (-not [string]::IsNullOrWhiteSpace($PyInfo.library)) {
    $CmakeArgs += "-DPYTHON3_LIBRARY=$(To-CMakePath $PyInfo.library)"
}

& cmake @GeneratorArgs @CmakeArgs
if ($LASTEXITCODE -ne 0) { throw "CMake configure failed ($LASTEXITCODE)" }

& cmake --build $BuildDir --config Release --target opencv_python3 --parallel $Jobs
if ($LASTEXITCODE -ne 0) { throw "CMake build failed ($LASTEXITCODE)" }

& cmake --install $BuildDir --config Release --component python
if ($LASTEXITCODE -ne 0) { throw "CMake install failed ($LASTEXITCODE)" }

Write-Host ">>> [4/4] Normalizing portable cv2 layout, checking PE imports, and packaging wheel..."
$PackScript = @'
import base64
import hashlib
import shutil
import sys
import zipfile
from pathlib import Path

stage = Path(sys.argv[1])
wheel_path = Path(sys.argv[2])
version = sys.argv[3]
py_tag = sys.argv[4]
plat_tag = sys.argv[5]
cv2_dir = stage / 'cv2'
assert cv2_dir.is_dir(), f'cv2 directory missing in {stage}'

# Move cv2*.pyd from nested python-3.x (or multi-config Release) subdir to cv2/ root
for pyd in list(cv2_dir.rglob('cv2*.pyd')):
    if pyd.parent != cv2_dir:
        shutil.move(str(pyd), str(cv2_dir / pyd.name))
for sub in list(cv2_dir.glob('python-*')):
    shutil.rmtree(sub, ignore_errors=True)
for cfg in list(cv2_dir.glob('config-*.py')):
    cfg.unlink(missing_ok=True)
(cv2_dir / 'load_config_py2.py').unlink(missing_ok=True)
shutil.rmtree(cv2_dir / 'data', ignore_errors=True)

(cv2_dir / 'config.py').write_text('BINARIES_PATHS = [\n    LOADER_DIR\n] + BINARIES_PATHS\n', encoding='utf-8')
(cv2_dir / 'config-3.py').write_text('PYTHON_EXTENSIONS_PATHS = [\n    LOADER_DIR\n] + PYTHON_EXTENSIONS_PATHS\n', encoding='utf-8')
(cv2_dir / 'version.py').write_text(
    f'opencv_version = "{version}"\ncontrib = False\nheadless = True\nrolling = False\nci_build = False\n',
    encoding='utf-8',
)

# Remove .pyi stubs and empty directories
for stub in cv2_dir.rglob('*.pyi'):
    stub.unlink(missing_ok=True)
for d in sorted((p for p in cv2_dir.rglob('*') if p.is_dir()), reverse=True):
    try:
        d.rmdir()
    except OSError:
        pass

pyds = list(cv2_dir.glob('cv2*.pyd'))
assert pyds, f'No cv2*.pyd found in {cv2_dir}'
for pyd in pyds:
    raw = pyd.read_bytes()
    assert b'opencv_videoio_ffmpeg' not in raw.lower(), f'Unexpected FFmpeg reference in {pyd}'
    print(f'Verified {pyd.name}: {len(raw) / 1024 / 1024:.2f} MB')

dist_info = f'opencv_python_headless-{version}.dist-info'
metadata = f'''Metadata-Version: 2.1
Name: opencv-python-headless
Version: {version}
Summary: Slim FFmpeg-free headless OpenCV build for GradeDesk
License: Apache-2.0
Requires-Dist: numpy>=1.26.0
'''
wheel_meta = f'''Wheel-Version: 1.0
Generator: gradedesk-slim-opencv
Root-Is-Purelib: false
Tag: {py_tag}-{py_tag}-{plat_tag}
'''

records = []
def add_bytes(zf, arcname, data):
    zi = zipfile.ZipInfo(arcname)
    zi.compress_type = zipfile.ZIP_DEFLATED
    zf.writestr(zi, data)
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode('ascii')
    records.append(f'{arcname},sha256={digest},{len(data)}')

tmp_wheel = wheel_path.with_suffix('.whl.tmp')
with zipfile.ZipFile(tmp_wheel, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
    for path in sorted(cv2_dir.rglob('*')):
        if path.is_dir() or '__pycache__' in path.parts:
            continue
        add_bytes(zf, path.relative_to(stage).as_posix(), path.read_bytes())
    add_bytes(zf, f'{dist_info}/METADATA', metadata.encode('utf-8'))
    add_bytes(zf, f'{dist_info}/WHEEL', wheel_meta.encode('utf-8'))
    add_bytes(zf, f'{dist_info}/top_level.txt', b'cv2\n')
    records.append(f'{dist_info}/RECORD,,')
    zf.writestr(f'{dist_info}/RECORD', ('\n'.join(records) + '\n').encode('utf-8'))

tmp_wheel.replace(wheel_path)
print(f'Built slim Windows wheel: {wheel_path} ({wheel_path.stat().st_size / 1024 / 1024:.2f} MB)')
'@
$PackScript | & $PythonExe - $StageDir $WheelPath $WheelVersion $PyTag $PlatTag
if ($LASTEXITCODE -ne 0) { throw "Wheel packaging failed ($LASTEXITCODE)" }
