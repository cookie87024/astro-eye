"""Turn what you marked Interesting into pictures and a shareable folder.

  python -m astroeye export results                 -> results/finds/

For every candidate labelled Interesting on the review page:
  - a full-resolution picture (the real pixels, no resampling, enlarged 2x),
  - a colour picture when the spot is in a Roman skycell that MAST also has in
    other filters (same skycell = same pixel grid, so the filters line up
    exactly): blue = shortest wavelength, green = middle, red = longest,
  - sky position (RA, Dec) from the image's own WCS and a link to the data at MAST.
It also writes finds.csv and a README.md gallery. The finds/ folder can be
pushed as-is to a GitHub repository: GitHub shows README.md with the pictures.

Colour needs the other filters' skycells (each ~100-400 MB, read from MAST
once per skycell and dropped right after), so it is the slow part; --no-colour
skips it.
"""
import csv
import os
import re
import sqlite3
import time

import numpy as np
from PIL import Image as PILImage

from . import viz

CELL = re.compile(r"(r\d{5}_p_v\d+)_(\d{3}[pm]\d{2}x\d{2}y\d{2})_(f\d{3})_coadd\.asdf$")
MAST_FILE = "https://mast.stsci.edu/search/roman_wfi/api/v0.1/retrieve_product?product_name={ds}/{name}"


def interesting(db_path):
    d = sqlite3.connect(db_path)
    d.row_factory = sqlite3.Row
    rows = [dict(r) for r in d.execute(
        """SELECT l.run_key, l.y, l.x, l.t, o.tags, o.score, r.image, r.meta
           FROM labels l JOIN runs r ON r.run_key = l.run_key
           LEFT JOIN objects o ON o.run_key = l.run_key AND abs(o.y - l.y) < 0.06 AND abs(o.x - l.x) < 0.06
           WHERE l.label = 1 AND l.run_key NOT IN (SELECT run_key FROM superseded)
           GROUP BY l.run_key, l.y, l.x ORDER BY r.image, l.t""")]
    d.close()
    return rows


def _cut(data, y, x, half):
    ny, nx = data.shape[-2:]
    y0, y1 = max(0, int(y) - half), min(ny, int(y) + half)
    x0, x1 = max(0, int(x) - half), min(nx, int(x) + half)
    return np.asarray(data[y0:y1, x0:x1], dtype=np.float32)


def _radec(img, y, x):
    """Sky position from the Roman file's gwcs (x, y order), or (None, None)."""
    try:
        w = img._closer.tree["roman"]["meta"]["wcs"]
        ra, dec = w(float(x), float(y))
        return float(ra), float(dec)
    except Exception:
        return None, None


def _filled(a):
    """Saturated star cores are NaN in Roman files: fill them for display so
    bright stars look like stars, not black (or oddly coloured) holes."""
    from .detect import fill_holes
    return fill_holes(a)[0]


def colour_png(chans, path, scale=2, soft=8.0):
    """chans: [blue, green, red] float arrays of one shape. Each filter is
    put on a 0-1 scale from its own sky level to its bright end, then all three
    get one shared asinh curve on their mean brightness (Lupton et al. 2004),
    so colours stay true in faint and bright parts alike."""
    from .detect import fill_holes
    n, sat = [], None
    for c in chans:
        c, m = fill_holes(c)
        sat = m if sat is None else (sat | m)
        lo, hi = np.nanpercentile(c, [1, 99.7])
        n.append(np.nan_to_num((c - lo) / max(hi - lo, 1e-12), nan=0.0).clip(0, None))
    n = np.stack(n[::-1], axis=-1)              # red, green, blue
    i = n.mean(axis=-1, keepdims=True)
    f = np.arcsinh(soft * i) / np.arcsinh(soft) / np.maximum(i, 1e-6)
    out = np.clip(n * f, 0, 1)
    out[sat] = 1.0          # saturated in any filter: white, not a false colour
    rgb = (out * 255).astype(np.uint8)[::-1]
    im = PILImage.fromarray(rgb, "RGB")
    im.resize((im.width * scale, im.height * scale), PILImage.NEAREST).save(path)


