"""Full-resolution, sector-by-sector hunt.

For each sector (sized by budget.make_plan to fit this machine):
  1. read the sector (+ a small margin) at full resolution into RAM,
  2. fork a pool of workers that share it and analyse its tiles in parallel,
     never more tiles in flight than workers, with a RAM/temperature check
     before every tile,
  3. score the sector's objects, save the best ones + cutouts,
  4. mark the sector done (so a crash or power cut resumes from here),
  5. free everything and move on.
At the end all sectors' candidates are ranked together.
"""
import gc
import hashlib
import json
import math
import multiprocessing as mp
import os
import sys
import time
from collections import deque

import numpy as np

from . import budget, detect, guard, score, store, viz
from .io import is_mast_uri, read_window

_G = {}  # current sector, shared with forked workers (copy-on-write)
_SHM = {}  # spawn mode: shared-memory segment this worker is attached to


def mp_mode():
    """'fork' on Linux (workers inherit the sector for free). 'spawn' on Windows
    and macOS, where each sector is put in shared memory instead.
    Override with the environment variable ASTROEYE_MP=fork|spawn."""
    want = os.environ.get("ASTROEYE_MP", "").lower()
    if want in ("fork", "spawn"):
        return want
    if sys.platform.startswith("linux") and "fork" in mp.get_all_start_methods():
        return "fork"
    return "spawn"


def _attach(name, shape):
    from multiprocessing import shared_memory
    if _SHM.get("name") != name:
        old = _SHM.pop("shm", None)
        if old is not None:
            old.close()
        try:
            shm = shared_memory.SharedMemory(name=name, track=False)   # Python 3.13+
        except TypeError:
            shm = shared_memory.SharedMemory(name=name)
        _SHM.update(name=name, shm=shm, arr=np.ndarray(shape, np.float32, buffer=shm.buf))
    return _SHM["arr"]


def _tile_job(args):
    y0, y1, x0, x1, core, opts = args
    if "shm" in opts:   # spawn mode (Windows/macOS)
        s = _attach(opts["shm"], opts["shape"])
        sy0, sx0 = opts["sy0"], opts["sx0"]
    else:               # fork mode (Linux): inherited from the parent
        s, sy0, sx0 = _G["sector"], _G["sy0"], _G["sx0"]
    t = s[y0 - sy0: y1 - sy0, x0 - sx0: x1 - sx0]
    cat = detect.find_objects(np.array(t, dtype=np.float32), y0, x0, core,
                              nsigma=opts["nsigma"], min_area=opts["min_area"],
                              signed=opts["signed"])
    return cat, guard.rss_mb()


def _sector_grid(shape, sector):
    ny, nx = shape
    for sy in range(0, ny, sector):
        for sx in range(0, nx, sector):
            yield sy, min(sy + sector, ny), sx, min(sx + sector, nx)


def _tiles_in(core, tile, overlap, shape):
    cy0, cy1, cx0, cx1 = core
    ny, nx = shape
    for ty in range(cy0, cy1, tile):
        for tx in range(cx0, cx1, tile):
            c = (ty, min(ty + tile, cy1), tx, min(tx + tile, cx1))
            yield (max(0, c[0] - overlap), min(ny, c[1] + overlap),
                   max(0, c[2] - overlap), min(nx, c[3] + overlap), c)


def _dedupe(order, cat, radius):
    """Push candidates right next to a better-ranked one to the end
    (a long streak cut by a tile edge, debris around a galaxy...)."""
    head, tail, kept = [], [], []
    for i in order[:2000]:
        y, x = cat["y"][i], cat["x"][i]
        if any((y - ky) ** 2 + (x - kx) ** 2 < radius ** 2 for ky, kx in kept):
            tail.append(i)
        else:
            head.append(i)
            kept.append((y, x))
    return np.array(head + tail + list(order[2000:]), dtype=int)


