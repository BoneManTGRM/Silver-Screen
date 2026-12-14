"""Exercise the real repair boundary without any private input or renderer."""
from pathlib import Path
import shutil
import subprocess
from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
import pytest

from silver_screen import dance_temporal as qc


@pytest.mark.parametrize("code,key,value", [
    ("length_left_upper_arm", "compared_segments", ["left upper arm"]),
    ("length_right_forearm", "compared_segments", ["right forearm"]),
    ("length_hips", "compared_segments", ["hips"]),
    ("right_wrist_rotation", "right_wrist_rotation_degrees", 14.),
    ("left_knee_fold", "left_knee_degrees", 132.),
    ("left_backwards_foot", "left_foot_direction_degrees", 40.),
    ("finger_geometry", "hands_tracked", 2),
    ("extra_hand", "hands_tracked", 2),
])
def test_anatomical_recheck_needs_positive_evidence(code, key, value):
    assert not qc._remeasured(code, {"hands_tracked": 1, "compared_segments": ["right thigh"]}, {})
    assert qc._remeasured(code, {key: value}, {})


@pytest.mark.parametrize("code,feature", [
    ("clothing_appearance_drift", "clothing"),
    ("face_appearance_drift", "face"),
    ("facial_landmark_jump", "landmarks"),
])
def test_appearance_recheck_needs_visible_feature(code, feature):
    assert not qc._remeasured(code, {}, {})
    features = {feature: np.array([1., 2.])}
    if code == "facial_landmark_jump":
        assert not qc._remeasured(code, {}, features)
    assert qc._remeasured(code, {}, features, previous_landmarks=np.array([1., 2.]))


@pytest.mark.parametrize("visible,inside,accepted", [(False, True, False), (True, False, False), (True, True, True)])
def test_repair_cannot_trade_a_short_tracking_dropout_or_unrelated_change_for_a_fix(
        tmp_path, monkeypatch, visible, inside, accepted):
    # A missing joint for two frames would normally fall below the sustained
    # dropout threshold. It cannot resolve the previous length finding.
    patch_range = range(4, 6)
    def tracker(*_):
        original = next(passes)
        frames = iter(range(12))
        def frame(_):
            i = next(frames)
            segments = ["left thigh"] if original or visible or i not in patch_range else []
            failed = original and i == (4 if inside else 8)
            return dict(points={"nose": (.5, .2, 0., .99)},
                        metrics={"compared_segments": segments},
                        issues=["length_left_thigh"] if failed else [])
        return nullcontext(SimpleNamespace(reference_points={}, inspect=frame))

    passes = iter([True, False])
    monkeypatch.setattr(qc, "PoseTracker", tracker)
    monkeypatch.setattr(qc, "_decode", lambda *_: iter([np.full((80, 80, 3), 80, np.uint8)] * 12))
    monkeypatch.setattr(qc, "_probe", lambda f: qc._Video(80, 80, 12, 2 if f == "patch" else 12))
    monkeypatch.setattr(qc, "_input", lambda _: [])
    monkeypatch.setattr(qc.subprocess, "run", lambda args, **kw: Path(args[-1]).touch())
    output = tmp_path / "edit.mp4"
    result = qc.replace_segment("source", "patch", 4/12, 6/12, output)
    assert result["saved"] == output.exists() == accepted
    if not accepted:
        assert result["repair_blocked"] == ("tracking_unverified" if inside else "no_local_improvement")
    else:
        assert "repair_blocked" not in result


@pytest.mark.parametrize("frames,issue,matched,reason", [
    (11, None, [[0,12]], "frame_count"),
    (12, "pose_missing", [[0,12]], "new_defects"),
    (12, "lighting_jump", [[0,12]], "no_local_improvement"),
    (12, None, [[0,4], [5,12]], "identity_unverified"),
])
def test_repair_preserves_matches_and_rejects_new_defects(
        tmp_path, monkeypatch, frames, issue, matched, reason):
    def inspect(path, **_):
        before = path == "source"
        code = "lighting_jump" if before else issue
        issues = [dict(code=code, first_frame=4, end_frame=5)] if code else []
        return dict(frames=12 if before else frames, issues=issues,
                    identity_coverage=dict(matched_ranges=[[0,12]] if before else matched))

    monkeypatch.setattr(qc, "inspect_video", inspect)
    monkeypatch.setattr(qc, "_probe", lambda f: qc._Video(80, 80, 12, 2 if f == "patch" else 12))
    monkeypatch.setattr(qc, "_input", lambda _: [])
    monkeypatch.setattr(qc.subprocess, "run", lambda args, **kw: Path(args[-1]).touch())
    output = tmp_path / "edit.mp4"
    result = qc.replace_segment("source", "patch", 4/12, 6/12, output, require_identity=True)
    assert result["repair_blocked"] == reason
    assert not result["saved"] and not output.exists()


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs FFmpeg")
def test_one_frame_replacement_keeps_adjacent_frames_and_source_cadence(tmp_path, monkeypatch):
    # Deliberately give the patch a single frame to replace a one-frame flash.
    def encode(name, values):
        path = tmp_path / name
        frames = np.broadcast_to(np.array(values, np.uint8)[:, None, None, None],
                                 (len(values), 80, 80, 3))
        subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                        "-s", "80x80", "-r", "30000/1001", "-i", "-", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(path)], input=frames.tobytes(), check=True)
        return path
    source = encode("source.mp4", [80, 82, 84, 86, 220, 90, 92, 94, 96, 98])
    patch = encode("patch.mp4", [88])
    output = tmp_path / "repaired.mp4"
    monkeypatch.setattr(qc, "PoseTracker", lambda *_: nullcontext(SimpleNamespace(
        reference_points={}, inspect=lambda _: dict(points={"nose": (.5, .2, 0., .99)}, issues=[]))))
    with pytest.raises(ValueError):
        qc.inspect_video(patch)
    fps = 30000/1001
    report = qc.replace_segment(source, patch, 4/fps, 5/fps, output)
    assert report["passed"] and report["saved"]
    info = qc._probe(output)
    assert info.frames == 10 and info.fps == pytest.approx(fps)
    means = [frame.mean() for frame in qc._decode(output, info)]
    np.testing.assert_allclose(means, np.arange(80, 100, 2), atol=2)
