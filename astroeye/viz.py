"""Small PNGs for a human to look at: cutouts of top candidates and a whole-image overview."""
import numpy as np
from PIL import Image as PILImage, ImageDraw


def stretch(a, lo=None, hi=None):
    a = np.nan_to_num(np.asarray(a, dtype=np.float32), nan=0.0)
    if lo is None:
        lo, hi = np.percentile(a, [5, 99.7])
    x = np.clip((a - lo) / max(hi - lo, 1e-9), 0, 1)
    x = np.arcsinh(10 * x) / np.arcsinh(10)
    return (x * 255).astype(np.uint8)


def cutout_png(img_data, y, x, path, half=48, scale=3, ref=None):
    ny, nx = img_data.shape[-2:]
    y0, y1 = max(0, int(y) - half), min(ny, int(y) + half)
    x0, x1 = max(0, int(x) - half), min(nx, int(x) + half)
    panels = [np.asarray(img_data[y0:y1, x0:x1], dtype=np.float32)]
    if ref is not None:  # side by side: new | reference | difference
        r = np.asarray(ref[y0:y1, x0:x1], dtype=np.float32)
        panels += [r, panels[0] - r]
    ims = [PILImage.fromarray(stretch(p)[::-1]) for p in panels]  # flip so north is up-ish
    w = sum(i.width for i in ims) + 4 * (len(ims) - 1)
    canvas = PILImage.new("L", (w, ims[0].height), 0)
    off = 0
    for im in ims:
        canvas.paste(im, (off, 0))
        off += im.width + 4
    canvas = canvas.resize((canvas.width * scale, canvas.height * scale), PILImage.NEAREST)
    canvas.save(path)


def save_overview(small, path, factor, marks=()):
    """small: the downsampled whole image. marks: full-resolution (y, x) of top candidates."""
    im = PILImage.fromarray(stretch(small)).convert("RGB")
    d = ImageDraw.Draw(im)
    for rank, (y, x) in enumerate(marks):
        yy, xx = y / factor, x / factor
        d.ellipse([xx - 7, yy - 7, xx + 7, yy + 7], outline=(255, 60, 60), width=2)
        d.text((xx + 8, yy - 8), str(rank), fill=(255, 220, 0))
    im.transpose(PILImage.FLIP_TOP_BOTTOM).save(path)
