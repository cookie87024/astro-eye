"""Per-tile source finding and shape measurement, vectorised with scipy.ndimage.

All work happens on one tile (default 1024 px + 64 px overlap = ~4.6 MB float32),
so peak memory per worker stays small no matter how big the image is.
"""
import warnings

import numpy as np
from scipy import ndimage as ndi

# Roman mosaics have big all-NaN areas outside the footprint; that is expected.
warnings.filterwarnings("ignore", category=RuntimeWarning, message=r"(All-NaN slice|Mean of empty slice)")

try:
    import sep
    sep.set_extract_pixstack(20_000_000)
    sep.set_sub_object_limit(4096)
    HAVE_SEP = True
except ImportError:          # works without it, just no deblending
    HAVE_SEP = False

DEBLEND_CONT = 0.005   # min flux share for a branch to become its own object (SExtractor default)

# Shape-only features: being bright is not 'curious', having a weird shape is.
FEATURES = ["elongation", "peak_offset", "asymmetry", "size_for_brightness"]


def background(tile, box=64):
    """Smooth background map from block medians, bilinearly expanded to tile size."""
    ny, nx = tile.shape
    by, bx = max(1, ny // box), max(1, nx // box)
    t = tile[: by * box, : bx * box] if ny >= box and nx >= box else tile
    if ny >= box and nx >= box:
        blocks = t.reshape(by, box, bx, box).swapaxes(1, 2).reshape(by, bx, -1)
        with np.errstate(all="ignore"):
            grid = np.nanmedian(blocks, axis=2)
    else:
        grid = np.array([[np.nanmedian(tile)]])
    if np.isnan(grid).any():  # fully masked blocks: use the global median
        grid = np.where(np.isnan(grid), np.nanmedian(grid) if np.isfinite(grid).any() else 0.0, grid)
    grid = ndi.median_filter(grid, size=3, mode="nearest")
    zy, zx = ny / grid.shape[0], nx / grid.shape[1]
    bkg = ndi.zoom(grid, (zy, zx), order=1, mode="nearest", grid_mode=True)
    return bkg[:ny, :nx].astype(np.float32)


def robust_sigma(a):
    a = a[np.isfinite(a)]
    if a.size == 0:
        return np.nan
    if a.size > 200_000:  # subsample for speed, sigma is a statistic
        a = a[:: a.size // 200_000]
    med = np.median(a)
    return 1.4826 * np.median(np.abs(a - med))


def fill_holes(tile, max_area=20000, small=9):
    """Fill NaN holes that are enclosed by real pixels.

    Bright stars saturate: Roman coadds store their cores as NaN, L2 images
    flag them in dq (which we also turn into NaN). Left as holes, a saturated
    star looks like a bright ring around an empty centre, which is exactly
    what the arc/ring test looks for, so every bright star became an 'arc'.
    Holes with a bright rim (saturated cores) are filled with the brightest
    pixel on their rim, so they look like the flat-topped stars they are;
    other holes (bad pixels, masked columns) get their rim's median. NaN areas that touch the
    tile edge (outside the image footprint) stay NaN.
    Returns (filled tile, mask of filled saturated-core pixels).
    """
    bad = ~np.isfinite(tile)
    sat = np.zeros(tile.shape, bool)
    if not bad.any():
        return tile, sat
    lab, n = ndi.label(bad)
    if n == 0:
        return tile, sat
    edge = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
    sizes = ndi.sum_labels(bad, lab, np.arange(1, n + 1))
    out = tile.copy()
    ny, nx = tile.shape
    med = np.median(tile[~bad][::7])
    # pixel-to-pixel noise (differences of neighbours): not inflated by nebulae
    dif = np.diff(tile[:, ::1], axis=1)
    sig = robust_sigma(dif[np.isfinite(dif)]) / np.sqrt(2)
    for k, sl in enumerate(ndi.find_objects(lab), start=1):
        if sl is None or k in edge or sizes[k - 1] > max_area:
            continue
        y0, y1 = max(sl[0].start - 2, 0), min(sl[0].stop + 2, ny)
        x0, x1 = max(sl[1].start - 2, 0), min(sl[1].stop + 2, nx)
        hole = lab[y0:y1, x0:x1] == k
        rim = ndi.binary_dilation(hole, iterations=2) & ~hole & np.isfinite(tile[y0:y1, x0:x1])
        if not rim.any():
            continue
        vals = tile[y0:y1, x0:x1][rim]
        rim_level = np.median(vals)
        if sizes[k - 1] > small:
            # compare the rim with the sky a few pixels further out
            Y0, Y1, X0, X1 = max(y0 - 8, 0), min(y1 + 8, ny), max(x0 - 8, 0), min(x1 + 8, nx)
            h2 = lab[Y0:Y1, X0:X1] == k
            far = ndi.binary_dilation(h2, iterations=8) & ~ndi.binary_dilation(h2, iterations=4)
            far &= np.isfinite(tile[Y0:Y1, X0:X1])
            outer = np.median(tile[Y0:Y1, X0:X1][far]) if far.any() else med
        if sizes[k - 1] > small and rim_level > outer + 5 * sig:
            # bright all around: a saturated star core
            out[y0:y1, x0:x1][hole] = vals.max()
            sat[y0:y1, x0:x1] |= hole
        else:
            # bad pixels, masked columns, cosmic-ray hits on plain sky: make them
            # look like their surroundings, so they do not become objects
            out[y0:y1, x0:x1][hole] = rim_level
    return out, sat


def segment(det, thresh, min_area, deblend=True):
    """Label connected pixels above thresh; with deblend, split touching objects.

    Deblending is the standard multi-threshold + saddle-point method of
    Source Extractor (Bertin & Arnouts 1996), here via the `sep` library (C,
    fast, has Raspberry Pi wheels). Roman's own catalogue step (romancal ->
    photutils) uses the same idea. Two touching stars have a dip between them
    and get separated; a smooth arc has no dip and stays one object.
    """
    if deblend and HAVE_SEP:
        d = np.ascontiguousarray(det, dtype=np.float32)
        try:
            _, seg = sep.extract(d, thresh, minarea=min_area, filter_kernel=None,
                                 deblend_nthresh=32, deblend_cont=DEBLEND_CONT,
                                 clean=False, segmentation_map=True)
            return seg, int(seg.max())
        except Exception:   # e.g. pixel stack overflow in a pathological tile
            pass
    return ndi.label(det > thresh)


def find_objects(tile, y0, x0, core, nsigma=5.0, min_area=5, smooth=1.0, signed=False,
                 deblend=True):
    """Detect and measure objects in one tile.

    tile: float32 with NaN for bad pixels. (y0, x0) is the tile origin in the
    full image, core is the region this tile owns. When signed=True (difference
    images) both bright and dark residuals are detected.
    Returns a dict of 1-D numpy arrays, one entry per object.
    """
    tile, sat = fill_holes(tile)
    good = np.isfinite(tile)
    if good.sum() < 100:
        return None
    resid = tile - background(tile)
    resid = np.nan_to_num(resid, nan=0.0)
    det = ndi.gaussian_filter(resid, smooth) if smooth else resid
    # Noise from real pixels only. Roman L3 skycells are often mostly empty
    # (NaN outside the visit's footprint); counting those zero-filled pixels
    # made sigma 0 and threw the whole tile away.
    sig = robust_sigma(det[good])
    if not np.isfinite(sig) or sig <= 0:
        return None
    signs = (1, -1) if signed else (1,)
    out = []
    for s in signs:
        labels, n = segment(s * det, nsigma * sig, min_area, deblend)
        if n == 0:
            continue
        mask = labels > 0
        idx = np.arange(1, n + 1)
        w = np.clip(s * resid, 0, None)
        area = ndi.sum_labels(mask, labels, idx)
        keep = area >= min_area
        if not keep.any():
            continue
        idx, area = idx[keep], area[keep]
        flux = ndi.sum_labels(w, labels, idx)
        ok = flux > 0
        idx, area, flux = idx[ok], area[ok], flux[ok]
        if idx.size == 0:
            continue
        yy, xx = np.indices(tile.shape, dtype=np.float32)
        sy = ndi.sum_labels(w * yy, labels, idx)
        sx = ndi.sum_labels(w * xx, labels, idx)
        cy, cx = sy / flux, sx / flux
        myy = ndi.sum_labels(w * yy * yy, labels, idx) / flux - cy**2
        mxx = ndi.sum_labels(w * xx * xx, labels, idx) / flux - cx**2
        mxy = ndi.sum_labels(w * xx * yy, labels, idx) / flux - cx * cy
        tr, det2 = mxx + myy, np.sqrt(np.clip(((mxx - myy) / 2) ** 2 + mxy**2, 0, None))
        a = np.sqrt(np.clip(tr / 2 + det2, 1e-3, None))
        b = np.sqrt(np.clip(tr / 2 - det2, 1e-3, None))
        theta = np.degrees(0.5 * np.arctan2(2 * mxy, mxx - myy))
        peak = ndi.maximum(w, labels, idx)
        ppos = np.array(ndi.maximum_position(w, labels, idx), dtype=np.float32).reshape(-1, 2)
        offset = np.hypot(ppos[:, 0] - cy, ppos[:, 1] - cx) / np.maximum(a, 0.5)
        # Is the flux-weighted centre actually on the object? False for arcs and rings.
        iy = np.clip(np.round(cy).astype(int), 0, tile.shape[0] - 1)
        ix = np.clip(np.round(cx).astype(int), 0, tile.shape[1] - 1)
        centre_on = labels[iy, ix] == idx
        gy, gx = cy + y0, cx + x0
        cy0, cy1, cx0, cx1 = core
        # touches a filled saturated core: a bright star, not a shape to look at
        saturated = ndi.sum_labels(sat, labels, idx) > 0 if sat.any() else np.zeros(idx.size, bool)
        own = (gy >= cy0) & (gy < cy1) & (gx >= cx0) & (gx < cx1)
        if not own.any():
            continue
        asym, blendiness, npeaks, ncores, cover, gini, cover_flux = asymmetry(s * resid, labels, idx, np.column_stack([cy, cx]), area, own,
                                                 smooth_img=s * det)
        r = dict(y=gy, x=gx, area=area, flux=flux, peak=peak, peak_snr=peak / sig,
                 a=a, b=b, theta=theta, elong=a / b, sharpness=peak / flux,
                 offset=offset, asym=asym, blendiness=blendiness, npeaks=npeaks, ncores=ncores, cover=cover, gini=gini, cover_flux=cover_flux, centre_on=centre_on, saturated=saturated, sign=np.full(idx.size, s))
        out.append({k: np.asarray(v)[own] for k, v in r.items()})
    if not out:
        return None
    return {k: np.concatenate([o[k] for o in out]) for k in out[0]}


def count_peaks(sm, m, rel=0.1, dip=0.7):
    """Count separate bright peaks inside mask m of smoothed cutout sm.
    A secondary peak counts if it is >= rel * the brightest one and the light
    dips below dip * (its height) on the straight line to an accepted peak."""
    mx = ndi.maximum_filter(sm, size=5, mode="constant")
    cand = np.argwhere(m & (sm == mx))
    if len(cand) < 2:
        return len(cand)
    vals = sm[cand[:, 0], cand[:, 1]]
    order = np.argsort(-vals)
    cand, vals = cand[order], vals[order]
    keep = [0]
    for j in range(1, min(len(cand), 30)):
        if vals[j] < rel * vals[0]:
            break
        separate = True
        for k in keep:
            n = int(np.hypot(*(cand[j] - cand[k]))) + 2
            ly = np.linspace(cand[j][0], cand[k][0], n).round().astype(int)
            lx = np.linspace(cand[j][1], cand[k][1], n).round().astype(int)
            if sm[ly, lx].min() > dip * vals[j]:
                separate = False
                break
        if separate:
            keep.append(j)
    return len(keep)


def asymmetry(resid, labels, idx, ppos, area, own, min_area=30, half_max=60, smooth_img=None):
    """Rotational asymmetry about the object's centre (ppos = centroids), 0 = symmetric (stars,
    normal galaxies), towards 1 = one-sided (tidal tails, mergers, jets, arcs).
    Only computed for owned objects with >= min_area pixels, the rest get 0.
    Also returns 'blendiness': share of the asymmetry packed in one 5x5 spot."""
    out = np.zeros(idx.size, np.float32)
    compact = np.zeros(idx.size, np.float32)
    npeaks = np.ones(idx.size, np.int16)
    ncores = np.ones(idx.size, np.int16)
    cover = np.zeros(idx.size, np.float32)
    gini = np.zeros(idx.size, np.float32)
    cover_flux = np.zeros(idx.size, np.float32)
    ny, nx = resid.shape
    for k in np.flatnonzero(own & (area >= min_area)):
        py, px = int(round(ppos[k, 0])), int(round(ppos[k, 1]))
        sl = ndi.find_objects((labels[max(0, py - half_max):py + half_max + 1,
                                      max(0, px - half_max):px + half_max + 1] == idx[k]).astype(np.int8))
        if not sl or sl[0] is None:
            continue
        sy, sx = sl[0]
        oy, ox = max(0, py - half_max), max(0, px - half_max)
        y0, y1, x0, x1 = sy.start + oy, sy.stop + oy, sx.start + ox, sx.stop + ox
        h = max(py - y0, y1 - 1 - py, px - x0, x1 - 1 - px)
        if py - h < 0 or px - h < 0 or py + h >= ny or px + h >= nx:
            continue
        cut = resid[py - h:py + h + 1, px - h:px + h + 1]
        m = labels[py - h:py + h + 1, px - h:px + h + 1] == idx[k]
        m0 = m
        m = m | m[::-1, ::-1]
        if smooth_img is not None:
            sm = smooth_img[py - h:py + h + 1, px - h:px + h + 1]
            mk = labels[py - h:py + h + 1, px - h:px + h + 1] == idx[k]
            npeaks[k] = count_peaks(sm, mk)
            # bright parts (>25% of max): one connected piece for an arc or ring,
            # two or more for neighbouring stars
            lab, nb = ndi.label(mk & (sm > 0.25 * sm[mk].max()))
            if nb > 1:
                sizes = ndi.sum_labels(np.ones_like(sm), lab, np.arange(1, nb + 1))
                nb = int((sizes >= 3).sum())
            ncores[k] = nb
        im = np.where(m, np.clip(cut, 0, None), 0)
        tot = im.sum()
        if tot > 0:
            # rotate 180 deg about the exact (sub-pixel) centre, not the nearest pixel
            dy, dx = ppos[k, 0] - py, ppos[k, 1] - px
            rot = ndi.shift(im[::-1, ::-1], (2 * dy, 2 * dx), order=1, mode="constant")
            d = im - rot
            out[k] = np.abs(d).sum() / (2 * tot)
            # Where does the asymmetry live? If most of it sits in one 5x5 spot,
            # it is just a neighbouring star (a blend), not a tail or arc.
            # Angular coverage around the centre: a ring or big arc spreads its
            # light over most directions, two touching stars over only a few.
            # Measured around the object's geometric centre (not its light
            # centre, which one bright star on the arc would drag), with
            # sqrt(flux) weights so a bright star cannot dominate either.
            yy, xx = np.nonzero(m0 & (im > 0))
            gy, gx = yy.mean(), xx.mean()
            ang = np.arctan2(yy - gy, xx - gx)
            r = np.hypot(yy - gy, xx - gx)
            wts = np.sqrt(im[yy, xx]) * (r > 1.5)
            if wts.sum() > 0:
                hist, _ = np.histogram(ang, bins=16, range=(-np.pi, np.pi), weights=wts)
                cover[k] = (hist > 0.3 * wts.sum() / 16).mean()
            # same, but around the light centre with plain flux weights
            ang2 = np.arctan2(yy - h - dy, xx - h - dx)
            w2 = im[yy, xx] * (np.hypot(yy - h - dy, xx - h - dx) > 1.5)
            if w2.sum() > 0:
                hist, _ = np.histogram(ang2, bins=16, range=(-np.pi, np.pi), weights=w2)
                cover_flux[k] = (hist > 0.3 * w2.sum() / 16).mean()
            # Gini of the object's pixel values (Lotz+2004): high when light sits
            # in a few bright spots (stars), low when spread smoothly (arcs, discs).
            v = np.sort(cut[labels[py - h:py + h + 1, px - h:px + h + 1] == idx[k]].clip(0, None))
            if v.size > 1 and v.sum() > 0:
                i1 = np.arange(1, v.size + 1)
                gini[k] = ((2 * i1 - v.size - 1) * v).sum() / (v.mean() * v.size * (v.size - 1))
            pos = np.clip(d, 0, None)
            if pos.sum() > 0:
                compact[k] = ndi.uniform_filter(pos, 5, mode="constant").max() * 25 / pos.sum()
    return out, compact, npeaks, ncores, cover, gini, cover_flux


def feature_matrix(cat):
    """Columns match FEATURES. size_for_brightness = how much bigger/smaller
    than a typical object of the same flux (positive = diffuse/extended)."""
    lf = np.log10(cat["flux"])
    ls = np.log10(np.maximum(cat["a"] * cat["b"], 1e-3))
    if lf.size >= 10:
        A = np.column_stack([lf, np.ones_like(lf)])
        coef, *_ = np.linalg.lstsq(A, ls, rcond=None)
        size_res = ls - A @ coef
    else:
        size_res = np.zeros_like(ls)
    return np.column_stack([np.log10(cat["elong"]), cat["offset"], cat["asym"], size_res]).astype(np.float64)
