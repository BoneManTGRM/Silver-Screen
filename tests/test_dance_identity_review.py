"""No model downloads, private media, frame storage or provider calls."""
import json
from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
import pytest

from silver_screen import dance_temporal as qc


@pytest.fixture
def inspect(monkeypatch):
    rgb = np.full((48, 32, 3), 75, np.uint8)
    monkeypatch.setattr(qc, "_probe", lambda _: qc._Video(32, 48, 8, 8))
    monkeypatch.setattr(qc, "_decode", lambda *_: iter([rgb]*8))
    pose = SimpleNamespace(reference_points={}, inspect=lambda _: {
        "issues": [], "points": {"nose": (.5, .2, 0., .9)}})
    monkeypatch.setattr(qc, "PoseTracker", lambda *_: nullcontext(pose))
    monkeypatch.setattr(qc._Continuity, "observe", lambda *_: True)

    def run(scores=None, reference=rgb, cuts=(.5,), **options):
        values = iter(scores or ())
        reviewer = SimpleNamespace(_frame_score=lambda _: next(values)) if scores else None
        monkeypatch.setattr(qc, "_face_reviewer", lambda _: reviewer)
        return qc.inspect_video("private", cuts=cuts, reference_rgb=reference, **options)
    return run


def test_reference_and_available_reviewer_required_only_when_requested(inspect):
    assert inspect()["passed"]
    for result in (inspect(require_identity=True),
                   inspect([1.]*8, reference=None, require_identity=True),
                   inspect([1.]*8, reference=np.zeros((0,0,3), np.uint8), require_identity=True)):
        assert not result["passed"]
        assert not result["identity_review"]["reviewer_available"]
        assert result["identity_review"]["compared_by_segment"] == [0, 0]
        assert [i["code"] for i in result["issues"]] == ["identity_unverified"]
        assert len(result["repairs"]) == 2


def test_occlusion_is_allowed_but_each_cut_needs_evidence(inspect):
    scores = [None, .76, None, None, None, None, .99, None]
    result = inspect(scores, require_identity=True, closing_face=True)
    assert result["passed"] and result["identity_review"] == {
        "reviewer_available": True, "reviewer_by_segment": [True, True], "compared_frames": 2, "matched_frames": 2,
        "mismatched_frames": 0, "compared_by_segment": [1,1], "closing_matched_frames": 1}
    scores[6] = float("nan")
    result = inspect(scores, require_identity=True)
    assert not result["passed"]
    assert result["repairs"] == [dict(first_frame=4, end_frame=8, start=.5, end=1.)]
    assert result["identity_review"]["compared_by_segment"] == [1,0]
    json.dumps(result, allow_nan=False)


def test_one_mismatch_rejects_even_with_matches(inspect):
    result = inspect([.92]*6 + [.759, .91], require_identity=True, closing_face=True)
    assert not result["passed"] and result["identity_review"]["mismatched_frames"] == 1
    assert [(i["code"],i["first_frame"]) for i in result["issues"]] == [("identity_drift",6)]
    assert [r["first_frame"] for r in result["repairs"]] == [4]


def test_closing_match_must_be_in_final_half_second_and_final_shot(inspect):
    scores = [.9]*4 + [None]*4
    assert inspect(scores, cuts=(), require_identity=True)["passed"]
    result = inspect(scores, cuts=(), require_identity=True, closing_face=True)
    assert not result["passed"]
    assert result["issues"] == [dict(code="closing_face_unverified", first_frame=4, end_frame=8,
                                     start=.5, end=1.)]
    assert inspect([None]*4 + [.9] + [None]*3, cuts=(), closing_face=True)["passed"]
    result = inspect([.9]*7 + [None], cuts=(.875,), closing_face=True)
    assert not result["passed"] and result["issues"][0]["first_frame"] == 7


def test_segment_reference_switches_pose_face_and_wardrobe(monkeypatch):
    a = np.full((48,32,3), 45, np.uint8)
    b = np.full_like(a, 205)
    monkeypatch.setattr(qc, "_probe", lambda _: qc._Video(32, 48, 8, 8))
    monkeypatch.setattr(qc, "_decode", lambda *_: iter([a]*4 + [b]*4))
    used = []

    def tracker(fps, reference):
        used.append(int(reference[0,0,0]))
        return nullcontext(SimpleNamespace(reference_points={}, inspect=lambda _: {
            "issues": [], "points": {"nose": (.5, .2, 0., .9)}}))

    def reviewer(reference):
        return SimpleNamespace(_frame_score=lambda frame: .95 if np.array_equal(frame, reference) else .25)

    monkeypatch.setattr(qc, "PoseTracker", tracker)
    monkeypatch.setattr(qc, "_face_reviewer", reviewer)
    monkeypatch.setattr(qc, "_appearance", lambda rgb, _: {"clothing": rgb[0,0,:].astype(float)})
    options = dict(cuts=[.5], reference_rgb=b, require_identity=True, closing_face=True)
    report = qc.inspect_video("private", segment_references=[a,b], **options)
    assert used == [45,205] and report["passed"]
    assert report["identity_review"]["compared_by_segment"] == [4,4]
    swapped = qc.inspect_video("private", segment_references=[a,a], **options)
    assert {i["code"] for i in swapped["issues"]} == {
        "identity_drift", "clothing_appearance_drift", "closing_face_unverified"}
    assert [r["first_frame"] for r in swapped["repairs"]] == [4]
    with pytest.raises(ValueError, match="per cut interval"):
        qc.inspect_video("private", segment_references=[a], **options)
    with pytest.raises(ValueError, match="RGB8"):
        qc.inspect_video("private", segment_references=[None,b], **options)
