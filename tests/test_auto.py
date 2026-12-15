"""Autonomous mode against a fake MAST: discovery, priority, new versions,
withdrawn products, label carry-over, crash-safe state."""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(__file__))
import make_giant  # noqa: E402
from astroeye.auto import Auto, level_of, parse_programs, program_criteria  # noqa: E402
from astroeye.io import open_any  # noqa: E402


class FakeArchive:
    def __init__(self, files):
        self.files = files          # uri -> (local path, extra fields)
        self.opened = []

    def listing(self, programs, since=None):
        if 1059 not in programs:
            return
        for uri, (path, extra) in self.files.items():
            yield dict(dataset=uri.split("/")[0], uri=uri, program=1059, size=os.path.getsize(path),
                       access="PUBLIC", depth=100.0, **extra)
        # L1 and reference files: must be ignored
        yield dict(dataset="ds1059", uri="ds1059/r_uncal.asdf", program=1059, size=10**9)
        yield dict(dataset="ds1059", uri="ds1059/roman_wfi_flat_1125.asdf", program=1059, size=10**9)

    def open(self, uri):
        self.opened.append(uri)
        return open_any(self.files[uri][0])


def test_levels_and_programs():
    assert level_of("r0001_skycell_270p65x48y_coadd.asdf") == 0
    assert level_of("r0001_wfi01_cal.asdf") == 1
    assert level_of("r0001_wfi01_uncal.asdf") is None
    assert level_of("cat.parquet") is None
    assert level_of("ds/roman_wfi_skycells_0001.asdf") is None
    assert level_of("r01059_p_v01001001001001_160m57x48y35_f062/r01059_p_v01001001001001_160m57x48y35_f062_coadd.asdf") == 0
    assert program_criteria([1000, 1001, 1002, 1059, 1093, 1094]) == "1000..1002,1059,1093..1094"
    assert parse_programs("1000-1002,1059") == [1000, 1001, 1002, 1059]


def test_autonomous_cycle(tmp_path):
    a = str(tmp_path / "a.fits")
    b = str(tmp_path / "b.fits")
    make_giant.main(a, n=2500, seed=1)
    make_giant.main(b, n=3000, seed=2)
    files = {"ds1059/x_wfi01_cal.asdf": (a, {"filedate": "2026-12-08"}),
             "ds1059/x_skycell_coadd.asdf": (b, {"filedate": "2026-12-08"})}
    arch = FakeArchive(files)
    now = [1_000_000.0]
    logs = []
    auto = Auto(str(tmp_path / "res"), arch, [1058, 1059], check_days=3, full_days=3,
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
    files["ds1059/x_wfi01_cal.asdf"] = (a, {"filedate": "2027-01-10"})   # reprocessed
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


def test_schedule_hours_and_breaks():
    import time as _t
    from astroeye.auto import Schedule
    day = _t.mktime((2026, 12, 15, 0, 0, 0, 0, 0, -1))   # local midnight
    at = lambda h, m=0: day + h * 3600 + m * 60
    s = Schedule("8-19", work_min=50, rest_min=10)
    w, why = s.wait_s(at(7))
    assert why == "outside working hours" and abs(w - 3600) < 1
    assert s.wait_s(at(8))[0] == 0
    assert s.wait_s(at(8, 49))[0] == 0
    w, why = s.wait_s(at(8, 50))
    assert why.startswith("break") and w == 600
    assert s.wait_s(at(9, 0))[0] == 0              # next work cycle
    assert s.wait_s(at(9, 51))[0] == 600
    w, _ = s.wait_s(at(19))
    assert abs(w - 13 * 3600) < 1                   # until 8:00 tomorrow
    assert Schedule().wait_s(at(3))[0] == 0         # no schedule: always on
    night = Schedule("22-6")
    assert night.wait_s(at(23))[0] == 0 and night.wait_s(at(5))[0] == 0 and night.wait_s(at(12))[0] > 0


def test_full_disk_pauses_autonomous_mode(tmp_path, monkeypatch):
    from astroeye import auto as A, guard
    monkeypatch.setattr(guard, "disk", lambda p=".": (0.5, 32.0, "full"))
    logs, slept = [], []

    class Stop(Exception):
        pass

    def sleep(s):
        slept.append(s)
        raise Stop

    a = A.Auto(str(tmp_path), None, [1059], log=logs.append, sleep=sleep)
    a.step = lambda: (_ for _ in ()).throw(AssertionError("must not work when the disk is full"))
    try:
        a.run_forever()
    except Stop:
        pass
    assert slept == [600] and any("SD card full" in m for m in logs)