class _Limiter:
    """System-wide RAM and temperature gate, checked before each tile starts."""

    def __init__(self, ram_cap_mb, hot_c, total_mb, log):
        self.cap, self.total, self.log = ram_cap_mb, total_mb, log
        self.g = guard.ResourceGuard(hot_c=hot_c, log=log, min_free_mb=0)
        self.peak_used = 0.0
        self.waits = 0
        # With --pretend-ram-mb the plan counts other programs as using
        # total - min(available, total), usually 0 on a big machine. Measure
        # the same way, or the real machine's own use (several GB on a
        # Windows CI runner) counts against the pretend cap. On a real Pi,
        # without pretending, this offset is 0.
        tot, avail = budget.system_ram_mb()
        self.offset = (tot - avail) - (total_mb - min(avail, total_mb))

    def used_mb(self):
        tot, avail = budget.system_ram_mb()
        return tot - avail - self.offset

    def ok_to_start(self):
        used = self.used_mb()
        self.peak_used = max(self.peak_used, used)
        return used < self.cap

    def temp_check(self):
        self.g.check()


STAMP_HALF = 48   # stamps cover the review page's 'normal', 'close' and 'very close' zoom


def run(img, outdir, ref=None, workers=None, tile=None, sector=None, overlap=64, nsigma=5.0,
        min_area=5, top=30, stamps=50, per_sector_keep=500, db_path=None, log=print, hot_c=75.0,
        max_ram=0.90, max_cpu=0.90, total_mb=None, resume=True, version=""):
    os.makedirs(os.path.join(outdir, "cutouts"), exist_ok=True)
    t_start = time.time()
    cpu0 = guard.cpu_snapshot()
    shape = img.shape
    if ref is not None and ref.shape != shape:
        raise ValueError(f"difference mode needs the same pixel grid: {shape} vs {ref.shape}")

    # --- 1. measure what a tile really costs here, then plan ---
    cy, cx = shape[0] // 2, shape[1] // 2
    h = min(512, shape[0] // 2, shape[1] // 2)
    t_read = time.time()
    sample = read_window(img, cy - h, cy + h, cx - h, cx + h)   # first read: fetch + decompress
    acct = dict(read_s=time.time() - t_read, tiles=0, sectors_run=0)
    bpp = budget.calibrate_bytes_per_px(np.nan_to_num(sample), nsigma)
    del sample
    sector_bpp = 8.0 * (2 if ref is not None else 1) + 4.0
    mode = mp_mode()
    if mode == "spawn":
        sector_bpp += 4.0   # the sector is copied into shared memory
    # (compressed ASDF arrays were decompressed whole by the sample read above,
    #  so the free-RAM figure the plan uses already accounts for them)
    plan = budget.make_plan(shape, bpp, max_ram, max_cpu, workers, tile, sector, overlap,
                            bytes_per_px_sector=sector_bpp, total_mb=total_mb)
    log(budget.Plan.describe(plan, shape) + f"  (measured {bpp:.0f} bytes/pixel per tile)")
    tot_mb, _ = budget.system_ram_mb()
    lim = _Limiter(plan.ram_cap_mb, hot_c, total_mb or tot_mb, log)

    # --- bookkeeping: DB, resume key, overview canvas ---
    db = store.connect(db_path or os.path.join(outdir, "astroeye.sqlite"))
    key_src = json.dumps([img.name, None if ref is None else ref.name, shape, plan.sector,
                          nsigma, min_area, version])
    run_key = hashlib.sha1(key_src.encode()).hexdigest()[:12]
    done = store.done_sectors(db, run_key) if resume else set()
    ov_f = max(1, math.ceil(max(shape) / 4000))          # overview <= 4000 px wide
    ov_path = os.path.join(outdir, f"overview_{run_key}.f32")
    ov_shape = (shape[0] // ov_f, shape[1] // ov_f)
    ov = np.memmap(ov_path, dtype=np.float32, mode="r+" if os.path.exists(ov_path) else "w+",
                   shape=ov_shape)

    sectors = list(_sector_grid(shape, plan.sector))
    signed = ref is not None
    opts = dict(nsigma=nsigma, min_area=min_area, signed=signed)
    peak_rss = 0.0
    if done:
        log(f"resuming: {len(done)}/{len(sectors)} sectors already done")

    pool = None
    if plan.workers > 1:
        # fork: a fresh pool per sector inherits the sector for free.
        # spawn: one pool for the whole run (starting Python workers is slow on
        # Windows); each sector is handed over through shared memory.
        if mode == "spawn":
            pool = mp.get_context("spawn").Pool(plan.workers, initializer=guard.be_nice)
    try:
        return _run_sectors(**locals())
    finally:
        if pool is not None:
            pool.terminate()
            pool.join()


def _run_sectors(img, outdir, ref, top, stamps, per_sector_keep, log, overlap, shape, plan, lim, db,
                 run_key, done, ov_f, ov, ov_shape, sectors, signed, opts, peak_rss, t_start,
                 bpp, mode, pool, acct, cpu0, total_mb, **_):
    from multiprocessing import shared_memory
    for si, core in enumerate(sectors, 1):
        if core in done:
            continue
        ts = time.time()
        # --- 2. read the sector (+margin) at full resolution ---
        sy0, sy1 = max(0, core[0] - overlap), min(shape[0], core[1] + overlap)
        sx0, sx1 = max(0, core[2] - overlap), min(shape[1], core[3] + overlap)
        tr = time.time()
        data = read_window(img, sy0, sy1, sx0, sx1)
        if ref is not None:
            data -= read_window(ref, sy0, sy1, sx0, sx1)
        acct["read_s"] += time.time() - tr
        _G.update(sector=data, sy0=sy0, sx0=sx0)
        shm = None
        sopts = opts
        if pool is not None and mode == "spawn":
            shm = shared_memory.SharedMemory(create=True, size=max(1, data.nbytes))
            shared = np.ndarray(data.shape, np.float32, buffer=shm.buf)
            shared[...] = data
            data = shared
            sopts = dict(opts, shm=shm.name, shape=data.shape, sy0=sy0, sx0=sx0)

        # --- 3. parallel tiles, bounded in-flight, gated by RAM/temperature ---
        jobs = [(*t, sopts) for t in _tiles_in(core, plan.tile, overlap, shape)]
        acct["tiles"] += len(jobs)
        acct["sectors_run"] += 1
        cats = []
        if plan.workers <= 1 or len(jobs) == 1:
            for j in jobs:
                while not lim.ok_to_start():
                    gc.collect(); time.sleep(0.5); lim.waits += 1
                lim.temp_check()
                c, rss = _tile_job(j)
                peak_rss = max(peak_rss, rss or 0)
                if c is not None:
                    cats.append(c)
        else:
            spool = pool or mp.get_context("fork").Pool(plan.workers, initializer=guard.be_nice)
            try:
                queue, pending = deque(jobs), deque()
                while queue or pending:
                    # start tiles while there is a free worker AND RAM under the cap
                    while queue and len(pending) < plan.workers:
                        if not lim.ok_to_start():
                            if pending:
                                break          # wait for a running tile to free RAM
                            gc.collect(); time.sleep(0.5); lim.waits += 1
                            continue
                        lim.temp_check()
                        pending.append(spool.apply_async(_tile_job, (queue.popleft(),)))
                    if pending:
                        c, rss = pending.popleft().get()
                        peak_rss = max(peak_rss, rss or 0)
                        if c is not None:
                            cats.append(c)
            finally:
                if spool is not pool:   # per-sector fork pool
                    spool.terminate()
                    spool.join()
        peak_rss = max(peak_rss, guard.rss_mb() or 0)
        lim.ok_to_start()  # sample system RAM once more

        # --- 4. overview pixels for this sector ---
        f = ov_f
        sub = data[core[0] - sy0: core[1] - sy0, core[2] - sx0: core[3] - sx0]
        hy, hx = sub.shape[0] // f, sub.shape[1] // f
        if hy and hx:
            with np.errstate(all="ignore"):
                blk = np.nanmean(sub[: hy * f, : hx * f].reshape(hy, f, hx, f), axis=(1, 3))
            oy, ox = core[0] // f, core[2] // f
            hy, hx = min(hy, ov_shape[0] - oy), min(hx, ov_shape[1] - ox)
            ov[oy: oy + hy, ox: ox + hx] = blk[:hy, :hx]

        # --- 5. score this sector, keep its best, cut out while still in RAM ---
        n_obj = 0
        if cats:
            cat = {k: np.concatenate([c[k] for c in cats]) for k in cats[0]}
            n_obj = len(cat["area"])
            scores, why, tags = score.score_diff(cat) if signed else score.score(cat)
            order = _dedupe(np.argsort(-scores), cat, radius=max(overlap, 100))[:per_sector_keep]
            cut = {}
            rd = read_window(ref, sy0, sy1, sx0, sx1) if ref is not None else None
            for i in order[:top]:
                name = f"s{si:04d}_y{int(cat['y'][i])}_x{int(cat['x'][i])}.png"
                ly, lx = cat["y"][i] - sy0, cat["x"][i] - sx0
                if rd is not None:
                    viz.cutout_png(data + rd, ly, lx, os.path.join(outdir, "cutouts", name), ref=rd)
                else:
                    viz.cutout_png(data, ly, lx, os.path.join(outdir, "cutouts", name))
                cut[int(i)] = name
            for i in (order[:stamps] if rd is None else []):
                ly, lx = int(cat["y"][i]) - sy0, int(cat["x"][i]) - sx0
                a0, b0 = max(0, ly - STAMP_HALF), max(0, lx - STAMP_HALF)
                st = data[a0: ly + STAMP_HALF, b0: lx + STAMP_HALF]
                store.save_stamp(db, run_key, cat["y"][i], cat["x"][i], a0 + sy0, b0 + sx0, st)
            store.save_objects(db, run_key, si, cat, scores, why, tags, order, cut)
            del rd
        store.mark_sector(db, run_key, core, n_obj, time.time() - ts)
        ov.flush()
        temp = guard.cpu_temp_c()
        log(f"  sector {si}/{len(sectors)} {core}: {n_obj} objects, {time.time()-ts:.1f}s, "
            f"system RAM {lim.used_mb():.0f}/{lim.total:.0f} MB (cap {lim.cap:.0f})"
            + (f", cpu {temp:.0f} C" if temp else ""))
        _G.clear()
        del data, cats, sub
        if shm is not None:
            del shared
            gc.collect()
            shm.close()
            shm.unlink()
        gc.collect()

    # --- 6. rank everything together ---
    seconds = time.time() - t_start
    rows = store.top_objects(db, run_key, top)
    busy = guard.cpu_busy_pct(cpu0, guard.cpu_snapshot())
    stats = dict(machine=guard.machine_info(), pretend_ram_mb=total_mb,
                 source="mast" if is_mast_uri(img.name) else "local",
                 pixels=int(shape[0]) * int(shape[1]), sectors=len(sectors),
                 sectors_run=acct["sectors_run"], resumed=bool(done), tiles=acct["tiles"],
                 read_s=round(acct["read_s"], 2), cpu_busy_pct=None if busy is None else round(busy, 1),
                 ram_waits=lim.waits, temp_pause_s=round(lim.g.paused_s, 1),
                 ram_total_mb=round(lim.total), throttled=guard.throttled())
    store.save_run(db, run_key, img.name, ref.name if ref is not None else None, img.meta, shape,
                   dict(workers=plan.workers, tile=plan.tile, sector=plan.sector,
                        bytes_per_px=round(bpp)), seconds, peak_rss, lim.peak_used,
                   lim.g.max_temp, stats)
    db.close()
    viz.save_overview(np.asarray(ov), os.path.join(outdir, "overview.png"), ov_f,
                      marks=[(r["y"], r["x"]) for r in rows])
    lines = [f"image: {img.name}  ({shape[0]}x{shape[1]} px, full resolution)",
             budget.Plan.describe(plan, shape),
             f"time: {seconds:.1f}s   biggest process RSS: {peak_rss:.0f} MB (counts shared pages)   "
             f"system RAM peak: {lim.peak_used:.0f}/{lim.total:.0f} MB "
             f"({100*lim.peak_used/lim.total:.0f}%)"
             + (f"   max CPU temp: {lim.g.max_temp:.0f} C" if lim.g.max_temp else "")
             + (f"   CPU busy: {busy:.0f}%" if busy is not None else ""), "",
             "rank  score    y        x       area   elong  asym   snr   tags / most unusual feature"]
    for k, r in enumerate(rows):
        lines.append(f"{k:4d} {r['score']:6.1f} {r['y']:8.1f} {r['x']:8.1f} {r['area']:6.0f} "
                     f"{r['elong']:6.1f} {r['asym']:5.2f} {r['peak_snr']:6.0f}   "
                     f"{r['tags'] or '-'} / {r['why']}   {r['cutout']}")
    with open(os.path.join(outdir, "summary.txt"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    log("\n".join(lines[:14]))
    return dict(run_key=run_key, seconds=seconds, peak_rss=peak_rss, plan=plan,
                system_peak_mb=lim.peak_used, total_mb=lim.total,
                n=sum(1 for _ in rows), top=[(r["y"], r["x"], r["tags"]) for r in rows])
