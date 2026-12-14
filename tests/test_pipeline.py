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


def _rank_of(res, y, x, r=60):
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
