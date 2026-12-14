"""Write a giant synthetic image (default 20000x20000 = 1.6 GB float32 FITS)
strip by strip, never holding it in RAM. Plants streaks and arcs, some right
on top of where sector/tile borders will fall.

  python tests/make_giant.py OUT.fits [SIZE]
"""
import json
import sys

import numpy as np
from astropy.io import fits

from make_synthetic import stamp


def main(path, n=20000, strip=1000, seed=7):
    rng = np.random.default_rng(seed)
    nstar, ngal = int(30000 * (n / 4088) ** 2), int(3000 * (n / 4088) ** 2)
    ys, xs = rng.uniform(0, n, nstar), rng.uniform(0, n, nstar)
    fl = 10 ** rng.uniform(0.3, 3.0, nstar)
    gy, gx = rng.uniform(0, n, ngal), rng.uniform(0, n, ngal)
    gp = np.column_stack([10 ** rng.uniform(1, 2.5, ngal), rng.uniform(1.5, 3, ngal),
                          rng.uniform(2, 5, ngal), rng.uniform(0, np.pi, ngal)])
    # planted oddities: list of stamp calls (y, x, flux, sy, sx)
    plant, truth = [], []
    for k, (y, x) in enumerate([(0.3 * n, 0.2 * n), (4096 - 40, 0.6 * n), (0.8 * n, 4096 * 2 - 130)]):
        ang = rng.uniform(0, np.pi)
        for t in np.linspace(0, 260, 400):
            plant.append((y + t * np.sin(ang), x + t * np.cos(ang), 6.0, 1.0, 1.0))
        truth.append(dict(kind="streak", y=y + 130 * np.sin(ang), x=x + 130 * np.cos(ang)))
    for (y, x) in [(0.7 * n, 0.65 * n), (0.15 * n, 0.85 * n)]:
        for a in np.linspace(0.3, 1.8 * np.pi, 220):
            plant.append((y + 18 * np.sin(a), x + 18 * np.cos(a), 5.0, 1.3, 1.3))
        truth.append(dict(kind="arc", y=y, x=x))
    plant = np.array(plant)

    hdr = fits.Header()
    hdr["SIMPLE"], hdr["BITPIX"], hdr["NAXIS"] = True, -32, 2
    hdr["NAXIS1"], hdr["NAXIS2"] = n, n
    shdu = fits.StreamingHDU(path, hdr)
    pad = 30
    for y0 in range(0, n, strip):
        y1 = min(n, y0 + strip)
        buf = np.full((y1 - y0 + 2 * pad, n), 1.0, np.float32)
        buf += rng.normal(0, 0.05, buf.shape).astype(np.float32)
        off = y0 - pad
        for sel, src in ((np.flatnonzero((ys > y0 - pad) & (ys < y1 + pad)), "s"),
                         (np.flatnonzero((gy > y0 - pad) & (gy < y1 + pad)), "g"),
                         (np.flatnonzero((plant[:, 0] > y0 - pad) & (plant[:, 0] < y1 + pad)), "p")):
            for i in sel:
                if src == "s":
                    stamp(buf, ys[i] - off, xs[i], fl[i])
                elif src == "g":
                    f, sy, sx, th = gp[i]
                    stamp(buf, gy[i] - off, gx[i], f, sy=sy, sx=sx, theta=th)
                else:
                    y, x, f, sy, sx = plant[i]
                    stamp(buf, y - off, x, f, sy=sy, sx=sx)
        shdu.write(buf[pad: pad + (y1 - y0)])
    shdu.close()
    with open(path + ".truth.json", "w") as fh:
        json.dump(truth, fh, indent=1)
    print("wrote", path, n, "x", n)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 20000)
