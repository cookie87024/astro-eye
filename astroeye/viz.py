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


class Overview:
    """Builds a downsampled image tile by tile (block mean), so we never hold the full image twice."""

    def __init__(self, shape, factor=8):
        self.f = factor
        self.small = np.zeros((shape[0] // factor, shape[1] // factor), np.float32)

    def add(self, tile, y0, x0, core):
        cy0, cy1, cx0, cx1 = core
        f = self.f
        sub = tile[cy0 - y0: cy1 - y0, cx0 - x0: cx1 - x0]
        hy, hx = sub.shape[0] // f, sub.shape[1] // f
        if hy == 0 or hx == 0:
            return
        with np.errstate(all="ignore"):
            blk = np.nanmean(sub[: hy * f, : hx * f].reshape(hy, f, hx, f), axis=(1, 3))
        sy, sx = cy0 // f, cx0 // f
        hy, hx = min(hy, self.small.shape[0] - sy), min(hx, self.small.shape[1] - sx)
        self.small[sy: sy + hy, sx: sx + hx] = blk[:hy, :hx]

    def save(self, path, marks=()):
        im = PILImage.fromarray(stretch(self.small)).convert("RGB")
        d = ImageDraw.Draw(im)
        for rank, (y, x) in enumerate(marks):
            yy, xx = y / self.f, x / self.f
            d.ellipse([xx - 6, yy - 6, xx + 6, yy + 6], outline=(255, 60, 60))
            d.text((xx + 7, yy - 7), str(rank), fill=(255, 220, 0))
        im.transpose(PILImage.FLIP_TOP_BOTTOM).save(path)
