"""Autonomous mode: keep analysing every public Roman image, forever.

  python -m astroeye auto results            (or as a systemd service, see deploy/)

Cycle:
  1. Every `check_days` (default 1, i.e. daily) ask MAST which Roman WFI products exist.
     New products are queued. Products whose listing changed since we analysed
     them (MAST reprocessed them, e.g. commissioning data was re-run with
     romancal 1.2.0) are queued again as a NEW VERSION.
  2. Work through the queue, biggest/most-processed images first:
     L3 mosaics (skycells) before L2 single-detector images, larger files first.
     Each is read straight from MAST and analysed sector by sector.
  3. When a new version is done, the old version's candidates are hidden in the
     review page and your labels are carried over to the matching new objects.
  4. Sleep until the next check. Everything is in SQLite, so a reboot or power
     cut just continues where it stopped.

GUESSES (could not be tested from the cloud machine that wrote this, MAST was
blocked there; check the log on the Pi):
  - searching by `program` id works for mission 'roman_wfi' (astroquery's own
    tests use program=..., pass_id=...),
  - which product names are L3 / L2 (see LEVEL_RULES),
  - which listing fields change when a product is reprocessed (we fingerprint
    every product field except 'access', plus dataset fields that look like
    dates or versions).
"""
import hashlib
import json
import os
import re
import sqlite3
import time
import traceback

SCHEMA = """
CREATE TABLE IF NOT EXISTS archive(uri TEXT PRIMARY KEY, dataset TEXT, program INT, level INT,
  size INT, fingerprint TEXT, status TEXT, first_seen REAL, last_seen REAL,
  done_fingerprint TEXT, done_at REAL, run_key TEXT, tries INT DEFAULT 0, error TEXT,
  meta TEXT);
CREATE TABLE IF NOT EXISTS auto_state(k TEXT PRIMARY KEY, v TEXT);
"""

# (priority, regex on lowercase filename). Lower priority number = analysed first.
LEVEL_RULES = [
    (0, r"(coadd|mosaic|skycell|_i2d|_l3)"),     # L3 mosaics: biggest, deepest images
    (1, r"_cal\.(asdf|fits)$"),                    # L2 calibrated single-detector images
]
SKIP = r"(uncal|_cat\.|\.parquet$|_segm|guide|_gw|face|\.csv$|\.json$|\.txt$|\.png$|\.jpg$)"
VERSIONISH = re.compile(r"(date|time|vers|proc|modif|revision|build|cal_)", re.I)


def level_of(filename):
    f = filename.lower()
    if re.search(SKIP, f) or not f.endswith((".asdf", ".fits", ".fits.gz")):
        return None
    for prio, rx in LEVEL_RULES:
        if re.search(rx, f):
            return prio
    return None


def fingerprint(prod, dataset_row=None):
    keep = {k: str(v) for k, v in prod.items() if k.lower() != "access"}
    if dataset_row:
        keep.update({"ds_" + k: str(v) for k, v in dataset_row.items() if VERSIONISH.search(k)})
    return hashlib.sha1(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]


class MastArchive:
    """The real archive. Same 3 methods as the fake one used in tests."""

    def __init__(self, mission="roman_wfi", pause=0.5, log=print):
        from astroquery.mast import MastMissions
        self.mm = MastMissions(mission=mission)
        self.mission, self.pause, self.log = mission, pause, log

    def datasets(self, program):
        rows, offset = [], 0
        while True:
            t = self.mm.query_criteria(program=program, limit=5000, offset=offset)
            time.sleep(self.pause)
            if t is None or len(t) == 0:
                break
            rows += [{c: t[c][i] for c in t.colnames} for i in range(len(t))]
            if len(t) < 5000:
                break
            offset += 5000
        return rows

    def products(self, dataset_rows):
        kwd = self.mm.get_dataset_kwd()
        ids = [str(r[kwd]) for r in dataset_rows]
        out = []
        for i in range(0, len(ids), 200):
            t = self.mm.get_product_list(ids[i:i + 200])
            time.sleep(self.pause)
            out += [{c: t[c][j] for c in t.colnames} for j in range(len(t))]
        return kwd, out

    def open(self, uri):
        from .io import open_remote_roman
        return open_remote_roman(uri, mission=self.mission)


