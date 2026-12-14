"""Local inspection summaries. Never export the input dictionary as-is.

Issue ranges are half-open and refer to the inspected clip. A missing end
means a cue, not proof that all subsequent frames are defective.
"""
from __future__ import annotations

from collections import defaultdict
from html import escape
import json
import math
from numbers import Real


# Only these codes and locally written labels can reach the review file.
# Unknown analyzer output may contain filenames or provider diagnostics.
_CHECKS = {
    "Face continuity": (
        "Compare the face, eyes and braids with the selected photo at normal speed and ¼ speed.",
        "identity_drift face_appearance_drift facial_landmark_jump",
    ),
    "Face verification": (
        "Choose a clear single-person photo and a take with a visible face. Check the closing expression.",
        "identity_unverified closing_face_unverified identity_review_failed",
    ),
    "Body shape": (
        "Check elbows, knees, fingers and shoes through the turn. Replace any visibly distorted interval.",
        "collapsed_segment extra_body extra_hand finger_geometry",
    ),
    "Floor contact": (
        "Follow the planted shoe and supporting hand. Check for sliding or a break in contact.",
        "foot_slide sustained_float unsupported_balance",
    ),
    "Movement": (
        "Watch the affected step against the reference and the beat. Check for stalls and sudden jumps.",
        "skeleton_jump trajectory_jump repeated_frames insufficient_motion "
        "reference_motion_mismatch footwork_reference_mismatch freeze_unstable limb_motion_mismatch",
    ),
    "Step verification": (
        "Check the entire step or revolution with both shoes and the supporting hand in view.",
        "floorwork_unconfirmed rotation_unconfirmed freeze_unconfirmed",
    ),
    "Body tracking": (
        "Use a clear view of one performer. Keep the hands, hips and shoes inside the frame.",
        "pose_missing pose_incomplete reference_pose_incomplete hand_unresolved "
        "proportions_unresolved balance_unresolved",
    ),
    "Pose tracking offline": (
        "Check the local pose models before inspecting again.",
        "pose_unavailable",
    ),
    "Camera and wardrobe": (
        "Review the background, lighting and clothing on either side of the change.",
        "lighting_jump flicker background_discontinuity camera_jerk clothing_appearance_drift",
    ),
    "Framing and format": (
        "Check full-body framing, duration, dimensions and native frame rate before export.",
        "body_cropped duration_mismatch native_format_mismatch reference_below_24_fps",
    ),
    "Rejected original": (
        "Replace this rejected source. You can keep the original for review.",
        "original_rejected",
    ),
    "Other checks": (
        "Check the original clip and inspect again. The analyzer returned an unfamiliar finding.",
        "unknown_check",
    ),
}
_INCOMPLETE = {"Face verification", "Step verification", "Body tracking", "Pose tracking offline", "Other checks"}
_CATEGORY = {code: group for group, (_, codes) in _CHECKS.items() for code in codes.split()}
for _side in ("left", "right"):
    for _joint in ("elbow", "knee", "wrist", "ankle"):
        for _suffix in ("rotation", "fold"):
            _CATEGORY[f"{_side}_{_joint}_{_suffix}"] = "Body shape"
    for _joint in ("shoulder", "hip", "elbow", "knee", "wrist", "ankle"):
        _CATEGORY[f"joint_unresolved_{_side}_{_joint}"] = "Body tracking"
    for _bone in ("torso", "upper_arm", "forearm", "thigh", "shin"):
        _CATEGORY[f"length_{_side}_{_bone}"] = "Body shape"
    _CATEGORY[f"{_side}_backwards_foot"] = "Body shape"
_CATEGORY.update(length_hips="Body shape", length_shoulders="Body shape")


def _number(value):
    if isinstance(value, Real) and not isinstance(value, bool) and -1e9 <= value <= 1e9:
        number = float(value)
        return int(number) if number.is_integer() else number
    return None


def _metrics(item, names):
    if not isinstance(item, dict):
        return {}
    return {name: n for name in names.split() if (n := _number(item.get(name))) is not None}


def _rows(items, names):
    if not isinstance(items, (tuple, list)):
        return []
    return [row for item in items if (row := _metrics(item, names))]


def _identity_coverage(report):
    coverage = report.get("identity_coverage")
    if not isinstance(coverage, dict):
        return {}
    metrics = _metrics(coverage, "front_frames front_compared_frames front_unverified_frames "
                       "front_coverage longest_gap_seconds closing_required_matches")
    if isinstance(coverage.get("required"), bool):
        metrics["required"] = coverage["required"]
        compared = _metrics(report.get("identity_review"), "compared_frames")
        if not coverage["required"] and not compared.get("compared_frames") and not metrics.get("closing_required_matches"):
            # A motion reference may have no identity target at all.
            return {"required": False}
    if "by_segment" in coverage:
        metrics["by_segment"] = _rows(coverage["by_segment"], "first_frame end_frame minimum_comparisons "
                                     "compared_frames front_frames front_compared_frames longest_gap_seconds")
    return metrics


