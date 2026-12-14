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
  score REAL, why TEXT, tags TEXT, cutout TEXT);
CREATE INDEX IF NOT EXISTS obj_score ON objects(run_key, score DESC);
"""


def connect(path):
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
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
             int(cat["sign"][i]), float(scores[i]), why[i], tags[i], cutouts.get(int(i), ""))
            for i in order]
    db.executemany("INSERT INTO objects VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    # committed together with mark_sector


def top_objects(db, run_key, n):
    return [dict(r) for r in db.execute(
        "SELECT * FROM objects WHERE run_key=? ORDER BY score DESC LIMIT ?", (run_key, n))]


def save_run(db, run_key, image, ref_image, meta, shape, plan, seconds, peak_rss,
             system_peak, max_temp):
    db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?,?)",
               (run_key, time.time(), image, ref_image, json.dumps(meta), json.dumps(list(shape)),
                json.dumps(plan), seconds, peak_rss, system_peak, max_temp))
    db.commit()
