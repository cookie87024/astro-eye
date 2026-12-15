"""Fixes from the first run on a real Pi (Dec 2026, Orion F146 coadd):
saturated stars (NaN cores) were all tagged arc_or_ring, and the review page
showed broken images for images streamed from MAST."""
import os
import sqlite3
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from astroeye import detect, score  # noqa: E402
from astroeye.io import Image, is_mast_uri  # noqa: E402
from astroeye.pipeline import run  # noqa: E402
from astroeye.review import Review  # noqa: E402


def _field(seed=1, n=1200):
    rng = np.random.default_rng(seed)
    img = rng.normal(1.0, 0.05, (n, n)).astype(np.float32)
    yy, xx = np.mgrid[:n, :n]
    for y, x in [(300, 300), (800, 500), (500, 900)]:     # three saturated stars
        r2 = (yy - y) ** 2 + (xx - x) ** 2
        img += (2000 * np.exp(-r2 / (2 * 6.0 ** 2)) + 30 / (1 + r2 / 50.0)).astype(np.float32)
        img[r2 < 12 ** 2] = np.nan                           # how a Roman coadd stores the core
    for _ in range(60):
        y, x = rng.integers(50, n - 50, 2)
        img += (rng.uniform(5, 50) * np.exp(-((yy - y) ** 2 + (xx - x) ** 2) / (2 * 1.3 ** 2))).astype(np.float32)
    return img


def test_saturated_star_is_not_an_arc():
    img = _field()
    cat = detect.find_objects(img, 0, 0, (0, img.shape[0], 0, img.shape[1]))
    s, _, tags = score.score(cat)
    near = [i for i in range(len(tags))
            if min((cat["y"][i] - y) ** 2 + (cat["x"][i] - x) ** 2
                   for y, x in [(300, 300), (800, 500), (500, 900)]) < 15 ** 2]
    assert len(near) == 3
    for i in near:
        assert "arc_or_ring" not in tags[i] and "saturated" in tags[i], tags[i]


def test_mast_uri_detection():
    assert is_mast_uri("r01028_p_v08009001001001_083m06x40y57_f146/"
                       "r01028_p_v08009001001001_083m06x40y57_f146_coadd.asdf")
    assert not is_mast_uri("/home/pi/data/foo_coadd.asdf")


def test_review_cards_never_broken_when_image_is_gone(tmp_path):
    data = _field(2)
    img = Image(data=data, name=str(tmp_path / "gone_coadd.asdf"))   # never existed on disk
    run(img, str(tmp_path / "gone_coadd"), db_path=str(tmp_path / "astroeye.sqlite"),
        workers=1, top=3, stamps=5, log=lambda *a: None)
    rv = Review(str(tmp_path / "astroeye.sqlite"), str(tmp_path))
    rows = sorted(rv.rows, key=lambda r: -r["score"])
    png = lambda r, zm=48: rv.cutout(r["run_key"], r["y"], r["x"], "asinh", 5, 99.7, zm)
    for r in rows[:5]:                      # from the kept stamps
        assert png(r)[:4] == b"\x89PNG"
    with sqlite3.connect(tmp_path / "astroeye.sqlite") as d:
        assert d.execute("SELECT count(*) FROM stamps").fetchone()[0] == 5
    # wide zoom needs the image: falls back to the scan PNG or a message tile
    assert png(rows[0], 96)[:4] == b"\x89PNG"
    assert png(rows[-1], 96)[:4] == b"\x89PNG"


def test_export_interesting_without_network(tmp_path):
    from astroeye.export import export
    data = _field(3)
    img = Image(data=data, name=str(tmp_path / "gone2_coadd.asdf"))
    db = str(tmp_path / "astroeye.sqlite")
    run(img, str(tmp_path / "gone2_coadd"), db_path=db, workers=1, top=3, stamps=5, log=lambda *a: None)
    with sqlite3.connect(db) as d:
        rk, y, x = d.execute("SELECT run_key, y, x FROM objects ORDER BY score DESC LIMIT 1").fetchone()
        d.execute("INSERT INTO labels VALUES(?,?,?,1,0)", (rk, round(y, 1), round(x, 1)))
    finds = export(str(tmp_path), colour=False, size=64, log=lambda *a: None)
    assert len(finds) == 1 and finds[0]["picture"]
    assert os.path.exists(tmp_path / "finds" / finds[0]["picture"])
    assert "## 1." in open(tmp_path / "finds" / "README.md").read()


def test_label_endpoint_only_accepts_the_review_page():
    from astroeye.review import label_request_allowed as ok
    page = {"X-Astroeye": "1", "Content-Type": "application/json", "Host": "pi.local:8765",
            "Origin": "http://pi.local:8765"}
    assert ok(page)
    assert ok({"X-Astroeye": "1", "Content-Type": "application/json; charset=utf-8"})  # curl, no Origin
    assert not ok({k: v for k, v in page.items() if k != "X-Astroeye"})               # plain form/fetch
    assert not ok({**page, "Content-Type": "text/plain"})
    assert not ok({**page, "Origin": "https://evil.example"})                           # other website
    assert not ok({**page, "Origin": "null"})                                           # sandboxed frame
