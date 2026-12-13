"""Colour ADF acquisition and teacher-first stacks in physical feed order."""
import base64
from pathlib import Path
import subprocess

import fitz
from PIL import Image

from core.batching import pair_pages


HANVON_PROFILE = '汉王 HW-3125（直连）'
TWAIN_DEVICE = 'HW-3100 系列-TWAIN'
DEFAULT_CONSOLE = r'C:\Program Files\NAPS2\NAPS2.Console.exe'


def split_stack(pages, duplex):
    faces = 2 if duplex else 1
    if len(pages) < 2 * faces:
        raise ValueError('至少需要一张教师卷和一张学生卷，请检查选择的单面或双面。')
    if len(pages) % faces:
        raise ValueError('双面页数为奇数，缺少一面。请检查页序，保留空白背面后重新导入。')
    students = pages[faces:]
    return pages[:faces], pair_pages(students[::faces], students[1::2] if duplex else None)


def scan_stack(executable, directory, paper, duplex, progress,profile=HANVON_PROFILE):
    if not Path(executable).is_file():
        raise ValueError('找不到 NAPS2.Console.exe，请在扫描设备设置中选择已安装的 NAPS2。')
    folder = Path(directory)
    driver,device=('twain',TWAIN_DEVICE) if profile==HANVON_PROFILE else profile.split(':',1)
    args = [str(executable), '--noprofile', '--driver', driver, '--device', device,
            '--source', 'duplex' if duplex else 'feeder', '--dpi', '300', '--bitdepth', 'color',
            '--pagesize', f'{paper[0]:g}x{paper[1]:g}mm', '-o', str(folder / 'page-$(nnnn).png')]
    progress('扫描仪正在连续进纸 · 300 DPI 彩色')
    result = subprocess.run(args, capture_output=True, timeout=1200,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        detail = (result.stderr or result.stdout).decode(errors='replace').strip()
        raise ValueError('扫描未完成，请检查纸道、USB 连接并关闭占用扫描仪的文本王。' + detail[-450:])
    files = sorted(folder.glob('page-*.png'))
    if not files or [p.stem for p in files] != [f'page-{i:04d}' for i in range(1,len(files)+1)]:
        raise ValueError('驱动返回的扫描页为空或编号不连续，请核对纸张。')
    pages = []
    for i, path in enumerate(files, 1):
        progress(f'读取彩色原图 {i}/{len(files)}')
        with Image.open(path) as image:
            measured = [pixels*25.4/300 for pixels in image.size]
            if any(abs(actual-wanted)>3 for actual,wanted in zip(measured,paper)):
                raise ValueError(f'第 {i} 面图像尺寸与所选纸型不符，请核对纸型、300 DPI 和驱动裁边设置。')
            image.verify()
        pages.append({'name':f'扫描第 {i} 面','image':base64.b64encode(path.read_bytes()).decode(),
                      'pdf_mm':list(paper)})
    return pages


def read_stack_pdf(path, duplex, progress):
    """Read scan PDFs from disk pagewise. Only the teacher may supply printed-field hints."""
    from core.pdf_reference import extract_fields
    with fitz.open(path) as doc:
        if doc.needs_pass or not 1 <= len(doc) <= 200:
            raise ValueError('请使用未加密、最多 200 面的整叠 PDF。')
        result = []
        for index, page in enumerate(doc):
            progress(f'读取整叠 PDF {index+1}/{len(doc)}')
            size = page.rect
            # Limit malformed/oversize PDF pages before allocating a raster.
            scale = min(300/72, 3600/max(size.width,size.height))
            pix = page.get_pixmap(matrix=fitz.Matrix(scale,scale), colorspace=fitz.csRGB, alpha=False)
            item = dict(name=f'整叠扫描第 {index+1} 面', image=base64.b64encode(pix.tobytes('png')).decode(),
                        pdf_mm=[size.width*25.4/72,size.height*25.4/72])
            if index < (2 if duplex else 1) and not page.rotation and page.get_text().strip():
                item.update(native_fields=extract_fields(page),native_size=[size.width,size.height])
            result.append(item)
        return result