def _time(seconds):
    minutes, ms = divmod(round(seconds * 1000), 60000)
    return f"{minutes:02d}:{ms//1000:02d}.{ms%1000:03d}"


def _event(issue, frames, fps):
    if not isinstance(issue, dict):
        issue = {"code": issue}
    code = issue.get("code")
    if not isinstance(code, str) or code not in _CATEGORY:
        code = "unknown_check"
    group = _CATEGORY[code]
    item = dict(code=code, group=group,
                severity="unverified" if group in _INCOMPLETE else "failed")
    start = _number(issue.get("start"))
    first = _number(issue.get("first_frame"))
    end = _number(issue.get("end_frame"))
    if not isinstance(first, int):
        if start is None or start < 0:
            return item
        if fps is None:
            return dict(item, timecode=_time(start), start=start)
        first = round(start*fps)
        stop = _number(issue.get("end"))
        end = round(stop*fps) if stop is not None else None
    if first < 0 or (frames and first >= frames):
        return item
    item["first_frame"] = first
    if fps:
        item.update(start=first/fps, timecode=_time(first/fps))
    if isinstance(end, int) and end > first:
        item["end_frame"] = min(frames, end) if frames else end
        if fps:
            item["end"] = item["end_frame"]/fps
    return item


def _merge(intervals):
    """Union overlapping and adjacent flags without double counting."""
    merged = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def review_summary(report: dict) -> dict:
    """Build the portable report without media, identifiers or free-form input."""
    frames, fps = (_number(report.get(k)) for k in ("frames", "fps"))
    if not isinstance(frames, int) or frames <= 0:
        frames = None
    if fps is None or not 1 <= fps <= 120:
        fps = None
    raw = report.get("issues")
    events = [_event(issue, frames, fps) for issue in raw] if isinstance(raw, (list, tuple)) else []
    groups = defaultdict(list)
    for event in events:
        groups[event["group"]].append(event)

    def first_key(item):
        return (item.get("start", math.inf), item.get("first_frame", math.inf))

    findings = []
    for title, group in groups.items():
        first = min(group, key=first_key)
        finding = dict(title=title, action=_CHECKS[title][0], severity=first["severity"],
                       codes=sorted({e["code"] for e in group}))
        for k in ("first_frame", "start", "timecode"):
            if k in first:
                finding[k] = first[k]
        findings.append(finding)
    findings.sort(key=lambda g: (g["severity"], first_key(g), g["title"]))
    lanes = {level: _merge((e["first_frame"], e["end_frame"]) for e in events
                           if e["severity"] == level and "end_frame" in e)
             for level in ("failed", "unverified")}
    spans = _merge(lanes["failed"] + lanes["unverified"])
    status = "unverified"
    if any(g["severity"] == "failed" for g in findings):
        status = "failed"
    elif report.get("passed") is True and frames and fps and isinstance(raw, (list, tuple)) and not events:
        status = "screened"

    return dict(schema="silver-screen.inspection.v1", status=status,
                frame_convention="Zero-based. The end frame is excluded. Times are relative to this clip.",
                frames=frames, fps=fps, **_metrics(report, "width height active_fraction"),
                identity_coverage=_identity_coverage(report),
                identity_review=_metrics(report.get("identity_review"),
                    "compared_frames matched_frames mismatched_frames closing_matched_frames"),
                anatomy_coverage=_metrics(report.get("anatomy_coverage"),
                    "both_hands_frames one_hand_frames all_segments_frames all_reference_segments_frames balance_frames"),
                motion_match=_metrics(report.get("motion_match"),
                    "coverage degrees_p90 leg_coverage leg_degrees_p90 arm_coverage arm_degrees_p90"),
                take_matches=_rows(report.get("take_matches"),
                    "first_frame end_frame coverage degrees_p90 arm_coverage arm_degrees_p90 leg_coverage leg_degrees_p90"),
                footwork=_rows(report.get("footwork"),
                    "start end tracked_frames supported_frames visible_leg_fraction ankle_travel leg_coverage leg_degrees_p90 crossing_changes weaker_ankle_travel "
                    "extension_frames sweep_sides shoe_separation_travel"),
                holds=_rows(report.get("holds"),
                    "start end first_frame end_frame frames tracked_frames supported_frames drift_torsos"),
                beat_alignment=_rows(report.get("beat_alignment"), "beat nearest_hit_ms"),
                repairs=_rows(report.get("repairs"), "first_frame end_frame start end"),
                lanes=lanes, flagged_frames=sum(b-a for a, b in spans),
                unbounded_issues=sum("end_frame" not in e for e in events),
                groups=findings, issues=sorted(events, key=first_key))


