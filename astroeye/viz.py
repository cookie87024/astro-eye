"""Small PNGs for a human to look at: cutouts of top candidates and a whole-image overview."""
import numpy as np
from PIL import Image as PILImage, ImageDraw


STRETCHES = ("asinh", "linear", "log", "sqrt")


def stretch(a, lo=None, hi=None, mode="asinh", lo_pct=5.0, hi_pct=99.7):
    """Map pixel values to 0-255. lo_pct sets the black level (higher = darker
    background), hi_pct the white level (lower = faint things brighter),
    mode the curve between them (asinh/log/sqrt lift faint detail)."""
    a = np.nan_to_num(np.asarray(a, dtype=np.float32), nan=0.0)
    if lo is None:
        lo, hi = np.percentile(a, [lo_pct, hi_pct])
    x = np.clip((a - lo) / max(hi - lo, 1e-9), 0, 1)
    if mode == "asinh":
        x = np.arcsinh(10 * x) / np.arcsinh(10)
    elif mode == "log":
        x = np.log1p(1000 * x) / np.log1p(1000)
    elif mode == "sqrt":
        x = np.sqrt(x)
    return (x * 255).astype(np.uint8)


def cutout_png(img_data, y, x, path, half=48, scale=None, ref=None, mode="asinh",
               lo_pct=5.0, hi_pct=99.7, size=288):
    """PNG around (y, x). half = half-width in image pixels (zoom); the PNG is
    scaled up to about `size` px per panel. With ref: new | reference | difference."""
    ny, nx = img_data.shape[-2:]
    y0, y1 = max(0, int(y) - half), min(ny, int(y) + half)
    x0, x1 = max(0, int(x) - half), min(nx, int(x) + half)
    panels = [np.asarray(img_data[y0:y1, x0:x1], dtype=np.float32)]
    if ref is not None:
        r = np.asarray(ref[y0:y1, x0:x1], dtype=np.float32)
        panels += [r, panels[0] - r]
    ims = [PILImage.fromarray(stretch(p, mode=mode, lo_pct=lo_pct, hi_pct=hi_pct)[::-1])
           for p in panels]  # flip so north is up-ish
    w = sum(i.width for i in ims) + 4 * (len(ims) - 1)
    canvas = PILImage.new("L", (w, ims[0].height), 0)
    off = 0
    for im in ims:
        canvas.paste(im, (off, 0))
        off += im.width + 4
    scale = scale or max(1, size // max(1, 2 * half))
    canvas = canvas.resize((canvas.width * scale, canvas.height * scale), PILImage.NEAREST)
    canvas.save(path)


def _font(px):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=px)
    except TypeError:          # Pillow < 10.1: fixed small font
        return ImageFont.load_default()


def marked_overview(small, factor, marks, labels, path, width=None, colour=(255, 40, 40)):
    """Whole image (downsampled, north up) with each mark circled in red and numbered.
    marks: full-resolution (y, x). Circles and labels scale with the picture so
    they stay visible on a phone screen."""
    im = PILImage.fromarray(stretch(small)).convert("RGB").transpose(PILImage.FLIP_TOP_BOTTOM)
    if width and im.width > width:
        k = width / im.width
        im = im.resize((width, max(1, round(im.height * k))), PILImage.LANCZOS)
    else:
        k = 1.0
    H = im.height
    r = max(10, round(max(im.size) / 70))
    lw = max(2, r // 6)
    font = _font(max(12, round(r * 1.1)))
    d = ImageDraw.Draw(im)
    for lab, (y, x) in zip(labels, marks):
        xx, yy = x / factor * k, H - 1 - y / factor * k     # same flip as the picture
        d.ellipse([xx - r, yy - r, xx + r, yy + r], outline=colour, width=lw)
        tx, ty = xx + r + 3, yy - r - 2
        d.text((tx, ty), str(lab), fill=colour, font=font, stroke_width=max(1, lw // 2), stroke_fill=(0, 0, 0))
    im.save(path, quality=90) if str(path).lower().endswith((".jpg", ".jpeg")) else im.save(path)


def save_overview(small, path, factor, marks=()):
    """small: the downsampled whole image. marks: full-resolution (y, x) of top candidates."""
    marked_overview(small, factor, list(marks), list(range(len(marks))), path)


def message_png(*lines, size=288):
    """A dark tile with a short message, shown instead of a broken image."""
    import io as _io
    im = PILImage.new("L", (size, size // 2), 24)
    d = ImageDraw.Draw(im)
    for k, t in enumerate(l for l in lines if l):
        d.text((10, 10 + 16 * k), t, fill=200)
    buf = _io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()
