"""Make fake Roman-like images with planted oddities, to check the pipeline finds them.

  python tests/make_synthetic.py OUTDIR

Writes:
  fake_l2_cal.asdf          4088x4088 Roman L2-style file (lz4-compressed, data+dq+err)
  epoch1.fits, epoch2.fits  6000x6000 same-grid pair for difference mode
  truth.json                where the planted oddities are
"""
import json
import os
import sys

import numpy as np

rng = np.random.default_rng(42)


def stamp(img, y, x, flux, sy=1.2, sx=1.2, theta=0.0, half=None):
    half = half or int(4 * max(sy, sx)) + 2
    yi, xi = int(round(y)), int(round(x))
    y0, y1 = max(0, yi - half), min(img.shape[0], yi + half + 1)
    x0, x1 = max(0, xi - half), min(img.shape[1], xi + half + 1)
    if y0 >= y1 or x0 >= x1:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    dy, dx = yy - y, xx - x
    c, s = np.cos(theta), np.sin(theta)
    u, v = c * dx + s * dy, -s * dx + c * dy
    g = np.exp(-0.5 * ((u / sx) ** 2 + (v / sy) ** 2))
    img[y0:y1, x0:x1] += (flux * g / g.sum()).astype(np.float32)


def sky_field(shape, n_stars, n_gal, sky=1.0, noise=0.05):
    img = np.full(shape, sky, np.float32)
    img += rng.normal(0, noise, shape).astype(np.float32)
    ny, nx = shape
    ys, xs = rng.uniform(0, ny, n_stars), rng.uniform(0, nx, n_stars)
    fl = 10 ** rng.uniform(0.3, 3.0, n_stars)
    for y, x, f in zip(ys, xs, fl):
        stamp(img, y, x, f)
    for _ in range(n_gal):
        stamp(img, rng.uniform(0, ny), rng.uniform(0, nx), 10 ** rng.uniform(1, 2.5),
              sy=rng.uniform(1.5, 3), sx=rng.uniform(2, 5), theta=rng.uniform(0, np.pi))
    return img, (ys, xs, fl)


def plant_oddities(img, truth):
    ny, nx = img.shape
    # 1. satellite / asteroid streak
    y, x = 0.30 * ny, 0.20 * nx
    for t in np.linspace(0, 260, 400):
        stamp(img, y + 0.35 * t, x + t, 6.0, sy=1.0, sx=1.0)
    truth.append(dict(kind="streak", y=y + 0.35 * 130, x=x + 130))
    # 2. Einstein-ring-like arc (3/4 of a ring)
    y, x, r = 0.70 * ny, 0.65 * nx, 18
    for a in np.linspace(0.3, 1.8 * np.pi, 220):
        stamp(img, y + r * np.sin(a), x + r * np.cos(a), 5.0, sy=1.3, sx=1.3)
    truth.append(dict(kind="arc", y=y, x=x))
    # 3. lopsided 'merger': bright core plus a long one-sided tidal tail
    y, x = 0.45 * ny, 0.80 * nx
    stamp(img, y, x, 400, sy=2, sx=2)
    for t in np.linspace(0, 45, 60):
        stamp(img, y + 0.8 * t, x - 0.5 * t + 0.01 * t * t, 6, sy=2, sx=2)
    truth.append(dict(kind="lopsided", y=y, x=x))


def bad_pixels(img):
    dq = np.zeros(img.shape, np.uint32)
    col = img.shape[1] // 3
    img[:, col] += 50.0         # hot column, flagged in DQ -> must be ignored
    dq[:, col] = 1
    return dq


def main(out):
    os.makedirs(out, exist_ok=True)
    truth = {"l2": [], "diff": []}

    # --- Roman L2-like ASDF ---
    shape = (4088, 4088)
    img, _ = sky_field(shape, 30000, 3000)
    plant_oddities(img, truth["l2"])
    dq = bad_pixels(img)
    import roman_datamodels.datamodels as rdm
    m = rdm.ImageModel.create_fake_data(shape=shape)
    m.data = img
    m.dq = dq
    m.err = np.full(shape, 0.05, np.float16)
    m.meta.filename = "fake_l2_cal.asdf"
    m.to_asdf(os.path.join(out, "fake_l2_cal.asdf"), all_array_compression="lz4")
    del m, img, dq

    # --- two epochs on the same grid (like L3 skycells) ---
    shape = (6000, 6000)
    base, (ys, xs, fl) = sky_field(shape, 50000, 4000, noise=0.0)
    e1 = base + rng.normal(0, 0.05, shape).astype(np.float32)
    e2 = base + rng.normal(0, 0.05, shape).astype(np.float32)
    del base
    stamp(e2, 1500.0, 4200.0, 300)                     # new source: supernova-like
    truth["diff"].append(dict(kind="new_source", y=1500.0, x=4200.0))
    i = int(np.argmax(fl))                              # brightest star fades away
    stamp(e2, ys[i], xs[i], -0.9 * fl[i])
    truth["diff"].append(dict(kind="faded", y=float(ys[i]), x=float(xs[i])))
    stamp(e1, 4500.0, 1000.0, 200); stamp(e2, 4500.0, 1012.0, 200)  # mover (asteroid)
    truth["diff"].append(dict(kind="mover", y=4500.0, x=1006.0))
    from astropy.io import fits
    fits.PrimaryHDU(e1).writeto(os.path.join(out, "epoch1.fits"), overwrite=True)
    fits.PrimaryHDU(e2).writeto(os.path.join(out, "epoch2.fits"), overwrite=True)
    with open(os.path.join(out, "truth.json"), "w") as f:
        json.dump(truth, f, indent=1)
    print("written to", out)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "synthetic")
