"""Local synthetic movies only. No private references or generation calls."""
import json
import shutil
import subprocess
from fractions import Fraction

import cv2
import pytest

from silver_screen import dance_intake as intake


ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
                            reason="Requires FFmpeg and FFprobe")


def _make(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-filter_threads", "1", *args],
                   check=True, timeout=45)


@ffmpeg
def test_rotated_phone_vfr_has_upright_complete_edges_and_no_audio_or_tag(tmp_path):
    from silver_screen.dance_temporal import _probe

    source, rotated = tmp_path / "camera.mov", tmp_path / "portrait.mov"
    _make("-f", "lavfi", "-i", "color=red:size=160x96:rate=60:duration=4",
          "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
          "-vf", "drawbox=x=144:y=0:w=16:h=96:color=blue:t=fill,"
                 "drawbox=t=fill:color=white:enable='lt(t,0.5)',select='not(eq(mod(n,3),1))'",
          "-fps_mode", "passthrough", "-threads", "2", "-c:v", "libx264", "-c:a", "aac",
          "-metadata", "title=private-test-title", "-metadata:s:v:0", "handler_name=private-camera", source)
    try:
        _make("-display_rotation:v:0", "90", "-i", source, "-c", "copy", rotated)
    except subprocess.CalledProcessError:  # FFmpeg 5
        _make("-i", source, "-c", "copy", "-metadata:s:v:0", "rotate=90", rotated)
    data = rotated.read_bytes()
    assert intake.probe(data) == dict(width=96, height=160, duration=4, fps=40,
                                      variable_rate=True, rotation=90)
    payload = intake.prepare(data, 2.1, .25)
    assert payload.index(b"moov") < payload.index(b"mdat")
    assert b"private-test-title" not in payload and b"private-camera" not in payload
    assert intake.probe(payload) == dict(width=720, height=1280, duration=.25, fps=24,
                                         variable_rate=False, rotation=0)
    output = tmp_path / "silent.mp4"
    output.write_bytes(payload)
    qc = _probe(output)
    assert (qc.width, qc.height, qc.fps, qc.frames) == (720, 1280, 24, 6)
    meta = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_name,nb_frames", "-of", "json", output]))
    assert meta["streams"] == [{"codec_name": "h264", "nb_frames": "6"}]
    reader = cv2.VideoCapture(str(output))
    try:
        frames = [reader.read() for _ in range(6)]
        assert all(ok for ok, _ in frames) and not reader.read()[0]
        frame = frames[0][1]
        assert frame[10, 350].max() < 10 and frame[-10, 350].max() < 10  # letterbox
        assert frame[65, 350, 0] > 200 and frame[65, 350, 2] < 20  # blue right edge moved to top
        assert frame[-65, 350, 2] > 200 and frame[-65, 350, 0] < 20
    finally:
        reader.release()


@ffmpeg
def test_ntsc_b_frames_cut_from_longer_recording(tmp_path):
    source = tmp_path / "recording.mov"
    _make("-f", "lavfi", "-i", "testsrc2=size=160x96:rate=30000/1001:duration=10",
          "-threads", "2", "-c:v", "libx264", "-bf", "3", source)
    video = source.read_bytes()
    info = intake.probe(video)
    assert info["fps"] == pytest.approx(30000/1001)
    assert not info["variable_rate"]
    assert intake.probe(intake.prepare(video, 6.75, 3)) == dict(
        width=720, height=1280, fps=24, variable_rate=False, rotation=0, duration=3)
    with pytest.raises(ValueError, match="ends before"):
        intake.prepare(video, 7.5, 3)
    with pytest.raises(ValueError):
        intake.prepare(video[:len(video)//2], 1, 3)


def test_one_distinct_source_picture_per_slot_even_with_fractional_cuts():
    times = [100 + 1001*i for i in range(1000)]
    chosen = intake._samples(times, Fraction(1, 30000), .01, 720)
    assert len(chosen) == len(set(chosen)) == 720
    assert set(chosen) <= set(times)
    for i, pts in enumerate(chosen):
        assert i <= (pts - 100 - 300) * 24 / 30000 < i + 1
    assert intake._samples(list(range(22)), Fraction(1, 24), 7/24, 15) == list(range(7, 22))
    with pytest.raises(ValueError, match="Missing motion"):
        intake._samples([0, 1, 3, 4, 5, 6], Fraction(1, 24), 0, 6)


@pytest.mark.parametrize("fault", ["timestamp", "duplicate", "lost", "corrupt", "gap", "overlong",
                                   "low_fps", "too_large", "orientation", "aspect", "codec"])
def test_reject_unreliable_or_unsafe_metadata_before_decode(monkeypatch, fault):
    packets = [dict(pts=i*20, flags="___") for i in range(90)]
    stream = dict(width=1920, height=1080, codec_name="h264", start_pts=0, duration_ts=1800,
                  nb_frames="90", time_base="1/600", disposition=dict(attached_pic=0))
    data = dict(format=dict(duration=3), streams=[stream], packets=packets)
    if fault == "timestamp":
        del packets[5]["pts"]
    elif fault == "duplicate":
        packets[6]["pts"] = packets[5]["pts"]
    elif fault == "lost":
        packets.pop()
    elif fault == "corrupt":
        packets[2]["flags"] = "_C_"
    elif fault == "gap":
        packets[6]["pts"] += 10
    elif fault == "overlong":
        data["format"]["duration"] = 121
    elif fault == "low_fps":
        stream["duration_ts"] = 2400
    elif fault == "too_large":
        stream["width"] = 8000
    elif fault == "orientation":
        stream["side_data_list"] = [{"rotation": 45}]
    elif fault == "aspect":
        stream["sample_aspect_ratio"] = "4:3"
    elif fault == "codec":
        stream["codec_name"] = "png"
    monkeypatch.setattr(intake, "_run", lambda cmd, timeout: json.dumps(data))
    with pytest.raises(ValueError):
        intake.probe(b"fake")


@pytest.mark.parametrize("start,duration", [(-1, 3), (0, .1), (0, 3.01), (0, 31),
                                            (float("nan"), 3), (0, float("inf"))])
def test_reject_invalid_ranges_before_accessing_upload(monkeypatch, start, duration):
    monkeypatch.setattr(intake, "_run", lambda *args: pytest.fail("unexpected decode"))
    with pytest.raises(ValueError):
        intake.prepare(b"fixture", start, duration)
