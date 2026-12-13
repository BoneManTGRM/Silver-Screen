from io import BytesIO

import numpy as np
import pytest

from silver_screen import dance_models
from silver_screen.dance_anatomy import Anatomy, PoseTracker


def pose():
    points = {}
    for side, sign in (("left_", 1), ("right_", -1)):
        for part, (x, y, z) in {
            "ear": (.05, .13, 0), "shoulder": (.1, .25, 0), "elbow": (.12, .37, 0),
            "wrist": (.14, .49, 0), "index": (.15, .53, 0), "hip": (.07, .55, 0),
            "knee": (.07, .73, 0), "ankle": (.07, .89, 0), "heel": (.07, .92, .03),
            "foot_index": (.07, .92, -.09),
        }.items():
            points[side + part] = (.5 + sign * x, y, z, 1.)
    return points


def test_compact_build_reference_and_support():
    p = pose()
    issues, metrics = Anatomy(24, p).check(p, p)
    assert issues == []
    assert metrics["reference_calibrated"]
    assert metrics["right_support_fraction"] == pytest.approx(.5)
    assert metrics["projected_inertia"] > 0
    assert "left_heel" in metrics["contacts"]
    assert metrics["hands_tracked"] == 0


@pytest.mark.parametrize("part,placement,issue", [
    ("left_foot_index", (.57, .92, .13, 1), "left_backwards_foot"),
    ("right_wrist", (.4, .25, 0, 1), "right_elbow_fold"),
    ("left_ankle", (.57, .56, 0, 1), "left_knee_fold"),
    ("left_index", (.64, .44, 0, 1), "left_wrist_fold"),
    ("left_wrist", (.64, .83, 0, 1), "length_left_forearm"),
    ("left_knee", (.57, .73, 0, 0), "pose_incomplete"),  # plus missing right leg below
])
def test_reject_anatomy(part, placement, issue):
    current = pose()
    current[part] = placement
    if issue == "pose_incomplete":
        for joint in ("right_knee", "right_wrist", "right_elbow"):
            del current[joint]
    issues, _ = Anatomy(24, pose()).check(current, current)
    assert issue in issues


def test_impossible_rotation_and_sustained_float():
    p = pose()
    tracker = Anatomy(24)
    tracker.check(p, p)
    shifted = {name: (x, y - .1, z, c) for name, (x, y, z, c) in p.items()}
    p["left_wrist"] = (.6, .25, 0, 1)
    issues, metrics = tracker.check(shifted, p)
    assert "left_wrist_rotation" in issues and "sustained_float" not in issues
    assert metrics["projected_momentum"] > 0
    for _ in range(16):
        issues, _ = tracker.check(shifted, pose())
    assert "sustained_float" in issues


def test_hand_geometry_and_duplicate():
    p = pose()
    hands = [np.zeros((21, 3))] * 3
    issues, _ = Anatomy(24).check(p, p, hands)
    assert {"extra_hand", "finger_geometry"} <= set(issues)


def test_model_integrity(monkeypatch, tmp_path):
    monkeypatch.setattr(dance_models, "urlopen", lambda *_a, **_k: BytesIO(b"corrupt file"))
    with pytest.raises(ValueError, match="integrity"):
        dance_models.provision(tmp_path)
    assert not list(tmp_path.iterdir())


def test_unavailable_tracker_does_not_pass():
    assert PoseTracker(24).inspect(np.zeros((8, 8, 3)))["issues"] == ["pose_unavailable"]