class _Colour:
    """Finds the same skycell in other filters at MAST and cuts the same spot."""

    def __init__(self, log):
        self.log = log
        self.mm = None

    def filters_for(self, cell):
        from astroquery.mast import MastMissions
        if self.mm is None:
            self.mm = MastMissions(mission="roman_wfi")
        t = self.mm.query_criteria(fileSetName=f"*_{cell}_*", limit=500, select_cols=["fileSetName"])
        by = {}
        for name in t["fileSetName"]:
            name = str(name)
            m = re.search(r"_(f\d{3})$", name)
            if m:
                by.setdefault(m.group(1), []).append(name)
        return {f: sorted(v) for f, v in sorted(by.items())}

    def cutouts(self, cell, spots, half, max_tries=3):
        """{filter: {spot index: array}}, trying up to max_tries visits per filter
        until each spot has real (non-NaN) pixels."""
        from .io import open_remote_roman
        out = {}
        for f, names in self.filters_for(cell).items():
            got = {}
            for ds in names[:max_tries]:
                todo = [i for i in range(len(spots)) if i not in got]
                if not todo:
                    break
                t0 = time.time()
                try:
                    with open_remote_roman(f"{ds}/{ds}_coadd.asdf") as img:
                        for i in todo:
                            c = _cut(img.data, spots[i][0], spots[i][1], half)
                            if np.isfinite(c).mean() > 0.5:
                                got[i] = c
                except Exception as e:
                    self.log(f"    {ds}: {type(e).__name__}: {e}")
                    continue
                self.log(f"    {f}: read {ds} ({time.time() - t0:.0f} s)")
            out[f] = got
        return out


