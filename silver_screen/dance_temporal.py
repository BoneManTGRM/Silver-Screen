"""Local, every-frame dance QC and frame-exact replacement of rejected intervals.

Motion and appearance are screening signals, never proof of identity, correct
choreography or physically valid motion. Frames and descriptors stay in RAM.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from fractions import Fraction
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from PIL import Image

from .dance_anatomy import PoseTracker, SEGMENTS, TRACKED_JOINTS
from .face_review import COMPARATOR_FILE, DETECTOR_FILE, FaceReviewer, _SIMILARITY
from .hand_review import MODEL_DIR


@dataclass(frozen=True)
class _Video:
    width: int
    height: int
    fps: float
    frames: int


def _input(path):
    return ["-protocol_whitelist", "file", "-f", "mov", "-i", str(Path(path).resolve(strict=True))]


def _probe(path, *, allow_single_frame=False):
    """Reject unsafe sizes and nonuniform presentation timestamps before repair."""
    args = ["ffprobe", "-v", "error", "-select_streams", "v:0", *_input(path)]

    def query(fields):
        result = subprocess.run(
            [*args, "-show_entries", fields, "-of", "json"],
            capture_output=True, timeout=45,
        )
        if result.returncode:
            raise ValueError("Could not read local MP4 or MOV.")
        return json.loads(result.stdout)

    try:
        info = query("stream=width,height,avg_frame_rate,nb_frames:stream_side_data=rotation")["streams"][0]
        num, den = map(int, info["avg_frame_rate"].split("/"))
        rotation = sum(item.get("rotation", 0) for item in info.get("side_data_list", []))
        if rotation % 90:
            raise ValueError("Unsupported rotation")
        width, height = info["width"], info["height"]
        if rotation % 180:  # Match FFmpeg display orientation for iPhone MOVs.
            width, height = height, width
        v = _Video(width, height, num / den, int(info["nb_frames"]))
    except (KeyError, IndexError, ZeroDivisionError, ValueError) as exc:
        raise ValueError("Missing video stream, frame count or frame rate.") from exc
    minimum = 1 if allow_single_frame else 2
    if not (32 <= min(v.width, v.height) <= max(v.width, v.height) <= 4096
            and 1 <= v.fps <= 120 and minimum <= v.frames <= 120 * v.fps + 0.5):
        raise ValueError("Use a clip of at most 120 seconds, 120 fps and 4096 pixels per side.")
    pts = sorted(float(p.get("pts_time", "nan")) for p in query("packet=pts_time")["packets"])
    if len(pts) != v.frames or any(not math.isfinite(t) or abs((t - pts[0]) * v.fps - i) > .15
                                   for i, t in enumerate(pts)):
        raise ValueError("Expected a complete, constant-frame-rate render.")
    return v


def _decode(path, video):
    # Keep native frame cadence including duplicates. Scale spatially for inference only.
    scale = min(1., 960 / max(video.width, video.height))
    w, h = round(video.width * scale), round(video.height * scale)
    args = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "2", *_input(path),
            "-map", "0:v:0", "-fps_mode", "passthrough", "-vf", f"scale={w}:{h}",
            "-threads", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            for _ in range(video.frames):
                data = proc.stdout.read(w * h * 3)
                if len(data) != w * h * 3:
                    raise ValueError("Incomplete frame decode.")
                yield np.frombuffer(data, np.uint8).reshape(h, w, 3)
            if proc.stdout.read(1) or proc.wait(timeout=15):
                raise ValueError("Could not verify every frame.")
        finally:
            if proc.poll() is None:
                proc.kill()


def _visible(points, shape):
    h, w = shape[:2]
    return {key: np.array([x * w, y * h]) for key, (x, y, _, confidence) in points.items()
            if math.isfinite(confidence) and confidence >= .6 and 0 <= x < 1 and 0 <= y < 1}


def _appearance(rgb, points):
    """Measure cheek/wardrobe chroma and face shape in a rotating eye frame."""
    p = _visible(points, rgb.shape)
    features = {}
    regions = {
        "clothing": ("left_shoulder", "right_shoulder", "right_hip", "left_hip"),
        "face": ("left_eye", "right_eye", "mouth_right", "mouth_left"),
    }
    for region, names in regions.items():
        if not all(k in p for k in names):
            continue
        polygon = np.array([p[k] for k in names])
        if region == "face" and "nose" in p:
            axis = polygon[1] - polygon[0]
            size = np.linalg.norm(axis)
            if size < 6:
                continue
            basis = np.array([axis, [-axis[1], axis[0]]]) / size**2
            offsets = [p["nose"], polygon[2:].mean(0)] - polygon[:2].mean(0)
            features["landmarks"] = (offsets @ basis.T).ravel()
        contour = cv2.convexHull(np.int32(.8 * polygon + .2 * polygon.mean(0)))
        if cv2.contourArea(contour) < 20:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        mask = np.zeros((h, w), np.uint8)
        cv2.fillConvexPoly(mask, contour - (x, y), 1)
        pixels = cv2.cvtColor(rgb[y:y+h, x:x+w], cv2.COLOR_RGB2YCrCb)[mask > 0]
        features[region] = np.median(pixels[:, 1:], axis=0)
    return features


def _rgb8(image):
    return (isinstance(image, np.ndarray) and image.ndim == 3 and image.size > 0
            and image.shape[2] == 3 and image.dtype == np.uint8)


class _SoloReviewer(FaceReviewer):
    """Never select the best matching face from a group as the dancer."""

    def _features(self, source, *, limit):
        faces = super()._features(source, limit=2)
        return faces if len(faces) == 1 else []


def _face_reviewer(reference):
    # Reuse the private renderer's optional YuNet/SFace weights when installed.
    directory = MODEL_DIR if MODEL_DIR.is_dir() else Path.home() / ".cache/silver-screen/dance"
    if reference is None or not all((directory / name).is_file() for name in (DETECTOR_FILE, COMPARATOR_FILE)):
        return None
    photo = BytesIO()
    Image.fromarray(reference).save(photo, "PNG")
    reviewer = _SoloReviewer(directory, photo.getvalue())
    return reviewer if reviewer.reference else None


def _tracked_face(rgb, points):
    """Restrict matching to the tracked head, including rotated poses.

    Estimate front-facing opportunities independently of the face recognizer.
    A visible nose alone can localize a profile for a comparison, but it
    cannot establish that the performer should have been facing the camera.
    """
    p = _visible(points, rgb.shape)
    nose = p.get("nose")
    if nose is None:
        return None, False
    front = False
    radius = 48
    turns = 0
    if "left_eye" in p and "right_eye" in p:
        left, right = p["left_eye"], p["right_eye"]
        axis = left - right
        size = float(np.linalg.norm(axis))
        if size >= 6:
            delta = nose - .5*(left + right)
            # Roll-invariant offsets in units of interocular distance.
            along = abs(delta @ axis) / size**2
            normal = np.array([-axis[1], axis[0]])
            across = abs(delta @ normal) / size**2
            front = bool(along <= .45 and .05 <= across <= 1.4)
            # An inverted face can score as a different person even against
            # itself. Pick ONE upright view from the nose/eye geometry before
            # recognition. No best-of search, resampling or video edits.
            if .05 <= across <= 1.4:
                dx, dy = normal if delta @ normal > 0 else -normal
                if abs(dx) > abs(dy):
                    turns = -1 if dx > 0 else 1
                elif dy < 0:
                    turns = 2
            # Mirroring a normalized coordinate can turn 64.0 into
            # 64.00000000000006. Keep the crop identical across quarter turns.
            radius = max(radius, math.ceil(round(2.5*size, 8)))
    x, y = map(round, nose)
    crop = rgb[max(0, y-radius):y+radius, max(0, x-radius):x+radius]
    return np.rot90(crop, turns) if turns else crop, front


def _flow(previous, current, joints):
    """Estimate screen-space camera translation outside the performer hull."""
    flow = cv2.calcOpticalFlowFarneback(previous, current, None, .5, 3, 15, 3, 5, 1.2, 0)
    body = np.zeros_like(previous)
    if len(joints) >= 3:
        cv2.fillConvexPoly(body, cv2.convexHull(np.int32(list(joints.values()))), 1)
        body = cv2.dilate(body, np.ones((15, 15), np.uint8))
    background = body == 0
    if background.mean() < .1:
        background[:, :max(1, current.shape[1] // 12)] = True
        background[:, -max(1, current.shape[1] // 12):] = True
    camera = np.median(flow[background], axis=0)
    adjusted = cv2.warpAffine(previous, np.float32([[1, 0, camera[0]], [0, 1, camera[1]]]),
                              current.shape[::-1], borderMode=cv2.BORDER_REPLICATE)
    delta = (current.astype(float) - adjusted)[background]
    exposure = np.median(delta)
    change = (np.abs(delta - exposure) > 42).mean()
    residual = np.linalg.norm(flow - camera, axis=2)
    motion = np.percentile(residual[body > 0], 85) if body.any() else 0
    return camera, exposure, change, motion


class _Continuity:
    """Per-shot state. Positions and flow use a 256 pixel long edge."""

    def __init__(self, fps):
        self.fps = fps
        self.gray = None
        self.joints = {}
        self.velocity = {}
        self.camera = None
        self.exposure = 0
        self.slide = defaultdict(float)
        self.face = None
        self.repeats = 0

    def observe(self, rgb, points, face, issues):
        h, w = rgb.shape[:2]
        ratio = 256 / max(h, w)
        gray = cv2.cvtColor(cv2.resize(rgb, (max(1, round(w*ratio)), max(1, round(h*ratio))),
                                       interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
        joints = _visible(points, gray.shape)
        if self.gray is None:
            self.gray, self.joints, self.face = gray, joints, face
            return False
        # A real freeze permits small facial and fabric movement. Look for
        # repeated textured frames, allowing slight codec reconstruction noise.
        delta = cv2.mean(cv2.absdiff(self.gray, gray))[0]
        self.repeats = self.repeats + 1 if delta < .04 and gray.std() > 5 else 0
        camera, exposure, change, motion = _flow(self.gray, gray, self.joints)
        if abs(exposure) > 28:
            issues.add("lighting_jump")
        if exposure * self.exposure < -12**2:
            issues.add("flicker")
        if change > .3:
            issues.add("background_discontinuity")
        if self.camera is not None and np.linalg.norm(camera - self.camera) > 6:
            issues.add("camera_jerk")
        if face is not None and self.face is not None and np.linalg.norm(face - self.face) > .65:
            issues.add("facial_landmark_jump")

        velocity = {key: joints[key] - self.joints[key] - camera for key in joints.keys() & self.joints.keys()}
        speeds = [np.linalg.norm(v) for key, v in velocity.items()
                  if key.endswith(("_shoulder", "_elbow", "_hip", "_wrist", "_knee", "_ankle"))]
        if max(speeds, default=0) > max(44, 1000 / self.fps):
            issues.add("skeleton_jump")
        if any(np.linalg.norm(v - self.velocity[k]) > max(52, 1200 / self.fps)
               for k, v in velocity.items() if k in self.velocity):
            issues.add("trajectory_jump")

        # Suspect sliding only during sustained, flat contact at the lowest visible plane.
        floor = max((p[1] for p in joints.values()), default=0)
        for side in ("left", "right"):
            heel, toe = side + "_heel", side + "_foot_index"
            if (heel in velocity and toe in velocity and min(joints[heel][1], joints[toe][1]) > floor - 6
                    and max(abs(velocity[k][1]) for k in (heel, toe)) < 1.3
                    and np.linalg.norm(velocity[heel] - velocity[toe]) < 1.8):
                self.slide[side] += velocity[heel][0]
                if abs(self.slide[side]) > 10:
                    issues.add("foot_slide")
            else:
                self.slide[side] = 0
        self.gray, self.joints, self.face = gray, joints, face
        self.velocity, self.camera, self.exposure = velocity, camera, exposure
        return bool(len(speeds) >= 4 and np.percentile(speeds, 75) * self.fps > 16 and motion * self.fps > 9)


def _runs(indices):
    start = end = None
    for i in sorted(indices):
        if start is None:
            start = i
        elif i != end:
            yield start, end
            start = i
        end = i + 1
    if start is not None:
        yield start, end


def _identity_coverage(boundaries, fps, comparisons, front, failures, required):
    """Separate unavailable evidence from a measured mismatch.

    All thresholds are screening heuristics. Profile and inverted frames
    need not match continuously. A long take still needs evidence over time,
    and an apparently visible face may not disappear from review for long.
    Never bridge a cut with a match from another shot.
    """
    segments = []
    for a, b in zip(boundaries, boundaries[1:]):
        frames = set(range(a, b))
        missed = frames - comparisons
        visible = frames & front
        missed_front = visible & missed
        longest = max((stop-first for first, stop in _runs(missed)), default=0)
        # At least two actual comparisons per second, capped for low frame
        # rates. Avoid demanding all frames in a short self-occlusion.
        minimum = min(b-a, math.ceil(2*(b-a)/fps))
        segments.append(dict(first_frame=a, end_frame=b, minimum_comparisons=minimum,
                             compared_frames=b-a-len(missed), front_frames=len(visible),
                             front_compared_frames=len(visible)-len(missed_front),
                             longest_gap_seconds=round(longest/fps, 3)))
        if not required:
            continue
        missing = set()
        if b-a-len(missed) < minimum:
            missing.update(missed)
        # Allow turns. A blind interval covering most of a take, or three
        # full seconds even in a long take, still needs review.
        for first, stop in _runs(missed):
            if stop-first >= max(1.5*fps, min(3*fps, .6*(b-a))):
                missing.update(range(first, stop))
        # Require coverage of at least half the front-facing opportunities
        # and localize continuous half-second dropouts even on a long take.
        if len(visible) >= .25*fps and 2*len(missed_front) > len(visible):
            missing.update(missed_front)
        for first, stop in _runs(missed_front):
            if stop-first >= .5*fps:
                missing.update(range(first, stop))
        if missing:
            failures["identity_unverified"].update(missing)
    return dict(required=required, by_segment=segments,
                front_frames=len(front), front_compared_frames=len(front & comparisons),
                front_unverified_frames=len(front - comparisons),
                front_coverage=len(front & comparisons)/len(front) if front else None,
                longest_gap_seconds=max(s["longest_gap_seconds"] for s in segments))


def _remeasured(code, metrics, features, *, previous_landmarks=None):
    """Can this frame actually rule out the prior defect?

    Missing hands and foreshortened or hidden limbs suppress individual
    checks. A cleaner list of alerts alone cannot establish a repair.
    """
    if code in {"finger_geometry", "hand_unresolved", "extra_hand"}:
        # The old hand alert is not side-specific, so require both.
        return metrics.get("hands_tracked") == 2
    if code.startswith("length_"):
        segment = code.removeprefix("length_").replace("_", " ")
        return segment in metrics.get("compared_segments", ())
    if code.endswith("_rotation"):
        return code + "_degrees" in metrics
    if code.endswith("_fold"):
        return code.removesuffix("_fold") + "_degrees" in metrics
    if code.endswith("_backwards_foot"):
        return code.removesuffix("_backwards_foot") + "_foot_direction_degrees" in metrics
    if code.endswith("_appearance_drift"):
        return code.removesuffix("_appearance_drift") in features
    if code == "facial_landmark_jump":
        return previous_landmarks is not None and "landmarks" in features
    return True


def inspect_video(path, *, cuts=(), expected_seconds=None, reference_rgb=None, min_active_fraction=0.,
                  pose_sink: list | None = None, require_identity=False, closing_face=False,
                  segment_references=None, _repair_checks=None):
    """Inspect all presentation frames. Intervals are half-open in seconds.

    Require sustained comparison coverage per cut when require_identity is set.
    closing_face independently requires matches in at least a quarter of
    the final half-second. Neither option substitutes color for a match.
    segment_references overrides the shared reference with one RGB8 photo
    per cut interval, in chronological order.
    """
    v = _probe(path)
    if not 0 <= min_active_fraction <= 1:
        raise ValueError("Motion threshold must be between zero and one.")
    boundaries = sorted({0, v.frames, *(round(c * v.fps) for c in cuts)})
    if boundaries[0] < 0 or boundaries[-1] > v.frames:
        raise ValueError("Cut outside the source.")
    failures = defaultdict(set)
    activity = set()
    checked = defaultdict(int)
    coverage = {
        "joint_frames": dict.fromkeys(TRACKED_JOINTS, 0),
        "segment_frames": dict.fromkeys(SEGMENTS, 0),
        "both_hands_frames": 0,
        "one_hand_frames": 0,
        "all_segments_frames": 0,
        "all_reference_segments_frames": 0,
        "balance_frames": 0,
    }
    if segment_references is not None:
        if len(segment_references) != len(boundaries)-1:
            raise ValueError("Provide exactly one identity photo per cut interval.")
        if not all(_rgb8(photo) for photo in segment_references):
            raise ValueError("Each segment reference must be a nonempty RGB8 image.")
    elif not _rgb8(reference_rgb):
        reference_rgb = None
    reviewers_available = []
    reviewer = None
    face_comparisons = set()
    face_matches = set()
    front_frames = set()
    oriented = set()
    baseline = {}
    with ExitStack() as stack:
        for i, rgb in enumerate(_decode(path, v)):
            if i in boundaries:
                stack.close()
                if segment_references is not None:
                    reference_rgb = segment_references[len(reviewers_available)]
                if i == 0 or segment_references is not None:
                    try:
                        reviewer = _face_reviewer(reference_rgb) if reference_rgb is not None else None
                    except (cv2.error, OSError, ValueError, RuntimeError):
                        if not (require_identity or closing_face):
                            raise
                        reviewer = None
                reviewers_available.append(reviewer is not None)
                tracker = stack.enter_context(PoseTracker(v.fps, reference_rgb))
                continuity = _Continuity(v.fps)
                last_seen = dict.fromkeys(TRACKED_JOINTS, i - 1)
                if (i == 0 or segment_references is not None) and reference_rgb is not None:
                    baseline = _appearance(reference_rgb, tracker.reference_points)
            result = tracker.inspect(rgb)
            points = result["points"]
            if pose_sink is not None:
                pose_sink.append(points)
            issues = set(result["issues"])
            if not points:
                issues.add("pose_missing")
            metrics = result.get("metrics", {})
            for key in metrics.get("visible_joints", ()):
                coverage["joint_frames"][key] += 1
                last_seen[key] = i
            compared = metrics.get("compared_segments", ())
            for key in compared:
                coverage["segment_frames"][key] += 1
            if len(compared) == len(SEGMENTS):
                coverage["all_segments_frames"] += 1
                if metrics.get("reference_calibrated"):
                    coverage["all_reference_segments_frames"] += 1
            coverage["balance_frames"] += int("projected_inertia" in metrics)
            coverage["both_hands_frames"] += int(metrics.get("hands_tracked") == 2)
            coverage["one_hand_frames"] += int(metrics.get("hands_tracked") == 1)
            # Brief self-occlusion is expected during a spin. A half-second
            # blind interval in a limb chain needs explicit review.
            if metrics and reference_rgb is not None:
                for joint, seen in last_seen.items():
                    if joint.endswith(("_heel", "_foot_index")):
                        continue
                    if i - seen == math.ceil(v.fps * .5):
                        failures["joint_unresolved_" + joint].update(range(seen + 1, i + 1))
                    elif i - seen > math.ceil(v.fps * .5):
                        failures["joint_unresolved_" + joint].add(i)
            features = _appearance(rgb, points)
            if _repair_checks is not None and i in _repair_checks:
                _repair_checks[i] = {code for code in _repair_checks[i]
                                     if not _remeasured(code, metrics, features,
                                                        previous_landmarks=continuity.face)}
            for key, threshold in (("clothing", 44), ("face", 35)):
                if key in features:
                    checked[key] += 1
                    if np.linalg.norm(features[key] - baseline.setdefault(key, features[key])) > threshold:
                        issues.add(key + "_appearance_drift")
            crop, front = _tracked_face(rgb, points)
            if "landmarks" in features:
                oriented.add(i)
            if front:
                front_frames.add(i)
            if reviewer is not None and crop is not None:
                try:
                    score = reviewer._frame_score(Image.fromarray(crop))
                    if score is not None and (isinstance(score, (bool, np.bool_)) or not math.isfinite(score)
                                              or abs(score) > 1.00001):
                        raise ValueError("Invalid similarity score.")
                except (cv2.error, OSError, TypeError, ValueError, RuntimeError):
                    issues.add("identity_review_failed")
                    score = None
                if score is not None:
                    face_comparisons.add(i)
                    checked["face_model"] += 1
                    if score < _SIMILARITY:
                        issues.add("identity_drift")
                    else:
                        face_matches.add(i)
            if continuity.observe(rgb, points, features.get("landmarks"), issues):
                activity.add(i)
            if continuity.repeats >= max(3, math.ceil(.25*v.fps)):
                failures["repeated_frames"].update(range(i-continuity.repeats+1, i+1))
            for code in issues:
                failures[code].add(i)
    identity_coverage = _identity_coverage(boundaries, v.fps, face_comparisons,
                                           front_frames, failures, require_identity)
    compared_by_segment = [s["compared_frames"] for s in identity_coverage["by_segment"]]
    closing_start = max(boundaries[-2], v.frames - max(1, round(v.fps * .5)))
    closing = range(closing_start, v.frames)
    closing_matches = len(face_matches.intersection(closing))
    closing_front = len(face_matches.intersection(closing, front_frames))
    minimum = math.ceil(len(closing)/4) if closing_face else 0
    # A side profile can resemble the reference without facing the camera.
    # Use pose evidence when reliable, never claim to measure eye contact.
    orientation_available = len(oriented.intersection(closing)) >= len(closing)/2
    identity_coverage.update(closing_required_matches=minimum,
                             closing_orientation_available=orientation_available,
                             closing_front_matched_frames=closing_front,
                             matched_ranges=[list(pair) for pair in _runs(face_matches)])
    if closing_matches < minimum or (orientation_available and closing_front < minimum):
        failures["closing_face_unverified"].update(closing)
    identity = dict(reviewer_available=all(reviewers_available), reviewer_by_segment=reviewers_available,
                    compared_frames=len(face_comparisons), matched_frames=len(face_matches),
                    mismatched_frames=len(face_comparisons) - len(face_matches),
                    compared_by_segment=compared_by_segment, closing_matched_frames=closing_matches)
    intervals = set(range(v.frames)).difference(boundaries)
    fraction = len(activity) / max(1, len(intervals))
    if fraction < min_active_fraction:
        failures["insufficient_motion"] = intervals - activity or {0}
    if expected_seconds is not None and abs(v.frames - expected_seconds * v.fps) > .501:
        failures["duration_mismatch"].update(range(v.frames))
    bad = set().union(*failures.values())
    if len(boundaries) > 2:
        spans = [(a, b) for a, b in zip(boundaries, boundaries[1:]) if not bad.isdisjoint(range(a, b))]
    else:
        spans = _runs(bad)

    def span(a, b):
        return dict(start=a / v.fps, end=b / v.fps, first_frame=a, end_frame=b)

    return dict(passed=not failures, frames=v.frames, width=v.width, height=v.height, fps=v.fps,
                active_fraction=fraction, appearance_frames=dict(checked), anatomy_coverage=coverage,
                identity_review=identity, identity_coverage=identity_coverage,
                issues=[dict(code=code, **span(a, b)) for code in sorted(failures) for a, b in _runs(failures[code])],
                repairs=[span(a, b) for a, b in spans])


def replace_segment(path, patch, start, end, output, *, cuts=(), reference_rgb=None, min_active_fraction=0.,
                    require_identity=False, closing_face=False):
    """Reinspect the whole candidate. Only retain strict improvements, never interpolate."""
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    v = _probe(path)
    a, b = round(start * v.fps), round(end * v.fps)
    # A one-frame flash can be repaired with one real replacement picture.
    # A single frame still cannot be submitted as a dance take.
    replacement = _probe(patch, allow_single_frame=True) if b - a == 1 else _probe(patch)
    if (not 0 <= a < b <= v.frames or b - a != replacement.frames
            or (v.width, v.height) != (replacement.width, replacement.height)
            or abs(v.fps - replacement.fps) > .001):
        raise ValueError("The retake must match the exact frame count, frame rate and dimensions.")
    opts = dict(cuts=tuple(cuts), reference_rgb=reference_rgb, min_active_fraction=min_active_fraction,
                require_identity=require_identity, closing_face=closing_face,
                expected_seconds=v.frames / v.fps)
    original = inspect_video(path, **opts)
    parts = [(0, 0, a), (1, 0, b-a), (0, b, v.frames)]
    filters, labels = [], []
    for index, (source, first, last) in enumerate(parts):
        if last > first:
            label = f"[p{index}]"
            filters.append(f"[{source}:v:0]trim=start_frame={first}:end_frame={last},setpts=PTS-STARTPTS{label}")
            labels.append(label)
    # Concat loses nominal FPS. Reassign timestamps by frame index after joining,
    # preserving each original frame and the final sample's duration.
    fps = Fraction(v.fps).limit_denominator(1_000_000)
    filters.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0,settb={1/fps},setpts=N[v]")

    def defects(report):
        return {(issue["code"], i) for issue in report["issues"]
                for i in range(issue["first_frame"], issue["end_frame"])}

    def matches(report):
        ranges = report.get("identity_coverage", {}).get("matched_ranges", ())
        return {i for first, stop in ranges for i in range(first, stop)}

    with TemporaryDirectory(dir=output.parent) as tmp:
        candidate = Path(tmp) / "candidate.mp4"
        args = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "2", *_input(path),
                "-threads", "2", *_input(patch), "-filter_complex", ";".join(filters),
                "-map", "[v]", "-map", "0:a:0?", "-map_metadata", "-1", "-c:a", "copy",
                "-c:v", "libx264", "-threads", "2", "-crf", "14", "-pix_fmt", "yuv420p",
                "-r", str(fps), "-fps_mode", "cfr", str(candidate)]
        subprocess.run(args, capture_output=True, check=True, timeout=300)
        before = defects(original)
        # Only carry check names and frame indices between passes. Never
        # export keypoints, face features or footage in the report.
        unchecked = defaultdict(set)
        identity_codes = {"identity_drift", "identity_review_failed"}
        for code, frame in before:
            if code not in identity_codes:
                unchecked[frame].add(code)
        report = inspect_video(candidate, **opts, _repair_checks=unchecked)
        after = defects(report)
        resolved = before - after
        # A lost detection cannot turn a mismatched face into a repaired one.
        # Check the actual affected frames, not the clip-wide match count.
        restored = {i for code, i in resolved if code in identity_codes}
        retained = matches(original).intersection(range(a, b))
        if report["frames"] != v.frames:
            report["repair_blocked"] = "frame_count"
        elif after - before:
            report["repair_blocked"] = "new_defects"
        elif not any(a <= i < b for _, i in resolved):
            report["repair_blocked"] = "no_local_improvement"
        elif (restored | retained) - matches(report):
            report["repair_blocked"] = "identity_unverified"
        elif any(code in unchecked.get(i, ()) for code, i in resolved):
            report["repair_blocked"] = "tracking_unverified"
        report["saved"] = "repair_blocked" not in report
        if report["saved"]:
            candidate.chmod(0o600)
            os.link(candidate, output)
        return report
