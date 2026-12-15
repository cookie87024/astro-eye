"""`astroeye stats`: every scan records its speed, and the report reads it back."""
import json
import os
import sqlite3
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from astroeye import cli, store  # noqa: E402
from astroeye.io import Image  # noqa: E402
from astroeye.pipeline import run  # noqa: E402


def _img():
    rng = np.random.default_rng(1)
    a = rng.normal(100, 5, (600, 600)).astype(np.float32)
    a[300:304, 100:500] += 80          # a streak, so there is something to find
    return Image(data=a, meta={}, name="r0001_x/r0001_x_f146_cal.asdf")


def test_scan_records_stats_and_report(tmp_path):
    res_dir = tmp_path / "results"
    db = str(res_dir / "astroeye.sqlite")
    os.makedirs(res_dir)
    run(_img(), str(res_dir / "a"), db_path=db, workers=1, top=5, log=lambda *a: None)
    d = sqlite3.connect(db)
    st = json.loads(d.execute("SELECT stats FROM runs").fetchone()[0])
    d.close()
    assert st["pixels"] == 360000 and st["source"] == "mast" and st["read_s"] >= 0
    assert st["machine"]["cores"] and "hostname" not in json.dumps(st)

    assert cli.main(["stats", str(res_dir)]) == 0
    md = (res_dir / "pi-stats.md").read_text()
    assert "L2 detector image" in md and "time per file, median" in md
    assert "r0001_x_f146_cal.asdf" in md
    assert str(tmp_path) not in md     # no local paths in a file meant to be shared
    js = json.loads((res_dir / "pi-stats.json").read_text())
    assert js["summary"]


def test_old_database_without_stats_column(tmp_path):
    db_path = str(tmp_path / "astroeye.sqlite")
    d = sqlite3.connect(db_path)      # runs table as v0.9.1 made it
    d.execute("CREATE TABLE runs(run_key TEXT, finished REAL, image TEXT, ref_image TEXT, meta TEXT, "
              "shape TEXT, plan TEXT, seconds REAL, peak_rss_mb REAL, system_peak_mb REAL, max_temp_c REAL)")
    d.execute("INSERT INTO runs VALUES('k', 1.7e9, 'r1/r1_coadd.asdf', NULL, '{}', '[5000, 5000]', "
              "'{\"workers\": 3}', 61.5, 900, 2500, 58)")
    d.commit(); d.close()
    from astroeye.stats import write
    md, _, summary = write(str(tmp_path))
    text = open(md).read()
    assert "scanned before v0.9.2" in text and "L3 skycell coadd" in text
    assert "62 s" in text
    store.connect(db_path).close()   # upgrade adds the column; old row still reads
    write(str(tmp_path))
