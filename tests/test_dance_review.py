"""No images or worker requests. Exercise the portable report and mobile UI."""
from copy import deepcopy
import json

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

from silver_screen.dance_review import render_report, review_html, review_summary


def issue(code, start, stop):
    return dict(code=code, first_frame=start, end_frame=stop)


def test_overlapping_flags_count_once_and_show_first_timecodes():
    report = dict(passed=False, frames=72, fps=24, issues=[
        issue("right_ankle_fold", 20, 24), issue("length_left_thigh", 12, 20),
        issue("left_knee_rotation", 12, 14), issue("joint_unresolved_right_wrist", 18, 36),
        issue("identity_drift", 60, 74)])
    before = deepcopy(report)
    summary = review_summary(report)
    assert report == before
    assert summary["status"] == "failed"
    assert summary["flagged_frames"] == 36
    assert summary["lanes"] == dict(failed=[[12,24],[60,72]], unverified=[[18,36]])
    assert [g["timecode"] for g in summary["groups"]] == ["00:00.500","00:02.500","00:00.750"]
    assert [g["severity"] for g in summary["groups"]] == ["failed","failed","unverified"]
    assert len(summary["groups"][0]["codes"]) == 3
    html = review_html(summary)
    assert "36 of 72" in html and "00:03.000" in html
    assert "Right ankle fold" in html and "Face continuity" in html
    assert html.count("<details>") == 3


def test_seconds_cue_and_clip_level_findings_preserve_scope():
    report = dict(passed=False, frames=149, fps=30, issues=[
        dict(code="floorwork_unconfirmed", start=2.5, end=5),
        dict(code="rotation_unconfirmed", start=1.5),
        dict(code="native_format_mismatch"),
        issue("extra_hand", 149, 180)])
    summary = review_summary(report)
    assert summary["unbounded_issues"] == 3
    assert summary["lanes"] == dict(failed=[], unverified=[[75,149]])
    assert summary["flagged_frames"] == 74
    assert summary["issues"][0]["first_frame"] == 45 and "end_frame" not in summary["issues"][0]
    assert "00:01.500" in review_html(summary)
    assert all("first_frame" not in e for e in summary["issues"][2:])


@pytest.mark.parametrize("code", ["pose_missing", "pose_unavailable", "hand_unresolved",
                                  "floorwork_unconfirmed", "closing_face_unverified", "identity_review_failed"])
def test_inconclusive_tracking_is_never_called_a_confirmed_defect(code):
    summary = review_summary(dict(passed=False, frames=24, fps=24, issues=[issue(code,0,24)]))
    assert summary["status"] == "unverified"
    assert summary["flagged_frames"] == 24 and not summary["lanes"]["failed"]
    html = review_html(summary)
    assert "Unverified" in html and "Check failed" not in html


def test_empty_run_missing_fps_and_false_pass_do_not_suggest_clearance():
    for report in ({}, dict(passed=True, issues=[]), dict(passed=True, fps=float("nan"), frames=72, issues=[]),
                   dict(passed=True, frames=72, fps=24, issues="bad"), dict(passed=False, frames=72, fps=24)):
        summary = review_summary(report)
        assert summary["status"] == "unverified"
        assert "Incomplete results" in review_html(summary)
        json.dumps(summary, allow_nan=False)
    summary = review_summary(dict(issues=[issue("left_backwards_foot",3,6)], frames=24, passed=True))
    assert "Frame 3" in review_html(summary) and summary["status"]=="failed"
    summary = review_summary(dict(passed=True, frames=72, fps=24, issues=[]))
    assert summary["status"] == "screened" and "Verify the performance" in review_html(summary)


def test_untrusted_values_never_reach_html_or_download(monkeypatch):
    secret = "<script>alert('sensitive')</script>"
    report = dict(issues=[dict(code=secret, start=0, end=3, note=secret), secret, None, {}],
                  frames=90, fps=30, passed=False, digest=secret, path=secret,
                  identity_review={"matched_frames":np.int64(3), "photo":secret, "compared_frames":secret},
                  identity_coverage={"front_coverage":np.float64(.5), "front_frames":6,
                                     "longest_gap_seconds":float("inf")},
                  footwork=[{"move":secret, "supported_frames":np.int64(9)}],
                  beat_alignment=[{"beat":1.5, "nearest_hit_ms":-42, "path":secret}],
                  repairs=[dict(first_frame=0, end_frame=90, patch=secret)])
    import streamlit as st
    saved = []
    monkeypatch.setattr(st, "html", lambda text: saved.append(text))
    monkeypatch.setattr(st, "download_button", lambda *a, **kw: saved.append(a[1].decode()))
    from contextlib import nullcontext
    monkeypatch.setattr(st, "expander", lambda *a, **kw: nullcontext())
    monkeypatch.setattr(st, "json", lambda value, **kw: saved.append(json.dumps(value, allow_nan=False)))
    render_report(report, key="source")
    assert all("sensitive" not in item and "<script>" not in item for item in saved)
    exported = json.loads(saved[1])
    assert exported == json.loads(saved[2])
    assert exported["identity_review"] == {"matched_frames":3}
    assert exported["identity_coverage"] == {"front_coverage":.5, "front_frames":6}
    assert exported["footwork"] == [{"supported_frames":9}]
    assert exported["beat_alignment"] == [{"beat":1.5, "nearest_hit_ms":-42}]
    assert exported["repairs"] == [{"first_frame":0, "end_frame":90}]
    assert exported["groups"][0]["codes"] == ["unknown_check"]
    assert exported["status"] == "unverified"


def test_long_noisy_timeline_has_bounded_markup_and_exact_download():
    summary = review_summary(dict(frames=14400, fps=120, issues=[
        issue("foot_slide",n,n+1) for n in range(1,14400,2)]))
    assert len(summary["issues"]) == summary["flagged_frames"] == 7200
    html = review_html(summary)
    assert len(html) < 12000 and "02:00.000" in html


def test_streamlit_allows_multiple_reports_with_identical_input():
    app = AppTest.from_string("""
from silver_screen.dance_review import render_report
report = dict(frames=24, fps=24, issues=[dict(code='pose_missing',first_frame=3,end_frame=4)], passed=False)
render_report(report, key='source')
render_report(report, key='output')
""", default_timeout=40).run()
    assert not app.exception and not app.error
    assert len(app.get("download_button")) == len(app.expander) == 2


def test_face_coverage_distinguishes_unanchored_driver_from_missing_evidence():
    info = dict(required=False, front_frames=36, front_unverified_frames=36, closing_required_matches=0,
                by_segment=[dict(first_frame=0, end_frame=72, minimum_comparisons=6,
                                 compared_frames=0, path="private")])
    report = dict(frames=72, fps=24, identity_coverage=info,
                  identity_review=dict(compared_frames=0), passed=True, issues=[])
    assert review_summary(report)["identity_coverage"] == {"required":False}
    info.update(required=True, closing_required_matches=3)
    report.update(passed=False, issues=[issue("identity_unverified", 0, 72)])
    result = review_summary(report)
    assert result["status"] == "unverified"
    assert result["identity_coverage"]["front_unverified_frames"] == 36
    assert result["identity_coverage"]["closing_required_matches"] == 3
    assert result["identity_coverage"]["by_segment"][0]["minimum_comparisons"] == 6
    assert "private" not in json.dumps(result)
