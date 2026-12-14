"""Run the full hunt on one image (or a new/reference pair) tile by tile."""
import multiprocessing as mp
import os
import time

import numpy as np

from . import detect, guard, score, store, viz
from .io import tile_view
from .tiles import iter_tiles, n_tiles

_G = {}  # images shared with forked workers (copy-on-write, no duplication)


def _work(args):
    y0, y1, x0, x1, core, opts = args
    img, ref = _G["img"], _G.get("ref")
    t = tile_view(img, y0, y1, x0, x1)
    if ref is not None:
        t = t - tile_view(ref, y0, y1, x0, x1)
    cat = detect.find_objects(t, y0, x0, core, nsigma=opts["nsigma"], min_area=opts["min_area"],
                              signed=ref is not None)
    small = None
    if opts["overview"]:
        f = opts["ov_factor"]
        cy0, cy1, cx0, cx1 = core
        sub = tile_view(img, cy0, cy1, cx0, cx1)
        hy, hx = sub.shape[0] // f, sub.shape[1] // f
        if hy and hx:
            with np.errstate(all="ignore"):
                small = np.nanmean(sub[: hy * f, : hx * f].reshape(hy, f, hx, f), axis=(1, 3))
    return core, cat, small, guard.rss_mb()


def _materialise(im):
    """Compressed (lz4) ASDF arrays: decompress once in the parent so forked
    workers share it, instead of each worker decompressing its own copy."""
    if im is None:
        return
    if not isinstance(im.data, np.memmap) and not isinstance(getattr(im.data, "base", None), np.memmap):
        im.data = np.asarray(im.data)
    if im.dq is not None and not isinstance(im.dq, np.memmap):
        im.dq = np.asarray(im.dq)


def _dedupe(order, cat, radius):
    """Move candidates that sit right next to a better-ranked one to the end
    (e.g. a long streak cut in two by a tile edge, or a galaxy's debris)."""
    head, tail, kept = [], [], []
    for i in order[:2000]:
        y, x = cat["y"][i], cat["x"][i]
        if any((y - ky) ** 2 + (x - kx) ** 2 < radius ** 2 for ky, kx in kept):
            tail.append(i)
        else:
            head.append(i); kept.append((y, x))
    return np.array(head + tail + list(order[2000:]), dtype=int)


def run(img, outdir, ref=None, tile=1024, overlap=64, workers=2, nsigma=5.0, min_area=5,
        top=30, db_path=None, log=print, hot_c=75.0):
    os.makedirs(outdir, exist_ok=True)
    cut_dir = os.path.join(outdir, "cutouts")
    os.makedirs(cut_dir, exist_ok=True)
    t_start = time.time()
    g = guard.ResourceGuard(hot_c=hot_c, log=log)
    if ref is not None and ref.shape != img.shape:
        raise ValueError(f"difference mode needs the same pixel grid: {img.shape} vs {ref.shape}")
    _materialise(img)
    _materialise(ref)
    _G.clear()
    _G.update(img=img, ref=ref)

    ov_factor = 8
    ov = viz.Overview(img.shape, ov_factor)
    opts = dict(nsigma=nsigma, min_area=min_area, overview=True, ov_factor=ov_factor)
    jobs = [(*t[:4], t[4], opts) for t in iter_tiles(img.shape, tile, overlap)]
    total = n_tiles(img.shape, tile)
    cats, peak_rss = [], guard.rss_mb() or 0

    def consume(res, k):
        nonlocal peak_rss
        core, cat, small, rss = res
        if cat is not None:
            cats.append(cat)
        if small is not None:
            sy, sx = core[0] // ov_factor, core[2] // ov_factor
            hy = min(small.shape[0], ov.small.shape[0] - sy)
            hx = min(small.shape[1], ov.small.shape[1] - sx)
            ov.small[sy:sy + hy, sx:sx + hx] = small[:hy, :hx]
        peak_rss = max(peak_rss, rss or 0, guard.rss_mb() or 0)
        if k % max(1, total // 10) == 0 or k == total:
            temp = guard.cpu_temp_c()
            log(f"  tile {k}/{total}  objects so far {sum(len(c['area']) for c in cats)}"
                f"  rss {peak_rss:.0f} MB" + (f"  cpu {temp:.0f} C" if temp else ""))
        g.check()

    if workers <= 1:
        for k, j in enumerate(jobs, 1):
            consume(_work(j), k)
    else:
        ctx = mp.get_context("fork")  # fork = workers share the image memory
        with ctx.Pool(workers, initializer=guard.be_nice) as pool:
            # imap keeps only a few tiles in flight; chunksize 1 lets the guard react fast
            for k, res in enumerate(pool.imap_unordered(_work, jobs, chunksize=1), 1):
                consume(res, k)
                # The guard sleeping in the parent stalls result collection;
                # workers block soon after, so the Pi gets to cool down.

    if not cats:
        log("no objects found")
        return None
    cat = {k: np.concatenate([c[k] for c in cats]) for k in cats[0]}
    scores, why, tags = score.score_diff(cat) if ref is not None else score.score(cat)
    order = np.argsort(-scores)
    order = _dedupe(order, cat, radius=max(overlap, 100))

    cutouts = {}
    for rank, i in enumerate(order[:top]):
        name = f"r{rank:03d}_y{int(cat['y'][i])}_x{int(cat['x'][i])}.png"
        viz.cutout_png(img.data, cat["y"][i], cat["x"][i], os.path.join(cut_dir, name),
                       ref=None if ref is None else ref.data)
        cutouts[int(i)] = name
    ov.save(os.path.join(outdir, "overview.png"),
            marks=[(cat["y"][i], cat["x"][i]) for i in order[:top]])

    seconds = time.time() - t_start
    db = store.connect(db_path or os.path.join(outdir, "astroeye.sqlite"))
    run_id = store.save_run(db, img.name, ref.name if ref else None, img.meta, img.shape, cat,
                            scores, why, tags, order, cutouts, seconds, peak_rss, g.max_temp)
    db.close()

    # Human-readable summary
    lines = [f"image: {img.name}", f"objects: {len(scores)}   time: {seconds:.1f}s   peak RAM: {peak_rss:.0f} MB"
             + (f"   max CPU temp: {g.max_temp:.0f} C" if g.max_temp else ""), "",
             "rank  score    y       x     area   elong  asym   snr   tags / most unusual feature"]
    for rank, i in enumerate(order[:top]):
        lines.append(f"{rank:4d} {scores[i]:6.1f} {cat['y'][i]:7.1f} {cat['x'][i]:7.1f} {cat['area'][i]:6.0f}"
                     f" {cat['elong'][i]:6.1f} {cat['asym'][i]:5.2f} {cat['peak_snr'][i]:6.0f}   {tags[i] or '-'} / {why[i]}")
    with open(os.path.join(outdir, "summary.txt"), "w") as f:
        f.write("\n".join(lines) + "\n")
    log("\n".join(lines[:12]))
    _G.clear()
    return dict(run_id=run_id, n=len(scores), seconds=seconds, peak_rss=peak_rss,
                top=[(float(cat["y"][i]), float(cat["x"][i]), tags[i]) for i in order[:top]])
