"""Generated fixtures only. No uploaded student data is needed."""
import io

import pytest
from PIL import Image

import ingest


def image_bytes(fmt="PNG", size=(100, 80), *, orientation=None):
    image = Image.new("RGB", size, "red")
    image.paste("blue", (size[0] // 2, 0, *size))
    out = io.BytesIO()
    kwargs = {}
    if orientation:
        tags = Image.Exif()
        tags[274] = orientation
        tags[315] = "remove-this-name"
        kwargs["exif"] = tags
    image.save(out, format=fmt, **kwargs)
    return out.getvalue()


def load(data):
    image = Image.open(io.BytesIO(data))
    assert image.format == "JPEG"
    assert image.mode == "RGB"
    assert not image.getexif()
    return image


def pdf_bytes(colors, password=False, large=False):
    import pymupdf as fitz

    with fitz.open() as pdf:
        for rgb in colors:
            page = pdf.new_page(width=40_000 if large else 210, height=150)
            page.draw_rect(page.rect, color=rgb, fill=rgb)
        if password:
            return pdf.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256,
                               owner_pw="generated-owner", user_pw="generated-user")
        return pdf.tobytes()


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_content_not_path_or_extension(fmt):
    jpg, = ingest.ingest([("../../escape.pdf", image_bytes(fmt, (180, 160)))])
    page = load(jpg)
    assert page.size == (180, 160)
    assert page.getpixel((25, 35))[0] > 230
    assert page.getpixel((130, 35))[2] > 230


@pytest.mark.skipif(not ingest.HEIC_AVAILABLE, reason="optional HEIC support")
def test_heic():
    jpg, = ingest.ingest([("phone.heic", image_bytes("HEIF", (180, 160)))])
    assert load(jpg).size == (180, 160)


def test_orientation_and_private_metadata():
    jpg, = ingest.ingest([("not-used", image_bytes("JPEG", (120, 80), orientation=6))])
    assert b"remove-this-name" not in jpg
    page = load(jpg)
    assert page.size == (80, 120)
    assert page.getpixel((40, 20))[0] > 230
    assert page.getpixel((40, 100))[2] > 230


def test_transparency_is_white():
    out = io.BytesIO()
    Image.new("RGBA", (100, 80), (0, 0, 0, 0)).save(out, format="PNG")
    jpg, = ingest.ingest([("page", out.getvalue())])
    assert load(jpg).getpixel((40, 40)) == (255, 255, 255)


def test_edge_and_preview():
    jpg, = ingest.ingest([("paper", image_bytes(size=(4000, 1000)))])
    assert load(jpg).size == (3200, 800)
    assert load(ingest.thumbnail(jpg)).size == (520, 130)


def test_rotate_split_redact():
    jpg, = ingest.ingest([("paper", image_bytes(size=(101, 80)))])
    rotated = ingest.rotate(jpg)
    assert load(rotated).size == (80, 101)
    assert load(rotated).getpixel((40, 20))[0] > 230
    left, right = ingest.split(ingest.rotate(rotated, clockwise=False))
    assert (load(left).size, load(right).size) == ((50, 80), (51, 80))
    assert load(left).getpixel((25, 40))[0] > 230
    assert load(right).getpixel((25, 40))[2] > 230
    covered = load(ingest.redact(rotated, (1, 0.5, 0, 0)))
    assert covered.getpixel((40, 20)) == (255, 255, 255)
    assert covered.getpixel((40, 80))[2] > 230


@pytest.mark.parametrize("box", [(0, 0, 1, 1.01), (0, -0.2, 1, 1), (1, 0, 1, 1),
                                 (0, 0, float("nan"), 1), (0, 0, True, 1), (0, 1), None])
def test_invalid_redaction(box):
    with pytest.raises(ValueError, match="遮挡"):
        ingest.redact(image_bytes(), box)


def test_supported_size_and_count_limits(monkeypatch):
    data = image_bytes()
    with pytest.raises(ValueError, match="12 页"):
        ingest.ingest([("", data)] * 13)
    with pytest.raises(ValueError, match="选择"):
        ingest.ingest([])
    monkeypatch.setattr(ingest, "MAX_FILE_BYTES", len(data) - 1)
    with pytest.raises(ValueError, match="32 MiB"):
        ingest.ingest([("", data)])
    monkeypatch.setattr(ingest, "MAX_FILE_BYTES", len(data))
    monkeypatch.setattr(ingest, "MAX_TOTAL_BYTES", len(data))
    with pytest.raises(ValueError, match="96 MiB"):
        ingest.ingest([("", data)] * 2)
    monkeypatch.setattr(ingest, "MAX_PIXELS", 7000)
    with pytest.raises(ValueError, match="尺寸过大"):
        ingest.ingest([("", data)])


def test_bad_data_rejects_whole_batch_without_echoing_name():
    with pytest.raises(ValueError, match="第 2 个文件") as failure:
        ingest.ingest([("a.jpg", image_bytes()), ("student-name.jpg", b"not an image")])
    assert "student-name" not in str(failure.value)
    with pytest.raises(ValueError, match="文件为空"):
        ingest.ingest([("", b"")])


def test_multiple_animation_frames_rejected():
    out = io.BytesIO()
    Image.new("RGB", (64, 64), "red").save(
        out, "PNG", save_all=True, append_images=[Image.new("RGB", (64, 64), "black")])
    with pytest.raises(ValueError, match="动图"):
        ingest.ingest([("", out.getvalue())])


def test_mixed_pages_order_and_limit():
    pdf = pdf_bytes([(0, 1, 0), (1, 0, 0)])
    jpg = image_bytes()
    pages = ingest.ingest([("", jpg), ("bad.jpg", pdf), ("", jpg)])
    assert len(pages) == 4
    assert pages[0] == pages[-1]
    assert load(pages[1]).getpixel((100, 100))[1] > 235
    assert load(pages[2]).getpixel((100, 100))[0] > 235
    with pytest.raises(ValueError, match="12 页"):
        ingest.ingest([("", jpg)] * 11 + [("", pdf)])


def test_pdf_rejections():
    with pytest.raises(ValueError, match="加密"):
        ingest.ingest([("", pdf_bytes([(0, 1, 0)], password=True))])
    with pytest.raises(ValueError, match="尺寸异常"):
        ingest.ingest([("", pdf_bytes([(0, 1, 0)], large=True))])
    with pytest.raises(ValueError, match="PDF"):
        ingest.ingest([("", b"%PDF-1.7\nnot actual PDF contents\n%%EOF")])


def test_pdf_oversized_embedded_scan_is_checked_before_render():
    import pymupdf as fitz

    with fitz.open() as pdf:
        p = pdf.new_page(width=210, height=150)
        p.insert_image(p.rect, stream=image_bytes(size=(16_001, 8)))
        with pytest.raises(ValueError, match="尺寸过大"):
            ingest.ingest([("", pdf.tobytes())])


def test_pdf_annotations_are_flattened_with_the_page():
    import pymupdf as fitz

    with fitz.open() as pdf:
        p = pdf.new_page(width=100, height=100)
        note = p.add_rect_annot(fitz.Rect(20, 20, 80, 80))
        note.set_colors(stroke=(1, 0, 0), fill=(1, 0, 0))
        note.update()
        jpg, = ingest.ingest([("", pdf.tobytes())])
    image = load(jpg)
    r, g, b = image.getpixel((image.width // 2, image.height // 2))
    assert r > 230 and g < 20 and b < 20
