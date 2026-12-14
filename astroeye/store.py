"""Results go to one small SQLite file. Only results are written to the SD card."""
import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, started REAL, image TEXT, ref_image TEXT,
  meta TEXT, shape TEXT, n_objects INTEGER, seconds REAL, peak_rss_mb REAL, max_temp_c REAL);
CREATE TABLE IF NOT EXISTS objects(run_id INTEGER, rank INTEGER, y REAL, x REAL, area REAL, flux REAL,
  peak_snr REAL, elong REAL, theta REAL, sharpness REAL, offset REAL, asym REAL, sign INTEGER,
  score REAL, why TEXT, tags TEXT, cutout TEXT);
CREATE INDEX IF NOT EXISTS obj_score ON objects(run_id, score DESC);
"""


def connect(path):
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    return db


def save_run(db, image, ref_image, meta, shape, cat, scores, why, tags, order, cutouts,
             seconds, peak_rss, max_temp, keep_all=False):
    cur = db.execute(
        "INSERT INTO runs(started,image,ref_image,meta,shape,n_objects,seconds,peak_rss_mb,max_temp_c)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (time.time(), image, ref_image, json.dumps(meta), json.dumps(list(shape)),
         int(len(scores)), seconds, peak_rss, max_temp))
    run_id = cur.lastrowid
    # By default store only the interesting tail (top 1000) to keep the DB tiny.
    sel = order if keep_all else order[:1000]
    rows = []
    for rank, i in enumerate(sel):
        rows.append((run_id, rank, float(cat["y"][i]), float(cat["x"][i]), float(cat["area"][i]),
                     float(cat["flux"][i]), float(cat["peak_snr"][i]), float(cat["elong"][i]),
                     float(cat["theta"][i]), float(cat["sharpness"][i]), float(cat["offset"][i]),
                     float(cat["asym"][i]), int(cat["sign"][i]), float(scores[i]), why[i], tags[i], cutouts.get(int(i), "")))
    db.executemany("INSERT INTO objects VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    db.commit()
    return run_id
