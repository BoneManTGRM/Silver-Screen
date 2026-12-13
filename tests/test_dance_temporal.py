"""Exercise real MP4 decode, dense optical flow, localized repair and reinspection."""
import json
import shutil
import subprocess

import numpy as np
import pytest

from silver_screen import dance_temporal as qc


pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs FFmpeg")


def video(path, frames, fps=12):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", "144x256", "-r", str(fps), "-i", "-", "-f", "lavfi", "-i", "anullsrc=cl=stereo",
         "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
        input=np.array(frames, dtype=np.uint8).tobytes(), check=True,
    )
    return path


class Tracker:
    reference_points = {}

    def __init__(self, fps, reference_rgb):
        self.i = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def inspect(self, frame):
        self.i += 1
        return {"issues": [], "points": pose()}


def pose(dx=0):
    points = {"nose": (72, 62, 0, 1)}
    for side, x in (("left", 90), ("right", 54)):
        for name, y in (("eye", 53), ("shoulder", 78), ("hip", 144), ("knee", 184),
                        ("ankle", 220), ("heel", 225), ("foot_index", 226)):
            points[side + "_" + name] = (x, y, 0, 1)
        points["mouth_" + side] = (x, 70, 0, 1)
    return {k: ((x + dx) / 144, y / 256, z, confidence) for k, (x, y, z, confidence) in points.items()}


@pytest.fixture
def still(monkeypatch):
    monkeypatch.setattr(qc, "PoseTracker", Tracker)
    return np.full((256, 144, 3), 130, np.uint8)


def test_single_frame_flash_and_cut_handling(tmp_path, still):
    sequence = [still] * 12
    sequence[5] = still + 80
    path = video(tmp_path / "flash.mp4", sequence)
    poses = []
    result = qc.inspect_video(path, cuts=[.25, .75], expected_seconds=1, pose_sink=poses)
    assert not result["passed"] and result["frames"] == len(poses) == 12
    assert result["appearance_frames"] == {"clothing": 12, "face": 12}
    assert {i["code"] for i in result["issues"]} == {"flicker", "lighting_jump"}
    assert result["repairs"] == [dict(start=.25, end=.75, first_frame=3, end_frame=9)]
    assert qc.inspect_video(path, cuts=[5/12, 6/12])["passed"]
    json.dumps(result)


def test_no_pose_or_activity_is_not_a_pass(tmp_path, still, monkeypatch):
    monkeypatch.setattr(Tracker, "inspect", lambda *_: dict(points={}, issues=["pose_unavailable"]))
    path = video(tmp_path / "missing.mp4", [still] * 12)
    report = qc.inspect_video(path, min_active_fraction=.85, expected_seconds=2)
    assert report["active_fraction"] == 0
    assert {i["code"] for i in report["issues"]} == {
        "duration_mismatch", "pose_missing", "pose_unavailable", "insufficient_motion"}
    assert all(i["end"] == 1 for i in report["issues"])


def test_partial_repair_only_saves_improvements_and_preserves_audio(tmp_path, still):
    source = video(tmp_path / "source.mp4", [still] * 4 + [still + 100] * 4 + [still] * 4)
    before = source.read_bytes()
    patch = video(tmp_path / "patch.mp4", [still] * 4)
    output = tmp_path / "fixed.mp4"
    wrong = video(tmp_path / "wrong.mp4", [still + 100] * 4)
    with pytest.raises(ValueError, match="frame count"):
        qc.replace_segment(source, patch, 0, .5, output)
    unchanged = qc.replace_segment(source, wrong, 4/12, 8/12, output)
    assert not unchanged["saved"] and not output.exists()
    report = qc.replace_segment(source, patch, 4/12, 8/12, output)
    assert report["saved"] and report["passed"] and report["frames"] == 12
    assert output.stat().st_mode & 0o777 == 0o600 and source.read_bytes() == before
    assert b"aac" in subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_streams", str(output)])
    with pytest.raises(FileExistsError):
        qc.replace_segment(source, patch, 4/12, 8/12, output)


def test_motion_requires_both_skeleton_and_pixel_evidence(still):
    tracker = qc._Continuity(24)
    texture = np.random.default_rng(42).integers(0, 255, (180, 60, 3), dtype=np.uint8)
    for i in range(6):
        frame = still.copy()
        frame[50:230, 42+3*i:102+3*i] = texture
        issues = set()
        assert tracker.observe(frame, pose(3*i), None, issues) == (i > 0)
    assert "foot_slide" in issues
    assert not tracker.observe(frame, pose(18), None, set())


def test_appearance_and_trajectory(still):
    tracker = qc._Continuity(24)
    features = qc._appearance(still, pose())
    assert set(features) == {"clothing", "face", "landmarks"}
    tracker.observe(still, pose(), features["landmarks"], set())
    tracker.observe(still, pose(), features["landmarks"], set())
    changed = pose()
    changed["left_knee"] = (.5, .15, 0, 1)
    issues = set()
    tracker.observe(still, changed, features["landmarks"] + 1, issues)
    assert {"trajectory_jump", "skeleton_jump", "facial_landmark_jump"} <= issues


def test_rejects_playlist_in_disguise(tmp_path):
    path = tmp_path / "broken.mp4"
    path.write_text("#EXTM3U\nhttps://example.invalid/file.ts")
    with pytest.raises(ValueError):
        qc.inspect_video(path)


def test_iphone_display_rotation(tmp_path, still):
    source = video(tmp_path / "original.mp4", [still] * 4)
    path = tmp_path / "rotated.mov"
    # FFmpeg 7 dropped the rotate metadata option, older versions require it.
    supports_rotation = b"-display_rotation" in subprocess.check_output(["ffmpeg", "-hide_banner", "-h", "full"])
    before = ["-display_rotation:v:0", "90"] if supports_rotation else []
    after = [] if supports_rotation else ["-metadata:s:v:0", "rotate=90"]
    subprocess.run(["ffmpeg", "-v", "error", *before, "-i", str(source), "-c", "copy",
                    *after, str(path)], check=True)
    report = qc.inspect_video(path)
    assert (report["width"], report["height"]) == (256, 144)
