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

Checked against the real MAST archive (Dec 2026, ~935,000 Roman WFI datasets):
  - Datasets are searched directly by criteria, with no per-dataset product
    listing (that took ~28 s per 200 datasets, hours per day for program 1006).
    `dataset_category='skycell'` is an L3 visit coadd, file
    <dataset>/<dataset>_coadd.asdf; `dataset_category='detector'` with
    `exposure_type='WFI_IMAGE'` is an L2 sky image, file <dataset>/<dataset>_cal.asdf.
    Detector datasets also include darks and flats (WFI_IM_DARK, WFI_FLAT): skipped.
  - Daily checks ask only for datasets whose `filedate` is newer than the last
    check (reprocessing writes a new filedate). A full sweep, which also
    notices withdrawn datasets, runs every `full_days` (default 7).
  - The version fingerprint is filedate + calibration_software_version.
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
  meta TEXT, depth REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS auto_state(k TEXT PRIMARY KEY, v TEXT);
"""

# (priority, regex on lowercase filename). Lower priority number = analysed first.
LEVEL_RULES = [
    (0, r"(coadd|mosaic|skycell|_i2d|_l3)"),     # L3 mosaics: biggest, deepest images
    (1, r"_cal\.(asdf|fits)$"),                    # L2 calibrated single-detector images
]
SKIP = r"(uncal|_cat\.|\.parquet$|_segm|guide|_gw|face|^roman_wfi_|\.csv$|\.json$|\.txt$|\.png$|\.jpg$)"
VERSIONISH = re.compile(r"(date|time|vers|proc|modif|revision|build|cal_)", re.I)


def level_of(filename):
    f = os.path.basename(filename.lower())
    if re.search(SKIP, f) or not f.endswith((".asdf", ".fits", ".fits.gz")):
        return None
    for prio, rx in LEVEL_RULES:
        if re.search(rx, f):
            return prio
    return None


VERSION_FIELDS = ("filedate", "calibration_software_version")
META_FIELDS = VERSION_FIELDS + ("optical_element", "exposure_time", "max_exposure_time")
EST_SIZE = {0: 110e6, 1: 210e6}     # compressed bytes, measured on program 1059 files


def fingerprint(row):
    return hashlib.sha1(json.dumps({k: str(row.get(k, "")) for k in VERSION_FIELDS},
                                   sort_keys=True).encode()).hexdigest()[:16]


def program_criteria(programs):
    """[1000..1300, 1500] -> '1000..1300,1500' (MAST range syntax)."""
    ps, out, i = sorted(set(programs)), [], 0
    while i < len(ps):
        j = i
        while j + 1 < len(ps) and ps[j + 1] == ps[j] + 1:
            j += 1
        out.append(f"{ps[i]}..{ps[j]}" if j > i else str(ps[i]))
        i = j + 1
    return ",".join(out)


class MastArchive:
    """The real archive. Same 2 methods as the fake one used in tests."""

    PAGE = 5000
    COLS = ["program", "dataset_category", "exposure_type", "access", "filedate",
            "calibration_software_version", "exposure_time", "max_exposure_time", "optical_element"]
    KINDS = [(0, dict(dataset_category="skycell"), "_coadd.asdf"),
             (1, dict(dataset_category="detector", exposure_type="WFI_IMAGE"), "_cal.asdf")]

    def __init__(self, mission="roman_wfi", pause=0.5, log=print):
        import warnings
        from astroquery.mast import MastMissions
        warnings.filterwarnings("ignore", message=".*Maximum results returned.*")
        self.mm = MastMissions(mission=mission)
        self.mission, self.pause, self.log = mission, pause, log

    def listing(self, programs, since=None):
        """Yield one dict per analysable file: uri, dataset, program, level, size, depth, + fields."""
        crit = dict(program=program_criteria(programs))
        if since:
            crit["filedate"] = ">" + time.strftime("%Y-%m-%d", time.gmtime(since - 86400))
        for level, extra, suffix in self.KINDS:
            n = self.mm.query_criteria(count_only=True, **crit, **extra)
            self.log(f"[auto] MAST: {n} {'L3 skycell' if level == 0 else 'L2 sky'} datasets"
                     f"{' changed since last check' if since else ''}")
            for offset in range(0, int(n), self.PAGE):
                t = self._page(crit, extra, offset)
                for i in range(len(t)):
                    r = {c: _val(t[c][i]) for c in t.colnames}
                    ds = str(r["fileSetName"])
                    depth = r.get("max_exposure_time") if level == 0 else r.get("exposure_time")
                    r.update(uri=f"{ds}/{ds}{suffix}", dataset=ds, level=level,
                             size=EST_SIZE[level], depth=float(depth or 0) if depth != "" else 0.0)
                    yield r

    def _page(self, crit, extra, offset, tries=4):
        for k in range(tries):
            try:
                t = self.mm.query_criteria(limit=self.PAGE, offset=offset, select_cols=self.COLS,
                                           **crit, **extra)
                time.sleep(self.pause)
                return t
            except Exception as e:
                if k == tries - 1:
                    raise
                self.log(f"[auto] MAST page {offset} failed ({e}); retrying")
                time.sleep(30 * (k + 1))

    def open(self, uri):
        from .io import open_remote_roman
        return open_remote_roman(uri, mission=self.mission)


def _val(v):
    """Masked / numpy values -> plain python ('' for missing)."""
    if v is None or type(v).__name__ == "MaskedConstant":
        return ""
    return v.item() if hasattr(v, "item") else v


class Auto:
    def __init__(self, results, archive, programs, check_days=1.0, scan_kwargs=None,
                 log=print, clock=time.time, sleep=time.sleep, max_tries=3, full_days=7.0,
                 levels=(0, 1)):
        self.results, self.archive, self.programs = results, archive, list(programs)
        self.check_s, self.full_s = check_days * 86400, full_days * 86400
        self.levels = tuple(levels)
        self.scan_kwargs = scan_kwargs or {}
        self.log, self.clock, self.sleep, self.max_tries = log, clock, sleep, max_tries
        os.makedirs(results, exist_ok=True)
        self.db_path = os.path.join(results, "astroeye.sqlite")
        from . import store
        store.connect(self.db_path).close()       # make sure result tables exist
        self.db = sqlite3.connect(self.db_path, timeout=60)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = [r[1] for r in self.db.execute("PRAGMA table_info(archive)")]
        if "depth" not in cols:     # databases made before v0.6
            self.db.execute("ALTER TABLE archive ADD COLUMN depth REAL DEFAULT 0")
            self.db.commit()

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
        last_full = float(self._get("last_full", 0))
        full = now - last_full >= self.full_s
        since = None if full else float(self._get("last_check", 0)) or None
        if since is None:
            full = True
        seen, new, changed, listed = set(), 0, 0, 0
        try:
            for p in self.archive.listing(self.programs, since=since):
                listed += 1
                lvl = p.get("level")
                if lvl is None:
                    lvl = level_of(str(p.get("uri", "")))
                if lvl is None or lvl not in self.levels:
                    continue
                if str(p.get("access") or "PUBLIC").upper() != "PUBLIC":
                    continue
                uri = str(p["uri"])
                seen.add(uri)
                fp = fingerprint(p)
                size, depth = int(p.get("size") or 0), float(p.get("depth") or 0)
                row = self.db.execute("SELECT * FROM archive WHERE uri=?", (uri,)).fetchone()
                if row is None:
                    self.db.execute(
                        "INSERT INTO archive(uri,dataset,program,level,size,depth,fingerprint,status,"
                        "first_seen,last_seen,meta) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (uri, str(p.get("dataset", "")), int(p.get("program") or 0), lvl, size, depth,
                         fp, "queued", now, now, json.dumps({k: str(p.get(k, "")) for k in META_FIELDS})))
                    new += 1
                else:
                    status = row["status"]
                    if row["done_fingerprint"] and fp != row["done_fingerprint"]:
                        if status != "new_version":
                            changed += 1
                        status = "new_version"
                    elif status == "withdrawn":
                        status = "queued" if not row["done_fingerprint"] else "done"
                    self.db.execute("UPDATE archive SET fingerprint=?, last_seen=?, status=?, depth=?, "
                                    "tries=CASE WHEN ?='new_version' THEN 0 ELSE tries END WHERE uri=?",
                                    (fp, now, status, depth, status, uri))
                if listed % 5000 == 0:
                    self.db.commit()
        except Exception as e:
            self.db.commit()
            self.log(f"[auto] MAST search failed after {listed} rows: {e}; will retry next check")
            self._set("last_check", now - self.check_s + 3600)    # try again in an hour
            return new, changed
        # give files that failed 3 times another chance each check cycle
        self.db.execute("UPDATE archive SET tries=0 WHERE status='failed'")
        gone = 0
        if full:   # only a full sweep can tell that something vanished from MAST
            for r in self.db.execute("SELECT uri, program, level FROM archive "
                                     "WHERE status!='withdrawn'").fetchall():
                if r["program"] in self.programs and r["level"] in self.levels and r["uri"] not in seen:
                    self.db.execute("UPDATE archive SET status='withdrawn' WHERE uri=?", (r["uri"],))
                    gone += 1
            self._set("last_full", now)
        self.db.commit()
        self._set("last_check", now)
        self.log(f"[auto] {'full sweep' if full else 'daily check'}: {len(seen)} usable products, "
                 f"{new} new, {changed} new versions, {gone} withdrawn")
        return new, changed

    # ---------- 2. process ----------
    def next_item(self):
        return self.db.execute(
            "SELECT * FROM archive WHERE status IN ('queued','new_version','failed') AND tries<? "
            "ORDER BY CASE status WHEN 'new_version' THEN 0 ELSE 1 END, level, depth DESC, first_seen "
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

    def run_forever(self, schedule=None):
        self.db.execute("UPDATE archive SET status='queued' WHERE status='running'")  # crashed mid-way
        self.db.commit()
        while True:
            if schedule is not None:
                wait, why = schedule.wait_s(self.clock())
                if wait > 0:
                    self.log(f"[auto] {why}; resuming at "
                             f"{time.strftime('%H:%M', time.localtime(self.clock() + wait))}")
                    self.sleep(wait)
                    continue
            from . import guard
            msg = guard.disk_message(self.results)
            if msg and msg != getattr(self, "_disk_msg", ""):
                self.log(f"[auto] WARNING: {msg}")
            self._disk_msg = msg
            if guard.disk(self.results)[2] == "full":
                self.sleep(600)          # check again in 10 min; nothing is lost
                continue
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
                         f"~{(r['s'] or 0) / 1e9:7.0f} GB")
        for r in self.db.execute("SELECT uri, error FROM archive WHERE status='failed' LIMIT 3"):
            lines.append(f"  failed: {r['uri']}: {(r['error'] or '').strip().splitlines()[-1:]}")
        return "\n".join(lines)


class Schedule:
    """When autonomous mode may work: a daily window of hours (Pi local time)
    and, inside it, optional work/rest cycles (e.g. 50 min on, 10 min off) to
    let the Pi cool down and leave the network free. The image being analysed
    is always finished first, so a stop can come a minute or so late."""

    def __init__(self, hours=None, work_min=0, rest_min=0):
        self.start = self.end = None
        if hours:
            a, b = str(hours).split("-")
            self.start, self.end = self._hm(a), self._hm(b)
        self.work_s, self.rest_s = work_min * 60, rest_min * 60
        self.work_since = None

    @staticmethod
    def _hm(t):
        """'8' or '8:30' -> minutes after midnight"""
        h, _, m = t.strip().partition(":")
        return int(h) * 60 + int(m or 0)

    def _outside(self, now):
        """Seconds until the window opens (0 inside it)."""
        if self.start is None:
            return 0
        lt = time.localtime(now)
        mins = lt.tm_hour * 60 + lt.tm_min + lt.tm_sec / 60
        inside = (self.start <= mins < self.end) if self.start < self.end \
            else (mins >= self.start or mins < self.end)          # e.g. 22-6 over midnight
        if inside:
            return 0
        return ((self.start - mins) % 1440) * 60

    def wait_s(self, now):
        """(seconds to wait, reason); (0, '') means work now."""
        out = self._outside(now)
        if out > 0:
            self.work_since = None
            return out, "outside working hours"
        if self.work_s and self.rest_s:
            if self.work_since is None:
                self.work_since = now
            elif now - self.work_since >= self.work_s:
                self.work_since = now + self.rest_s
                return self.rest_s, f"break ({self.rest_s / 60:.0f} min)"
        return 0, ""

    def describe(self):
        parts = []
        if self.start is not None:
            parts.append(f"works {self.start // 60:02d}:{self.start % 60:02d}-{self.end // 60:02d}:{self.end % 60:02d} "
                         f"(this computer's clock, now {time.strftime('%H:%M %Z')})")
        if self.work_s and self.rest_s:
            parts.append(f"in cycles of {self.work_s / 60:.0f} min work, {self.rest_s / 60:.0f} min break")
        return "; ".join(parts) or "works around the clock"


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
