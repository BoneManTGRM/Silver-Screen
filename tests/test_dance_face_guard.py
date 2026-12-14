"""Local coverage and repair checks with simulated landmarks and face comparisons."""

from contextlib import nullcontext
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from silver_screen import dance_temporal as qc


FRONT = {"left_eye": (.46, .32, 0, .99), "right_eye": (.54, .32, 0, .99),
         "mouth_left": (.47, .42, 0, .99), "mouth_right": (.53, .42, 0, .99),
         "nose": (.50, .38, 0, .99)}
PROFILE = {**FRONT, "nose": (.61, .38, 0, .99)}
BACK = {"left_shoulder": (.33, .53, 0, .95)}


@pytest.fixture
def inspect(monkeypatch):
    rgb = np.full((160, 224, 3), 75, np.uint8)
    monkeypatch.setattr(qc._Continuity, "observe", lambda *_: True)

    def run(scores, poses=None, **kwargs):
        timeline = iter(poses if poses is not None else [FRONT]*len(scores))
        pose = SimpleNamespace(reference_points={}, inspect=lambda _: {
            "issues": [], "points": next(timeline)})
        monkeypatch.setattr(qc, "PoseTracker", lambda *_: nullcontext(pose))
        monkeypatch.setattr(qc, "_probe", lambda _: qc._Video(224, 160, 24, len(scores)))
        monkeypatch.setattr(qc, "_decode", lambda *_: iter([rgb]*len(scores)))
        # Only tracked frames are eligible for comparisons.
        values = iter(s for i, s in enumerate(scores) if poses is None or "nose" in poses[i])
        reviewer = SimpleNamespace(_frame_score=lambda _: next(values))
        monkeypatch.setattr(qc, "_face_reviewer", lambda _: reviewer)
        result = qc.inspect_video("private", reference_rgb=rgb, require_identity=True, **kwargs)
        json.dumps(result, allow_nan=False)
        return result

    return run


def test_one_match_cannot_certify_long_take(inspect):
    result = inspect([.9] + [None]*71)
    assert not result["passed"]
    assert result["issues"] == [dict(code="identity_unverified", start=1/24, end=3.,
                                     first_frame=1, end_frame=72)]
    measured = result["identity_coverage"]
    assert measured["by_segment"][0]["minimum_comparisons"] == 6
    assert measured["front_coverage"] == pytest.approx(1/72)
    assert measured["longest_gap_seconds"] == pytest.approx(2.958)


def test_visible_dropout_localized_and_spin_occlusion_tolerated(inspect):
    scores = [.92]*18 + [None]*12 + [.89]*18
    result = inspect(scores)
    assert not result["passed"]
    assert result["repairs"] == [dict(start=.75,end=1.25,first_frame=18,end_frame=30)]
    assert result["identity_coverage"]["front_unverified_frames"] == 12
    # A missing comparison on a turned head is not evidence of drift.
    result = inspect(scores, [FRONT]*18 + [PROFILE]*12 + [FRONT]*18)
    assert result["passed"]
    assert result["identity_coverage"]["front_coverage"] == 1
    assert result["identity_coverage"]["front_frames"] == 36


def test_no_tracked_head_cannot_claim_a_background_face(inspect):
    result = inspect([.99]*72, [FRONT]*12 + [BACK]*60)
    assert result["identity_review"]["matched_frames"] == 12
    assert result["issues"][0]["code"] == "identity_unverified"
    assert result["issues"][0]["first_frame"] == 12
    assert result["identity_coverage"]["longest_gap_seconds"] == 2.5


def test_segment_coverage_resets_at_cuts(inspect):
    result = inspect([.93]*24 + [None]*23 + [.9], cuts=(1,))
    assert [s["front_compared_frames"] for s in result["identity_coverage"]["by_segment"]] == [24, 1]
    assert result["repairs"] == [dict(start=1.,end=2.,first_frame=24,end_frame=48)]


def test_closing_half_second_cannot_rest_on_a_single_matching_frame(inspect):
    scores = [.9]*12 + [.9] + [None]*11
    result = inspect(scores, closing_face=True)
    assert not result["passed"]
    assert result["identity_coverage"]["closing_required_matches"] == 3
    assert {i["code"] for i in result["issues"]} == {"closing_face_unverified"}
    assert inspect(scores[:-2] + [.9, .9], closing_face=True)["passed"]


def test_matching_profile_does_not_establish_frontal_finish(inspect):
    profiles = [PROFILE]*24
    assert inspect([.98]*24, profiles)["passed"]
    result = inspect([.98]*24, profiles, closing_face=True)
    assert result["identity_coverage"]["closing_orientation_available"]
    assert result["identity_coverage"]["closing_front_matched_frames"] == 0
    assert result["issues"][0]["code"] == "closing_face_unverified"


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), True, 2., "yes"])
def test_invalid_similarity_cannot_count_as_match_or_silent_gap(inspect, invalid):
    result = inspect([.92]*23 + [invalid])
    assert result["identity_review"]["matched_frames"] == 23
    assert result["issues"][0]["code"] == "identity_review_failed"
    assert result["issues"][0]["first_frame"] == 23


def test_tracking_crops_background_tolerates_roll_and_declines_ambiguity(monkeypatch):
    image = np.zeros((240, 240, 3), np.uint8)
    image[:, :40] = 255
    rotated = {k:(1-y,x,z,c) for k,(x,y,z,c) in FRONT.items()}
    for pose in (FRONT, rotated):
        crop, front = qc._tracked_face(image, pose)
        assert front and not crop.any()
    assert qc._tracked_face(image, BACK) == (None,False)
    reviewer = object.__new__(qc._SoloReviewer)
    monkeypatch.setattr(qc.FaceReviewer, "_features", lambda *a, **kw: ["face1","face2"])
    assert reviewer._features(None, limit=6) == []


@pytest.mark.parametrize("matched,accepted", [([[0,1], [5,12]],False), ([[0,12]],True)])
def test_repair_needs_new_matches_on_drift_frames(monkeypatch, tmp_path, matched, accepted):
    checks = []
    def inspect(path, **kwargs):
        checks.append(kwargs)
        issues = [dict(code="identity_drift",first_frame=1,end_frame=5)] if path=="original" else []
        return dict(frames=12, issues=issues, identity_coverage=dict(matched_ranges=matched))

    monkeypatch.setattr(qc, "inspect_video", inspect)
    monkeypatch.setattr(qc, "_probe", lambda f: qc._Video(200, 320, 12, 12 if f=="original" else 4))
    monkeypatch.setattr(qc, "_input", lambda path: [])
    monkeypatch.setattr(qc.subprocess, "run", lambda args, **kw: Path(args[-1]).touch())
    output = tmp_path/"edit.mp4"
    result = qc.replace_segment("original","replacement",1/12,5/12,output,
                                require_identity=True, closing_face=True)
    assert result["saved"] == output.exists() == accepted
    assert len(checks) == 2 and all(c["require_identity"] and c["closing_face"] for c in checks)


@pytest.mark.parametrize("turns", [0, 1, 2, 3])
def test_rolled_face_gets_one_upright_comparison_without_resampling(turns):
    image = np.random.default_rng(23).integers(0, 256, (240, 320, 3), dtype=np.uint8)
    pose = dict(FRONT)
    expected, _ = qc._tracked_face(image, pose)
    for _ in range(turns):
        pose = {k: (y, 1 - x, z, c) for k, (x, y, z, c) in pose.items()}
    rotated = np.rot90(image, turns)
    crop, front = qc._tracked_face(rotated, pose)
    assert front and np.array_equal(crop, expected)
    assert np.shares_memory(crop, rotated)
