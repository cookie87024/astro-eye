"""Results go to one small SQLite file. Only results are written to the SD card.

Sectors are checkpointed: if the Pi crashes or loses power, re-running the
same command skips the sectors already done.
"""
import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(run_key TEXT, finished REAL, image TEXT, ref_image TEXT,
  meta TEXT, shape TEXT, plan TEXT, seconds REAL, peak_rss_mb REAL, system_peak_mb REAL,
  max_temp_c REAL);
CREATE TABLE IF NOT EXISTS sectors(run_key TEXT, y0 INT, y1 INT, x0 INT, x1 INT,
  n_objects INT, seconds REAL, PRIMARY KEY(run_key, y0, x0));
CREATE TABLE IF NOT EXISTS objects(run_key TEXT, sector INT, y REAL, x REAL, area REAL,
  flux REAL, peak_snr REAL, elong REAL, theta REAL, asym REAL, npeaks INT, sign INT,
  score REAL, why TEXT, tags TEXT, cutout TEXT,
  a REAL, b REAL, offset REAL, sharpness REAL, cover REAL, cover_flux REAL, gini REAL,
  blendiness REAL, centre_on INT);
CREATE TABLE IF NOT EXISTS superseded(run_key TEXT PRIMARY KEY, by_run_key TEXT, t REAL);
CREATE TABLE IF NOT EXISTS labels(run_key TEXT, y REAL, x REAL, label INT, t REAL,
  PRIMARY KEY(run_key, y, x));
CREATE TABLE IF NOT EXISTS stamps(run_key TEXT, y REAL, x REAL, y0 INT, x0 INT, ny INT, nx INT,
  zero REAL, scale REAL, data BLOB, PRIMARY KEY(run_key, y, x));
CREATE INDEX IF NOT EXISTS obj_score ON objects(run_key, score DESC);
"""


EXTRA = ["a", "b", "offset", "sharpness", "cover", "cover_flux", "gini", "blendiness", "centre_on", "saturated"]


def connect(path):
    db = sqlite3.connect(path, timeout=30)
    db.executescript(SCHEMA)
    have = {r[1] for r in db.execute("PRAGMA table_info(objects)")}
    for c in EXTRA:   # upgrade databases made by v0.3
        if c not in have:
            db.execute(f"ALTER TABLE objects ADD COLUMN {c} REAL")
    if "stats" not in {r[1] for r in db.execute("PRAGMA table_info(runs)")}:
        db.execute("ALTER TABLE runs ADD COLUMN stats TEXT")   # v0.9.2: speed/CPU/machine, JSON
    db.row_factory = sqlite3.Row
    return db


def done_sectors(db, run_key):
    return {(r["y0"], r["y1"], r["x0"], r["x1"]) for r in
            db.execute("SELECT y0,y1,x0,x1 FROM sectors WHERE run_key=?", (run_key,))}


def mark_sector(db, run_key, core, n, seconds):
    db.execute("INSERT OR REPLACE INTO sectors VALUES(?,?,?,?,?,?,?)",
               (run_key, *[int(c) for c in core], int(n), seconds))
    db.commit()


def save_objects(db, run_key, sector, cat, scores, why, tags, order, cutouts):
    db.execute("DELETE FROM objects WHERE run_key=? AND sector=?", (run_key, sector))
    rows = [(run_key, sector, float(cat["y"][i]), float(cat["x"][i]), float(cat["area"][i]),
             float(cat["flux"][i]), float(cat["peak_snr"][i]), float(cat["elong"][i]),
             float(cat["theta"][i]), float(cat["asym"][i]), int(cat["npeaks"][i]),
             int(cat["sign"][i]), float(scores[i]), why[i], tags[i], cutouts.get(int(i), ""),
             *[float(cat[c][i]) for c in EXTRA])
            for i in order]
    cols = ("run_key,sector,y,x,area,flux,peak_snr,elong,theta,asym,npeaks,sign,score,why,tags,cutout,"
            + ",".join(EXTRA))
    db.executemany(f"INSERT INTO objects({cols}) VALUES({','.join('?' * (16 + len(EXTRA)))})", rows)
    # committed together with mark_sector


def save_stamp(db, run_key, y, x, y0, x0, arr):
    """Keep the pixels around a top candidate (float16, zlib) so the review
    page can draw it later even when the image itself is gone (streamed from
    MAST, or downloaded to the RAM disk and deleted)."""
    import zlib
    import numpy as np
    a = np.asarray(arr, dtype=np.float32)
    fin = np.isfinite(a)
    zero = float(np.median(a[fin])) if fin.any() else 0.0
    scale = float(np.abs(a[fin] - zero).max()) if fin.any() else 1.0
    scale = scale if scale > 0 else 1.0
    # rescaled to -1..1 first: float16 then keeps ~3 digits whatever the units
    h = np.ascontiguousarray((a - zero) / scale, dtype=np.float16)
    db.execute("INSERT OR REPLACE INTO stamps VALUES(?,?,?,?,?,?,?,?,?,?)",
               (run_key, round(float(y), 1), round(float(x), 1), int(y0), int(x0),
                h.shape[0], h.shape[1], zero, scale, zlib.compress(h.tobytes(), 6)))


def load_stamp(db, run_key, y, x):
    """(array, y0, x0) or None."""
    import zlib
    import numpy as np
    r = db.execute("SELECT y0, x0, ny, nx, zero, scale, data FROM stamps WHERE run_key=? AND y=? AND x=?",
                   (run_key, round(float(y), 1), round(float(x), 1))).fetchone()
    if r is None:
        return None
    a = np.frombuffer(zlib.decompress(r[6]), dtype=np.float16).reshape(r[2], r[3])
    return a.astype(np.float32) * r[5] + r[4], r[0], r[1]


def top_objects(db, run_key, n):
    return [dict(r) for r in db.execute(
        "SELECT * FROM objects WHERE run_key=? ORDER BY score DESC LIMIT ?", (run_key, n))]


def save_run(db, run_key, image, ref_image, meta, shape, plan, seconds, peak_rss,
             system_peak, max_temp, stats=None):
    db.execute("INSERT INTO runs(run_key, finished, image, ref_image, meta, shape, plan, seconds, "
               "peak_rss_mb, system_peak_mb, max_temp_c, stats) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (run_key, time.time(), image, ref_image, json.dumps(meta), json.dumps(list(shape)),
                json.dumps(plan), seconds, peak_rss, system_peak, max_temp,
                json.dumps(stats) if stats else None))
    db.commit()


def supersede(db, old_key, new_key, match_px=3.0):
    """A newer version of the same image was analysed: hide the old run's
    candidates and carry your labels over to the matching new objects."""
    import time as _t
    db.execute("INSERT OR REPLACE INTO superseded VALUES(?,?,?)", (old_key, new_key, _t.time()))
    for lab in db.execute("SELECT y, x, label FROM labels WHERE run_key=?", (old_key,)).fetchall():
        y, x, label = lab[0], lab[1], lab[2]
        m = db.execute("SELECT y, x FROM objects WHERE run_key=? AND abs(y-?)<=? AND abs(x-?)<=? "
                       "ORDER BY (y-?)*(y-?)+(x-?)*(x-?) LIMIT 1",
                       (new_key, y, match_px, x, match_px, y, y, x, x)).fetchone()
        if m:
            db.execute("INSERT OR IGNORE INTO labels VALUES(?,?,?,?,?)",
                       (new_key, round(m[0], 1), round(m[1], 1), label, _t.time()))
    db.commit()
