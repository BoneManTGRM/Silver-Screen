import json
from hashlib import sha256
import math

import pytest

from silver_screen import dance_benchmark as bench


SHEET = dict(size=(432,768), duration=15, music={"beats": [i / 2 for i in range(30)]},
             shots=[dict(start=8, end=12, power=True)])
CLIPS = dict(zip(bench.APPROACHES, (b"one", b"two", b"three")))


def pose(i, aspect):
    # Fast changes in bearing make timebase and pixel aspect mistakes visible.
    theta = i * .2
    return {side + part: (.5 + j*.038*math.sin(theta)/aspect, .5+j*.038*math.cos(theta), 0., 1.)
            for side in ("left_", "right_")
            for j, part in enumerate(("ankle", "knee", "hip", "shoulder", "elbow", "wrist"))}


def driver():
    return dict(fps=24, width=540, height=960, frames=360, passed=True,
                digest=sha256(b"ref").hexdigest()), [pose(i, 9/16) for i in range(360)]


def fixture(monkeypatch, formats):
    seen = []

    def inspect(data, seconds, *, anchor):
        assert seconds is None and anchor == b"authorized"
        if data == b"broken":
            raise ValueError("private input path")
        w, h, fps, n = formats[data]
        track = [pose(round((8+i/fps)*24), w/h) for i in range(n)]
        return dict(width=w, height=h, fps=fps, frames=n, active_fraction=.91, issues=[],
                    appearance_frames={}), track

    def rotation(points, aspect):
        seen.append((len(points), aspect))
        return False

    monkeypatch.setattr(bench.studio, "inspect", inspect)
    monkeypatch.setattr(bench.studio.motion, "rotation_evidence", rotation)
    return seen


def test_paired_real_time_motion_across_native_cadences(monkeypatch):
    seen = fixture(monkeypatch, {b"one": (432, 768, 24, 120), b"two": (576, 1024, 30, 149),
                                 b"three": (480, 832, 16, 81)})
    result = bench.benchmark(SHEET, 8, b"authorized", driver(), CLIPS)
    assert result["comparable"] and not result["identical_format"]
    assert all(r["matches_pipeline_fps"] for r in result["results"])
    assert seen == [(96, 9/16), (120, 9/16), (64, 480/832)]
    assert all(r["pose_p90_degrees"] < .01 and r["pose_coverage"] == 1 for r in result["results"])
    assert all(r["beats"] == 10 and r["status"] == "flagged" and r["rotation"] is False
               for r in result["results"])
    data = json.dumps(result, allow_nan=False)
    assert "winner" not in data and "authorized" not in data and "left_ankle" not in data


def test_partial_submissions_and_driver_reuse_never_count(monkeypatch):
    fixture(monkeypatch, {})
    a, b, c = bench.APPROACHES
    result = bench.benchmark(SHEET, 8, b"authorized", driver(), {a:b"ref", b:b"broken"})
    assert not result["comparable"] and not result["identical_format"]
    assert result["reasons"] == ["duplicate", "missing", "unreadable"]
    assert "private input" not in json.dumps(result)
    result = bench.benchmark(SHEET, 8, b"authorized", driver(), {a:b"x", b:b"x", c:b"x"})
    assert not result["reports"] and result["reasons"] == ["duplicate"]


def test_failed_reference_or_wrong_duration_are_unpaired(monkeypatch):
    fixture(monkeypatch, dict.fromkeys(CLIPS.values(), (432,768,24,118)))
    ref = driver()
    ref[0]["passed"] = False
    result = bench.benchmark(SHEET, 8, b"authorized", ref, CLIPS)
    assert result["identical_format"] and not result["comparable"]
    assert result["reasons"] == ["duration_mismatch", "reference_failed"]


def test_needs_complete_inputs():
    with pytest.raises(ValueError):
        bench.benchmark(SHEET, 12, b"authorized", driver(), CLIPS)
    with pytest.raises(ValueError):
        bench.benchmark(SHEET, 0, b"", driver(), CLIPS)
    with pytest.raises(ValueError):
        bench.benchmark(SHEET, 0, b"authorized", (driver()[0], []), CLIPS)