class Auto:
    def __init__(self, results, archive, programs, check_days=1.0, scan_kwargs=None,
                 log=print, clock=time.time, sleep=time.sleep, max_tries=3):
        self.results, self.archive, self.programs = results, archive, list(programs)
        self.check_s = check_days * 86400
        self.scan_kwargs = scan_kwargs or {}
        self.log, self.clock, self.sleep, self.max_tries = log, clock, sleep, max_tries
        os.makedirs(results, exist_ok=True)
        self.db_path = os.path.join(results, "astroeye.sqlite")
        from . import store
        store.connect(self.db_path).close()       # make sure result tables exist
        self.db = sqlite3.connect(self.db_path, timeout=60)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ---------- state ----------
    def _get(self, k, default=None):
        r = self.db.execute("SELECT v FROM auto_state WHERE k=?", (k,)).fetchone()
        return r[0] if r else default

    def _set(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO auto_state VALUES(?,?)", (k, str(v)))
        self.db.commit()

    # ---------- 1. discover ----------
    def discover(self):
        now = self.clock()
        seen, new, changed = set(), 0, 0
        for pid in self.programs:
            try:
                ds = self.archive.datasets(pid)
            except Exception as e:
                self.log(f"[auto] program {pid}: search failed: {e}")
                continue
            if not ds:
                continue
            kwd, prods = self.archive.products(ds)
            by_id = {str(r.get(kwd)): r for r in ds}
            for p in prods:
                fn = str(p.get("filename", p.get("uri", "")))
                lvl = level_of(fn)
                if lvl is None or str(p.get("access", "PUBLIC")).upper() != "PUBLIC":
                    continue
                uri = str(p.get("uri", fn))
                seen.add(uri)
                fp = fingerprint(p, by_id.get(str(p.get("dataset", ""))))
                size = int(p.get("size", 0) or 0)
                row = self.db.execute("SELECT * FROM archive WHERE uri=?", (uri,)).fetchone()
                if row is None:
                    self.db.execute(
                        "INSERT INTO archive(uri,dataset,program,level,size,fingerprint,status,first_seen,"
                        "last_seen,meta) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (uri, str(p.get("dataset", "")), int(pid), lvl, size, fp, "queued", now, now,
                         json.dumps({k: str(v) for k, v in p.items()})))
                    new += 1
                else:
                    status = row["status"]
                    if row["done_fingerprint"] and fp != row["done_fingerprint"]:
                        status, changed = "new_version", changed + 1
                    elif status == "withdrawn":
                        status = "queued" if not row["done_fingerprint"] else "done"
                    self.db.execute("UPDATE archive SET fingerprint=?, size=?, last_seen=?, status=?, "
                                    "tries=CASE WHEN ?='new_version' THEN 0 ELSE tries END WHERE uri=?",
                                    (fp, size, now, status, status, uri))
        # give files that failed 3 times another chance each check cycle
        self.db.execute("UPDATE archive SET tries=0 WHERE status='failed'")
        # products that vanished from MAST listings
        gone = 0
        for r in self.db.execute("SELECT uri, program FROM archive WHERE status!='withdrawn'").fetchall():
            if r["program"] in self.programs and r["uri"] not in seen:
                self.db.execute("UPDATE archive SET status='withdrawn' WHERE uri=?", (r["uri"],))
                gone += 1
        self.db.commit()
        self._set("last_check", now)
        self.log(f"[auto] checked {len(self.programs)} programs: {len(seen)} usable products, "
                 f"{new} new, {changed} new versions, {gone} withdrawn")
        return new, changed

    # ---------- 2. process ----------
    def next_item(self):
        return self.db.execute(
            "SELECT * FROM archive WHERE status IN ('queued','new_version','failed') AND tries<? "
            "ORDER BY CASE status WHEN 'new_version' THEN 0 ELSE 1 END, level, size DESC, first_seen "
            "LIMIT 1", (self.max_tries,)).fetchone()

    def process(self, item):
        from .pipeline import run
        uri, fp = item["uri"], item["fingerprint"]
        label = "NEW VERSION of " if item["status"] == "new_version" else ""
        self.log(f"[auto] {label}{uri} (level {'L3' if item['level'] == 0 else 'L2'}, "
                 f"{(item['size'] or 0) / 1e6:.0f} MB)")
        self.db.execute("UPDATE archive SET status='running', tries=tries+1 WHERE uri=?", (uri,))
        self.db.commit()
        out = os.path.join(self.results, f"p{item['program']}", os.path.basename(uri).split(".")[0])
        try:
            with self.archive.open(uri) as img:
                res = run(img, out, db_path=self.db_path, log=self.log, version=fp, **self.scan_kwargs)
            new_key = res["run_key"] if res else None
            old_key = item["run_key"]
            if old_key and new_key and old_key != new_key:
                from . import store
                db = store.connect(self.db_path)
                store.supersede(db, old_key, new_key)
                db.close()
                self.log(f"[auto] old version's candidates hidden, labels carried over")
            self.db.execute("UPDATE archive SET status='done', done_fingerprint=?, done_at=?, run_key=?, "
                            "error=NULL WHERE uri=?", (fp, self.clock(), new_key, uri))
        except Exception as e:
            self.log(f"[auto] FAILED {uri}: {e}")
            self.db.execute("UPDATE archive SET status='failed', error=? WHERE uri=?",
                            (traceback.format_exc()[-2000:], uri))
            self.db.commit()
            self.sleep(120)   # network hiccup? don't hammer MAST
        self.db.commit()

    # ---------- 3. loop ----------
    def due(self):
        return self.clock() - float(self._get("last_check", 0)) >= self.check_s

    def step(self):
        """Do one unit of work. Returns False when idle (nothing queued, check not due)."""
        if self.due():
            self.discover()
            return True
        item = self.next_item()
        if item is not None:
            self.process(item)
            return True
        return False

    def run_forever(self):
        self.db.execute("UPDATE archive SET status='queued' WHERE status='running'")  # crashed mid-way
        self.db.commit()
        while True:
            if not self.step():
                wait = float(self._get("last_check", 0)) + self.check_s - self.clock()
                self.log(f"[auto] all caught up; next MAST check in {wait / 3600:.1f} h")
                self.sleep(min(max(wait, 60), 6 * 3600))

    def status(self):
        rows = self.db.execute("SELECT status, level, COUNT(*) n, SUM(size) s FROM archive "
                               "GROUP BY status, level ORDER BY status, level").fetchall()
        last = float(self._get("last_check", 0))
        lines = [f"last MAST check: {time.ctime(last) if last else 'never'}; "
                 f"next in {max(0, (last + self.check_s - self.clock()) / 3600):.1f} h"]
        for r in rows:
            lines.append(f"  {r['status']:12s} {'L3' if r['level'] == 0 else 'L2'}  {r['n']:6d} files "
                         f"{(r['s'] or 0) / 1e9:8.1f} GB")
        for r in self.db.execute("SELECT uri, error FROM archive WHERE status='failed' LIMIT 3"):
            lines.append(f"  failed: {r['uri']}: {(r['error'] or '').strip().splitlines()[-1:]}")
        return "\n".join(lines)


def parse_programs(spec):
    """'1000-1200,1500' -> [1000..1200, 1500]"""
    out = []
    for part in str(spec).split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-")
            out += list(range(int(a), int(b) + 1))
        elif part:
            out.append(int(part))
    return out
