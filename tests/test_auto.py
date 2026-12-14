"""Autonomous mode against a fake MAST: discovery, priority, new versions,
withdrawn products, label carry-over, crash-safe state."""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(__file__))
import make_giant  # noqa: E402
from astroeye.auto import Auto, level_of, parse_programs  # noqa: E402
from astroeye.io import open_any  # noqa: E402


class FakeArchive:
    def __init__(self, files):
        self.files = files          # uri -> (local path, extra fields)
        self.opened = []

    def datasets(self, program):
        return [{"fileSetName": f"ds{program}", "program": program}] if program == 1059 else []

    def products(self, ds):
        prods = []
        for uri, (path, extra) in self.files.items():
            prods.append(dict(dataset="ds1059", filename=os.path.basename(uri), uri=uri,
                              size=os.path.getsize(path), access="PUBLIC", **extra))
        prods.append(dict(dataset="ds1059", filename="r_uncal.asdf", uri="ds1059/r_uncal.asdf",
                          size=10**9, access="PUBLIC"))       # L1: must be ignored
        return "fileSetName", prods

    def open(self, uri):
        self.opened.append(uri)
        return open_any(self.files[uri][0])


def test_levels_and_programs():
    assert level_of("r0001_skycell_270p65x48y_coadd.asdf") == 0
    assert level_of("r0001_wfi01_cal.asdf") == 1
    assert level_of("r0001_wfi01_uncal.asdf") is None
    assert level_of("cat.parquet") is None
    assert parse_programs("1000-1002,1059") == [1000, 1001, 1002, 1059]


def test_autonomous_cycle(tmp_path):
    a = str(tmp_path / "a.fits")
    b = str(tmp_path / "b.fits")
    make_giant.main(a, n=2500, seed=1)
    make_giant.main(b, n=3000, seed=2)
    files = {"ds1059/x_wfi01_cal.asdf": (a, {"modified": "2026-12-08"}),
             "ds1059/x_skycell_coadd.asdf": (b, {"modified": "2026-12-08"})}
    arch = FakeArchive(files)
    now = [1_000_000.0]
    logs = []
    auto = Auto(str(tmp_path / "res"), arch, [1058, 1059], check_days=3,
                scan_kwargs=dict(total_mb=4000), log=logs.append,
                clock=lambda: now[0], sleep=lambda s: None)

    assert auto.step()                                  # discovery
    assert auto.step() and auto.step()                  # two analyses
    # L3 mosaic first, then L2; the L1 file never
    assert arch.opened == ["ds1059/x_skycell_coadd.asdf", "ds1059/x_wfi01_cal.asdf"]
    assert not auto.step()                              # idle until next check

    db = sqlite3.connect(str(tmp_path / "res" / "astroeye.sqlite"))
    old_key = db.execute("SELECT run_key FROM archive WHERE uri='ds1059/x_wfi01_cal.asdf'").fetchone()[0]
    y, x = db.execute("SELECT y, x FROM objects WHERE run_key=? ORDER BY score DESC", (old_key,)).fetchone()
    db.execute("INSERT INTO labels VALUES(?,?,?,?,?)", (old_key, round(y, 1), round(x, 1), 1, 0))
    db.commit()

    now[0] += 2 * 86400
    assert not auto.step()                              # 2 days: not due yet
    now[0] += 1.1 * 86400                               # 3 days: check again
    files["ds1059/x_wfi01_cal.asdf"] = (a, {"modified": "2027-01-10"})   # reprocessed
    del files["ds1059/x_skycell_coadd.asdf"]                             # withdrawn
    assert auto.step()
    st = dict(db.execute("SELECT uri, status FROM archive").fetchall())
    assert st["ds1059/x_wfi01_cal.asdf"] == "new_version"
    assert st["ds1059/x_skycell_coadd.asdf"] == "withdrawn"
    assert auto.step()                                  # re-analyse the new version
    assert arch.opened[-1] == "ds1059/x_wfi01_cal.asdf"
    new_key = db.execute("SELECT run_key FROM archive WHERE uri='ds1059/x_wfi01_cal.asdf'").fetchone()[0]
    assert new_key != old_key
    assert db.execute("SELECT by_run_key FROM superseded WHERE run_key=?", (old_key,)).fetchone()[0] == new_key
    assert db.execute("SELECT COUNT(*) FROM labels WHERE run_key=?", (new_key,)).fetchone()[0] == 1
    assert "new versions" in auto.status() or "done" in auto.status()
