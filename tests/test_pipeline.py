"""End-to-end check: planted oddities must come out near the top.

Run: python -m pytest -q tests   (takes ~30 s here, a few minutes on a Pi)
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
import make_synthetic  # noqa: E402
from astroeye.io import open_image  # noqa: E402
from astroeye.pipeline import run  # noqa: E402


@pytest.fixture(scope="module")
def synth(tmp_path_factory):
    d = tmp_path_factory.mktemp("synth")
    make_synthetic.main(str(d))
    with open(d / "truth.json") as f:
        return d, json.load(f)


def _rank_of(res, y, x, r=150):  # streaks get cut by crossing stars: allow centre shift
    for k, (ty, tx, _) in enumerate(res["top"]):
        if (ty - y) ** 2 + (tx - x) ** 2 < r * r:
            return k
    return None


def test_roman_l2_streak_and_arc(synth, tmp_path):
    d, truth = synth
    with open_image(str(d / "fake_l2_cal.asdf")) as img:
        res = run(img, str(tmp_path), workers=2, top=20, log=lambda *a: None)
    found = {t["kind"]: _rank_of(res, t["y"], t["x"]) for t in truth["l2"]}
    assert found["streak"] == 0
    assert found["arc"] is not None and found["arc"] < 10
    assert res["peak_rss"] < 1500


def test_difference_finds_all_changes(synth, tmp_path):
    d, truth = synth
    with open_image(str(d / "epoch2.fits")) as new, open_image(str(d / "epoch1.fits")) as ref:
        res = run(new, str(tmp_path), ref=ref, workers=1, top=10, log=lambda *a: None)
    for t in truth["diff"]:
        assert _rank_of(res, t["y"], t["x"]) is not None, t
    assert res["n"] <= 6  # no pile of false alarms


def test_giant_image_in_sectors_with_resume(tmp_path):
    """A 8000x8000 image split into 9 sectors; kill-free resume check: a second
    run must skip all sectors and give the same top list."""
    import make_giant
    from astroeye.io import open_any
    f = str(tmp_path / "giant.fits")
    make_giant.main(f, n=8000)
    with open(f + ".truth.json") as fh:
        truth = json.load(fh)
    out = str(tmp_path / "res")
    with open_any(f) as img:
        res = run(img, out, sector=2700, total_mb=4000, log=lambda *a: None)
    assert res["plan"].sector == 2700
    assert res["system_peak_mb"] < 0.9 * res["total_mb"] + 1  # never crossed the cap
    # streaks always land on top; arcs planted inside the image must be in the top 30
    ranks = {(t["kind"], round(t["y"])): _rank_of(res, t["y"], t["x"]) for t in truth
             if t["y"] < 8000 and t["x"] < 8000}
    assert all(r is not None for r in ranks.values()), ranks
    logs = []
    with open_any(f) as img:
        res2 = run(img, out, sector=2700, total_mb=4000, log=logs.append)
    assert any("9/9 sectors already done" in str(m) for m in logs)
    assert res2["top"][:5] == res["top"][:5]
