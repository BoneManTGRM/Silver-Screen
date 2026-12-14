"""Coarse window discovery never replaces full-resolution inspection."""
from contextlib import nullcontext
from fractions import Fraction
import math
import shutil
import subprocess

import pytest

from silver_screen import dance_scout as scout


def frame(i, *, standing=False, pan=0):
    points = {}
    for side, sign in (("left_", 1), ("right_", -1)):
        x = .5 + sign * .05 + pan
        sweep = sign * .2 * math.sin(math.tau * i / 6)
        for name, dx, y in (("shoulder", 0, .38), ("hip", 0, .6),
                            ("wrist", .1 * sign, .45 if standing else .79),
                            ("knee", .1 * sign, .67), ("ankle", sweep, .8)):
            points[side + name] = (x + dx, y, 0., .99)
    return points


def test_separate_ranked_picks_favor_supported_legs():
    still = [frame(0, standing=True)] * 24
    track = []
    for missing in (3, 1, 2, 0):
        track.extend(still)
        track.extend({} if i in (4, 8, 12)[:missing] else frame(i) for i in range(18))
    picks = scout._rank(iter(track), 9 / 16)
    assert len(picks) == 3
    assert picks[0]["start"] == 25 and picks[0]["end"] == 28
    assert picks[0]["leg_coverage"] == picks[0]["supported_fraction"] == 1
    assert 1 >= picks[0]["score"] > picks[1]["score"] >= picks[2]["score"] > 0
    assert all(a["end"] <= b["start"] or b["end"] <= a["start"]
               for i, a in enumerate(picks) for b in picks[i+1:])


@pytest.mark.parametrize("kind", ["standing", "still", "pan", "jump", "missing", "short", "brief"])
def test_no_picks_for_weak_evidence(kind):
    poses = []
    for i in range(17 if kind == "short" else 24):
        if kind == "jump":
            pose = frame(1 if i == 12 else 0)
        elif kind == "missing":
            pose = {k: v for k, v in frame(i).items() if not k.endswith("knee")}
        elif kind in ("pan", "still"):
            pose = frame(0, pan=.005*i if kind == "pan" else 0)
        else:
            pose = frame(i, standing=kind == "standing" or (kind == "brief" and i > 5))
        poses.append(pose)
    assert scout._rank(iter(poses), 9 / 16) == []


def test_reject_invalid_upload_before_inference(monkeypatch):
    class TooLarge(bytes):
        def __len__(self):
            return 120 * 1024**2 + 1

    monkeypatch.setattr(scout, "_detector", lambda: pytest.fail("unexpected inference"))
    for invalid in (None, b"", TooLarge()):
        with pytest.raises(ValueError, match="MP4"):
            scout.scout(invalid)


def test_skips_unavailable_24fps_slots_even_if_coarse_poses_pass():
    poses = [frame(i) for i in range(18)]
    assert scout._rank(iter(poses), 9 / 16)
    timing = ([n for n in range(72) if n != 20], Fraction(1, 24))
    assert scout._rank(iter(poses), 9 / 16, timing=timing) == []


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="Needs FFmpeg")
def test_real_decoder_samples_without_rounding_beyond_clip(tmp_path, monkeypatch):
    movie = tmp_path / "phone.mov"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30",
                    "-frames:v", "95", "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast",
                    str(movie)], check=True)
    shapes = []

    def detect(rgb):
        shapes.append(rgb.shape)
        return frame(len(shapes))

    monkeypatch.setattr(scout, "_detector", lambda: nullcontext(detect))
    pick, = scout.scout(movie.read_bytes())
    assert shapes == [(640, 360, 3)] * 19
    assert 0 <= pick["start"] and pick["end"] <= 95/30
    assert pick["end"] - pick["start"] == 3
    with pytest.raises(ValueError):
        scout.scout(b"damaged")


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="Needs FFmpeg")
def test_vfr_phone_samples_display_time_and_orientation(tmp_path, monkeypatch):
    src, portrait = tmp_path / "camera.mov", tmp_path / "phone.mov"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    "color=black:s=160x96:r=60:d=4", "-vf",
                    "drawbox=t=fill:color=white:enable='lt(t,1)',select='not(eq(mod(n,3),1))'",
                    "-fps_mode", "passthrough", "-threads", "2", "-c:v", "libx264", str(src)],
                   check=True, timeout=30)
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-display_rotation:v:0", "90", "-i", str(src),
                        "-c", "copy", str(portrait)], check=True, timeout=30)
    except subprocess.CalledProcessError:  # FFmpeg 5
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(src), "-c", "copy",
                        "-metadata:s:v:0", "rotate=90", str(portrait)], check=True, timeout=30)
    video = portrait.read_bytes()
    assert scout.intake.probe(video)["variable_rate"]
    light = []

    def detect(rgb):
        assert rgb.shape == (160, 96, 3)
        light.append(bool(rgb.mean() > 128))
        return frame(len(light))

    monkeypatch.setattr(scout, "_detector", lambda: nullcontext(detect))
    pick, = scout.scout(video)
    assert light == [True] * 6 + [False] * 18
    assert 0 <= pick["start"] and pick["end"] <= 4
    assert scout.intake.probe(scout.intake.prepare(video, pick["start"], 3))["duration"] == 3


def test_scout_validates_the_centisecond_window_that_the_phone_will_send(monkeypatch):
    inspected = []

    def select(pts, tick, start, count):
        inspected.append(start)
        assert count == 72

    monkeypatch.setattr(scout.intake, "_samples", select)
    # Best start is at 1/6 s, but UI rounds up to .17 then clamps to .16.
    poses = [{}] + [frame(i) for i in range(18)]
    pick, = scout._rank(poses, 9/16, timing=([], Fraction(1, 24000)), latest=.16)
    assert inspected == [pick["start"]] == [.16]
    assert pick["end"] == 3.16
