"""Local, in-memory conversion of untrusted paper uploads to single-page JPEGs.

Names are never used for detection or storage. Only freshly encoded RGB pixels
leave this module. The caller must also limit the HTTP request body.
"""
from __future__ import annotations

import io
import math
import struct
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
except (ImportError, OSError):
    HEIC_AVAILABLE = False
else:
    register_heif_opener()
    HEIC_AVAILABLE = True


MAX_PAGES = 12
MAX_FILE_BYTES = 32 * 1024**2
MAX_TOTAL_BYTES = 96 * 1024**2
MAX_PIXELS = 48_000_000
PAGE_EDGE = 3200
THUMB_EDGE = 520
_FORMATS = ("JPEG", "PNG", "WEBP") + (("HEIF",) if HEIC_AVAILABLE else ())
_PAGE_LIMIT = f"试卷共计不能超过 {MAX_PAGES} 页，请分批上传。"
_SIZE_LIMIT = "图片尺寸过大，请将长边缩至 16000 像素以内且总像素不超过 4800 万。"


class _UploadError(ValueError):
    """A safe, user-facing error, without filesystem or decoder details."""


def _limit_bytes(data: bytes) -> None:
    if not isinstance(data, bytes) or not data:
        raise _UploadError("文件为空或内容无效，请重新选择。")
    if len(data) > MAX_FILE_BYTES:
        raise _UploadError("单个文件不能超过 32 MiB，请压缩后再上传。")


def _check_size(width: int, height: int) -> None:
    if min(width, height) < 1 or max(width, height) > 16000 or width * height > MAX_PIXELS:
        raise _UploadError(_SIZE_LIMIT)


def _decode(data: bytes, *, edge: int = PAGE_EDGE) -> Image.Image:
    _limit_bytes(data)
    try:
        with Image.open(io.BytesIO(data), formats=_FORMATS) as raw:
            _check_size(*raw.size)
            if getattr(raw, "n_frames", 1) != 1:
                raise _UploadError("不支持动图或含多帧的图片，请先导出静态照片。")
            # Downsample large JPEGs at decode time where Pillow can do so.
            raw.draft("RGB", (edge, edge))
            raw.load()
            ImageOps.exif_transpose(raw, in_place=True)
            raw.thumbnail((edge, edge), Image.Resampling.LANCZOS, reducing_gap=2.0)
            clean = Image.new("RGB", raw.size, "white")
            if "A" in raw.getbands() or "transparency" in raw.info:
                rgba = raw.convert("RGBA")
                clean.paste(rgba, mask=rgba.getchannel("A"))
            else:
                clean.paste(raw.convert("RGB") if raw.mode != "RGB" else raw)
            return clean
    except _UploadError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, MemoryError):
        raise _UploadError(_SIZE_LIMIT) from None
    except Exception:
        allowed = "JPG、PNG、WebP、" + ("HEIC、" if HEIC_AVAILABLE else "") + "PDF"
        raise _UploadError(f"图片无法打开或格式不支持，请上传 {allowed} 文件。") from None


def _jpeg(image: Image.Image, *, thumb: bool = False) -> bytes:
    out = io.BytesIO()
    # Keep coloured marking strokes legible at the edges of thin lines.
    image.save(out, "JPEG", quality=85 if thumb else 94, subsampling=2 if thumb else 0)
    return out.getvalue()


def thumbnail(page: bytes) -> bytes:
    """JPEG preview, longest edge at most 520 px."""
    return _jpeg(_decode(page, edge=THUMB_EDGE), thumb=True)


def rotate(page: bytes, clockwise: bool = True) -> bytes:
    """Rotate exactly one quarter turn."""
    if not isinstance(clockwise, bool):
        raise _UploadError("旋转方向无效。")
    turn = Image.Transpose.ROTATE_270 if clockwise else Image.Transpose.ROTATE_90
    return _jpeg(_decode(page).transpose(turn))


def split(page: bytes) -> list[bytes]:
    """Split the current orientation. Give an extra odd pixel to the right page."""
    im = _decode(page)
    width, height = im.size
    if width < 2:
        raise _UploadError("页面太窄，无法拆分。")
    mid = width // 2
    return [_jpeg(im.crop(bounds)) for bounds in ((0, 0, mid, height), (mid, 0, width, height))]


def redact(page: bytes, box: tuple[float, float, float, float]) -> bytes:
    """Permanently blank a normalised rectangle in the displayed orientation."""
    if not isinstance(box, (list, tuple)) or len(box) != 4 or not all(
        type(v) in (float, int) and 0 <= v <= 1 for v in box
    ):
        raise _UploadError("遮挡区域超出页面，请在图片内重新选择。")
    x1, y1, x2, y2 = box
    if x1 == x2 or y1 == y2:
        raise _UploadError("遮挡区域不能为空，请拖动选择。")
    im = _decode(page)
    # Outward rounding covers all selected pixels, including fractional edges.
    im.paste("white", (
        math.floor(min(x1, x2) * im.width), math.floor(min(y1, y2) * im.height),
        math.ceil(max(x1, x2) * im.width), math.ceil(max(y1, y2) * im.height),
    ))
    return _jpeg(im)