def _track(spans, frames, color):
    # Quantize bars only for display. A single frame remains visible on a
    # phone. The portable file retains the exact half-open ranges.
    bars = _merge((a*200//frames, math.ceil(b*200/frames)) for a, b in spans)
    return "".join(f'<i style="left:{a/2}%;width:{(b-a)/2}%;background:{color}"></i>'
                   for a, b in bars)


_CSS = """
<style>
.ss-review {padding:16px;border-radius:14px;background:#142132;color:#f2f5fa;
  font:14px/1.5 system-ui,sans-serif;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.ss-review .sr-flex {display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:4px 8px}
.ss-review .sr-badge {font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.06em}
.ss-review .sr-muted {font-size:12px;color:#c3cfdd}
.ss-review .sr-map {display:grid;grid-template-columns:auto 1fr;gap:4px 10px;
  align-items:center;margin:12px 0 6px;font-size:12px}
.ss-review .sr-track {background:#35465a;border-radius:2px;overflow:hidden;position:relative;height:10px}
.ss-review .sr-track i {position:absolute;height:100%;min-width:2px}
.ss-review details {padding-top:8px;margin-top:8px;border-top:1px solid #35465a}
.ss-review summary {cursor:pointer;padding:6px 0}
.ss-review summary:focus-visible {outline:2px solid #e6af59;outline-offset:2px}
.ss-review .sr-reason {margin-top:6px;font-size:12px;color:#c3cfdd}
</style>
"""


def review_html(summary: dict) -> str:
    """Render the sanitized summary as a responsive, script-free frame map."""
    frames, fps = summary["frames"], summary["fps"]
    label, color = {"failed": ("Check failed", "#ff9d96"), "unverified": ("Unverified", "#e6af59"),
                    "screened": ("Screened", "#9ad9c2")}[summary["status"]]
    parts = [_CSS, '<section class="ss-review" aria-label="Frame inspection">',
             f'<div class="sr-flex"><strong>Frame map</strong>'
             f'<span class="sr-badge" style="color:{color}">{label}</span></div>']
    if frames and summary["flagged_frames"]:
        parts.append(f'<div class="sr-muted">{summary["flagged_frames"]} of {frames} frames marked</div>'
                     '<div class="sr-map">')
        for level, title, tint in (("failed", "Failed", "#e48680"), ("unverified", "Unverified", "#e6af59")):
            spans = summary["lanes"][level]
            if spans:
                parts.append(f'<span>{title}</span><div class="sr-track" aria-hidden="true">'
                             + _track(spans, frames, tint) + '</div>')
        start, end = (_time(0), _time(frames/fps)) if fps else ("Frame 0", f"Frame {frames-1}")
        parts.append(f'<span></span><div class="sr-flex sr-muted"><span>{start}</span>'
                     f'<span>{end}</span></div></div>')
    if summary["unbounded_issues"]:
        parts.append('<div class="sr-muted">Some checks have no frame range.</div>')
    if summary["groups"]:
        parts.append('<div class="sr-muted">Open a check for review steps. Times mark the first cue.</div>')
    elif summary["status"] == "screened":
        parts.append('<div>No flags. Verify the performance at normal speed and ¼ speed.</div>')
    else:
        parts.append('<div>Incomplete results. Inspect the clip again before approval.</div>')
    for group in summary["groups"]:
        failed = group["severity"] == "failed"
        tag, tint = ("Failed", "#ff9d96") if failed else ("Unverified", "#e6af59")
        cue = group.get("timecode") or (f'Frame {group["first_frame"]}' if "first_frame" in group else "Clip")
        labels = " · ".join(escape(c.replace("_", " ").capitalize()) for c in group["codes"])
        parts.append(f'<details><summary><strong>{escape(group["title"])}</strong>'
                     f'<span class="sr-muted" style="display:block"><span style="color:{tint}">{tag}</span> · {escape(cue)}</span>'
                     f'</summary>{escape(group["action"])}<div class="sr-reason">{labels}</div></details>')
    return "".join(parts) + "</section>"


def render_report(report: dict, *, key: str) -> None:
    """Use a stable key per slot so identical clips can appear side by side."""
    import streamlit as st

    summary = review_summary(report)
    st.html(review_html(summary))
    st.download_button("Save inspection report", json.dumps(summary, ensure_ascii=False, allow_nan=False,
                       indent=2).encode("utf-8"), "dance-inspection.json", "application/json",
                       key="dance-inspection-" + key)
    with st.expander("Frame ranges and measurements"):
        st.json(summary, expanded=False)
