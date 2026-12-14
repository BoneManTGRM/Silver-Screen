"""Paired evaluation of submitted native dance outputs. Never starts a GPU job."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
from math import ceil, isfinite
from statistics import median
from subprocess import SubprocessError

from . import dance_studio as studio
from .dance_trials import MODELS as APPROACHES, formats


def _measure(data, sheet, start, end, anchor, driver):
    reference, track = driver
    # The Dancer 5 s window is 149/30 s. Inspect every native frame including
    # overhang, but restrict timing and pose comparisons to the scored window.
    options = {}
    if sheet.get("require_identity"):
        options = dict(require_identity=True, closing_face=bool(
            sheet.get("closing_face") and end == sheet["duration"]))
    report, poses = studio.inspect(data, None, anchor=anchor, **options)
    fps = report["fps"]
    aspect = report["width"] / report["height"]
    frames = report["frames"]
    issues = report["issues"]
    if abs(frames - (end-start)*fps) > 1.001:
        issues.append({"code": "duration_mismatch"})
    usable = poses[:ceil((end-start)*fps)]
    match = studio.match_motion(track, usable, start, reference["fps"],
                                reference["width"]/reference["height"],
                                output_fps=fps, output_aspect=aspect)
    studio.check_motion_match(report, match, 0, len(usable))
    studio.motion.check_holds(report, usable, sheet, start=start, end=end)
    studio.check_footwork(report, usable, sheet, start=start, end=end, driver=driver)
    beats = sheet["music"]["beats"]
    timing = studio.beat_alignment(usable, fps, aspect, beats, start, end)
    offsets = [abs(item["nearest_hit_ms"]) for item in timing if item["nearest_hit_ms"] is not None]
    rotations = []
    for shot in sheet["shots"]:
        a, b = shot["start"], shot["end"]
        if shot["power"] and start <= a < b <= end:
            section = usable[ceil((a-start)*fps):ceil((b-start)*fps)]
            evidence = studio.motion.rotation_evidence(section, aspect)
            rotations.append(dict(start=a, end=b, confirmed=evidence))
            if not evidence:
                issues.append(dict(code="rotation_unconfirmed", start=a-start, end=b-start))
    report.update(passed=not issues, motion_match=match, beat_alignment=timing, rotations=rotations)
    codes = {issue["code"] for issue in issues}
    flagged = {i for issue in issues if "first_frame" in issue
               for i in range(issue["first_frame"], issue["end_frame"])}
    row = dict(status="flagged" if issues else "screened", width=report["width"], height=report["height"],
               frames=frames, fps=fps, seconds=round(frames/fps, 4),
               activity=report["active_fraction"], flagged_frames=len(flagged),
               flagged_fraction=len(flagged) / frames,
               all_segments=report.get("anatomy_coverage", {}).get("all_reference_segments_frames"),
               pose_coverage=match["coverage"],
               pose_p90_degrees=match["degrees_p90"] if match["coverage"] else None,
               face_frames=report["appearance_frames"].get("face_model", 0),
               detected_hits=len(offsets), beats=sum(start <= b < end for b in beats),
               median_abs_hit_ms=median(offsets) if offsets else None,
               rotation=all(r["confirmed"] for r in rotations) if rotations else None,
               flags=", ".join(sorted(codes)))
    return row, report, codes


def benchmark(sheet, start, anchor, driver, clips, *, duration=5):
    """Evaluate native MP4 bytes keyed by APPROACHES against one full driver.

    The caller supplies the same (report, poses) from inspect_driver, authorized
    identity image bytes and timing sheet for every candidate. This routine
    cannot authenticate upstream generation settings or visual quality.
    """
    end = start + duration
    if not anchor or not (isfinite(start) and isfinite(end) and 0 <= start < end <= sheet["duration"]):
        raise ValueError("Choose an identity anchor and a window inside the score.")
    if set(clips).difference(APPROACHES):
        raise ValueError("Unknown comparison approach.")
    ref, track = driver
    if not track or len(track) != ref["frames"] or abs(len(track) - ref["fps"]*sheet["duration"]) > .501:
        raise ValueError("Reference track must cover the exact routine.")
    digests = {name: sha256(data).hexdigest() for name, data in clips.items() if data}
    counts = Counter(digests.values())
    reasons = set() if ref["passed"] else {"reference_failed"}
    results, reports, native_formats = [], {}, set()
    for name in APPROACHES:
        digest = digests.get(name)
        if not digest:
            results.append(dict(approach=name, status="missing"))
            reasons.add("missing")
            continue
        if counts[digest] > 1 or digest == ref.get("digest"):
            results.append(dict(approach=name, status="duplicate"))
            reasons.add("duplicate")
            continue
        try:
            row, report, codes = _measure(clips[name], sheet, start, end, anchor, driver)
        except (ValueError, SubprocessError):
            results.append(dict(approach=name, status="unreadable"))
            reasons.add("unreadable")
            continue
        reasons.update(codes & {"duration_mismatch", "pose_unavailable", "reference_pose_incomplete",
                                "identity_unverified", "identity_review_failed"})
        native_formats.add((row["width"], row["height"], row["fps"], row["frames"]))
        expected_fps = formats()[name]
        row.update(expected_fps=expected_fps, matches_pipeline_fps=abs(row["fps"]-expected_fps) < .001,
                   matches_requested_size=(row["width"], row["height"]) == tuple(sheet["size"]))
        reports[name] = report
        results.append(dict(approach=name, **row))
    return dict(start=start, end=end, results=results, reports=reports,
                comparable=not reasons, reasons=sorted(reasons),
                identical_format=len(reports) == len(APPROACHES) and len(native_formats) == 1)