def export(results, out=None, size=256, colour=True, log=print):
    from .io import open_any
    from .store import load_stamp
    db_path = os.path.join(results, "astroeye.sqlite")
    rows = interesting(db_path)
    out = out or os.path.join(results, "finds")
    os.makedirs(os.path.join(out, "img"), exist_ok=True)
    if not rows:
        log("nothing marked Interesting yet: label some on the review page first")
        return []
    half = size // 2
    log(f"{len(rows)} interesting finds -> {out}")
    by_image = {}
    for r in rows:
        by_image.setdefault(r["image"], []).append(r)
    colourer = _Colour(log) if colour else None
    # finds already exported (pictures on disk) are kept as they are: re-running
    # export, e.g. daily, only does the work for new picks
    old = {}
    try:
        with open(os.path.join(out, "finds.csv")) as fh:
            for f in csv.DictReader(fh):
                if f.get("picture") and os.path.exists(os.path.join(out, f["picture"])) \
                        and (f.get("filters") or not colour or not CELL.search(f["image"] + ".asdf")):
                    old[(f["image"], f["y"], f["x"])] = f
    except OSError:
        pass
    finds, done = [], []
    for image, group in by_image.items():
        base = os.path.basename(str(image)).split(".")[0]
        keep = [old[k] for r in group
                if (k := (base, str(round(r["y"], 1)), str(round(r["x"], 1)))) in old]
        done += keep
        group = [r for r in group if (base, str(round(r["y"], 1)), str(round(r["x"], 1))) not in old]
        if not group:
            continue
        log(f"  {base}: {len(group)} new finds")
        img = None
        try:
            img = open_any(image)
        except Exception as e:
            log(f"    cannot open the image ({type(e).__name__}); using the pixels kept at scan time")
        for r in group:
            tag = f"{base}_y{int(r['y'])}_x{int(r['x'])}"
            ds = base.rsplit("_", 1)[0] if base.endswith(("_coadd", "_cal")) else base
            f = dict(image=base, y=round(r["y"], 1), x=round(r["x"], 1), tags=r["tags"] or "",
                     ra="", dec="", picture="", colour="", filters="",
                     mast=MAST_FILE.format(ds=ds, name=os.path.basename(str(image))),
                     preview=MAST_FILE.format(ds=ds, name=ds + "_preview.png"))
            if img is not None:
                a = _cut(img.data, r["y"], r["x"], half)
                ra, dec = _radec(img, r["y"], r["x"])
                if ra is not None:
                    f["ra"], f["dec"] = f"{ra:.6f}", f"{dec:.6f}"
            else:
                with sqlite3.connect(db_path) as d:
                    st = load_stamp(d, r["run_key"], r["y"], r["x"])
                a = _cut(st[0], r["y"] - st[1], r["x"] - st[2], half) if st else None
            if a is not None and a.size:
                p = os.path.join("img", tag + ".png")
                a = _filled(a)
                viz.cutout_png(a, a.shape[0] // 2, a.shape[1] // 2, os.path.join(out, p),
                               half=max(a.shape) // 2 + 1, scale=2, lo_pct=1, hi_pct=99.8)
                f["picture"] = p
            f["_y"], f["_x"] = r["y"], r["x"]
            finds.append(f)
        if img is not None:
            img.close()
        m = CELL.search(str(image))
        if colourer and m:
            cell = m.group(2)
            mine = [f for f in finds if f["image"] == base]
            log(f"    colour: looking for skycell {cell} in other filters at MAST")
            try:
                cuts = colourer.cutouts(cell, [(f["_y"], f["_x"]) for f in mine], half)
            except Exception as e:
                log(f"    colour skipped: {type(e).__name__}: {e}")
                cuts = {}
            for i, f in enumerate(mine):
                have = [k for k in sorted(cuts) if i in cuts[k]]
                if len(have) < 3:
                    f["filters"] = "no colour (fewer than 3 filters here)" if cuts else ""
                    continue
                pick = [have[0], have[len(have) // 2], have[-1]]   # blue, green, red
                chans = [cuts[k][i] for k in pick]
                if len({c.shape for c in chans}) != 1:
                    continue
                p = os.path.join("img", f"{base}_y{int(f['_y'])}_x{int(f['_x'])}_rgb.png")
                colour_png(chans, os.path.join(out, p))
                f["colour"], f["filters"] = p, "/".join(x.upper() for x in pick)
    for f in finds:
        f.pop("_y"), f.pop("_x")
    new_images = {f["image"] for f in finds}
    finds = done + finds
    overviews = _overviews(results, db_path, out, finds, new_images, log)
    _write(out, finds, overviews)
    log(f"done: {out}/README.md, {out}/finds.csv and {sum(bool(f['picture']) for f in finds)} pictures"
        f" ({sum(bool(f['colour']) for f in finds)} in colour)")
    return finds


def _overviews(results, db_path, out, finds, new_images, log):
    """One picture per image: the whole image with every find circled in red
    and numbered as in README.md. Remade when an image gets new finds."""
    import glob
    import json
    import math
    made = {}
    with sqlite3.connect(db_path) as d:
        runs = d.execute("SELECT run_key, image, shape FROM runs").fetchall()
    for base in dict.fromkeys(f["image"] for f in finds):
        p = os.path.join("img", base + "_overview.jpg")
        if base not in new_images and os.path.exists(os.path.join(out, p)):
            made[base] = p
            continue
        for run_key, image, shape in runs[::-1]:
            if os.path.basename(str(image)).split(".")[0] != base:
                continue
            shape = json.loads(shape)
            f_ = max(1, math.ceil(max(shape) / 4000))
            hits = glob.glob(os.path.join(glob.escape(results), "**", f"overview_{run_key}.f32"), recursive=True)
            if not hits:
                continue
            small = np.memmap(hits[0], dtype=np.float32, mode="r",
                              shape=(shape[0] // f_, shape[1] // f_))
            nums = [(n, float(f["y"]), float(f["x"])) for n, f in enumerate(finds, 1) if f["image"] == base]
            viz.marked_overview(np.asarray(small), f_, [(y, x) for _, y, x in nums],
                                [n for n, _, _ in nums], os.path.join(out, p), width=2000)
            made[base] = p
            log(f"  overview with {len(nums)} finds marked: {p}")
            break
    return made


def _write(out, finds, overviews=None):
    cols = ["image", "y", "x", "ra", "dec", "tags", "filters", "picture", "colour", "mast", "preview"]
    with open(os.path.join(out, "finds.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, cols)
        w.writeheader()
        for f in finds:
            w.writerow({k: f[k] for k in cols})
    lines = ["# Astro eye finds", "",
             "Odd-looking things in public images from NASA's Nancy Grace Roman Space Telescope,",
             "found by [Astro eye](https://github.com/cookie87024/astro-eye) on a Raspberry Pi and",
             "picked by eye. Data: Roman WFI, public at [MAST](https://mast.stsci.edu).",
             f"Updated {time.strftime('%Y-%m-%d')}. Positions are pixel (y, x) in the file and sky RA/Dec (degrees, ICRS).",
             "These are candidates, not confirmed discoveries.", ""]
    for base, p in (overviews or {}).items():
        nums = ", ".join(str(n) for n, f in enumerate(finds, 1) if f["image"] == base)
        lines += [f"### `{base}`: finds {nums} circled in red", "", f"![{base} overview]({p})", ""]
    for n, f in enumerate(finds, 1):
        where = f"RA {f['ra']}, Dec {f['dec']}" if f["ra"] else "sky position not available"
        lines += [f"## {n}. {f['tags'] or 'untagged'}", "",
                  f"`{f['image']}` at y {f['y']}, x {f['x']} · {where} · [whole-image preview]({f['preview']}) · [data file at MAST]({f['mast']})", ""]
        pics = []
        if f["picture"]:
            pics.append(f"![{f['image']} y{f['y']} x{f['x']}]({f['picture']})")
        if f["colour"]:
            pics.append(f"![colour {f['filters']}]({f['colour']})")
        if pics:
            lines += [" ".join(pics), ""]
        if f["colour"]:
            lines += [f"Colour: blue/green/red = {f['filters']}.", ""]
    with open(os.path.join(out, "README.md"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