def _render_pdf(data: bytes, remaining: int):
    """Run only in the PDF worker. Render annotations, never extract embedded files."""
    import pymupdf as fitz

    fitz.TOOLS.mupdf_display_errors(False)
    fitz.TOOLS.mupdf_display_warnings(False)
    with fitz.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass or doc.is_encrypted:
            raise _UploadError("PDF 已加密，请先解除密码保护再上传。")
        if doc.page_count > remaining:
            raise _UploadError(_PAGE_LIMIT)
        if doc.page_count < 1:
            raise _UploadError("PDF 中没有可读取的页面。")
        if doc.xref_length() > 80_000:
            raise _UploadError("PDF 结构过于复杂，请先另存为简化 PDF。")
        for page in doc:
            rect = page.rect
            if not all(math.isfinite(n) and 1 <= n <= 30_000 for n in (rect.width, rect.height)):
                raise _UploadError("PDF 页面尺寸异常，请重新导出。")
            # Bound image resources *before* MuPDF decompresses them for rendering.
            pixels = 0
            images = page.get_images(full=True)
            if len(images) > 512:
                raise _UploadError("PDF 单页图片过多，请先简化或分开扫描。")
            for _, _, width, height, *_ in images:
                _check_size(width, height)
                pixels += width * height
                if pixels > 2 * MAX_PIXELS:
                    raise _UploadError("PDF 单页图片总像素过高，请降低扫描分辨率。")
            scale = min(5.0, PAGE_EDGE / max(rect.width, rect.height))
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB,
                                  alpha=False, annots=True)
            # Decode into a fresh image so the result never contains PDF metadata.
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            del pix
            im.thumbnail((PAGE_EDGE, PAGE_EDGE), Image.Resampling.LANCZOS)
            yield _jpeg(im)
            del im
            fitz.TOOLS.store_shrink(80)


def _pdf_worker(remaining: int) -> int:
    """Framed binary output keeps malformed PDFs and native crashes out of Flask."""
    try:
        data = sys.stdin.buffer.read(MAX_FILE_BYTES + 1)
        _limit_bytes(data)
        for jpg in _render_pdf(data, remaining):
            sys.stdout.buffer.write(struct.pack(">I", len(jpg)))
            sys.stdout.buffer.write(jpg)
    except _UploadError as exc:
        sys.stderr.buffer.write(str(exc).encode("utf-8"))
        return 2
    except Exception:
        return 1
    return 0


def _pdf_pages(data: bytes, remaining: int) -> list[bytes]:
    try:
        result = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve()), "--render-pdf", str(remaining)],
            input=data, capture_output=True, timeout=50,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise _UploadError("PDF 转换超时，请压缩或分批上传。") from None
    except OSError:
        raise _UploadError("无法启动 PDF 转换，请检查本机安装，或改用照片。") from None
    if result.returncode == 2 and 0 < len(result.stderr) <= 512:
        raise _UploadError(result.stderr.decode("utf-8", "replace"))
    bad = _UploadError("PDF 无法读取，请重新导出或改用照片。")
    if result.returncode:
        raise bad
    pages, pos = [], 0
    while pos < len(result.stdout):
        if pos + 4 > len(result.stdout) or len(pages) >= remaining:
            raise bad
        size = struct.unpack_from(">I", result.stdout, pos)[0]
        pos += 4
        if not 0 < size <= MAX_FILE_BYTES or pos + size > len(result.stdout):
            raise bad
        jpg = result.stdout[pos:pos + size]
        if not jpg.startswith(b"\xff\xd8") or not jpg.endswith(b"\xff\xd9"):
            raise bad
        pages.append(jpg)
        pos += size
    if not pages:
        raise bad
    return pages


def ingest(files: list[tuple[str, bytes]]) -> list[bytes]:
    """Validate the entire batch, preserving file order and page order."""
    if not files:
        raise _UploadError("请先选择试卷图片或 PDF。")
    if len(files) > MAX_PAGES:
        raise _UploadError(_PAGE_LIMIT)
    total = 0
    for index, (_, data) in enumerate(files, 1):
        try:
            _limit_bytes(data)
        except _UploadError as exc:
            raise _UploadError(f"第 {index} 个文件：{exc}") from None
        total += len(data)
        if total > MAX_TOTAL_BYTES:
            raise _UploadError("上传文件合计不能超过 96 MiB，请分批上传。")
    pages: list[bytes] = []
    for index, (_, data) in enumerate(files, 1):
        if len(pages) >= MAX_PAGES:
            raise _UploadError(_PAGE_LIMIT)
        try:
            if data.startswith(b"%PDF-"):
                pages.extend(_pdf_pages(data, MAX_PAGES - len(pages)))
            else:
                pages.append(_jpeg(_decode(data)))
        except _UploadError as exc:
            raise _UploadError(f"第 {index} 个文件：{exc}") from None
    return pages


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--render-pdf":
    sys.exit(_pdf_worker(int(sys.argv[2])))
