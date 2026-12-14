"""Conservative monocular breaking checks. A flag requests review, not a diagnosis.

MediaPipe world coordinates are estimates. Use the performer's own reference
for proportions. Projected balance assumes a locked camera and level floor.
No pixel data leaves the process or is written to the model cache.
"""
from __future__ import annotations

from collections import deque
from contextlib import ExitStack
from math import acos, degrees, dist, isfinite
from pathlib import Path
from statistics import median

import numpy as np

from .dance_models import provision
from .hand_review import MODEL_DIR, HAND_MODEL, POSE_MODEL, measure_body_changes

Points = dict[str, tuple[float, float, float, float]]
_SIDES = ("left_", "right_")
_CORE = ("shoulder", "elbow", "wrist", "hip", "knee", "ankle")
TRACKED_JOINTS = tuple(s + k for s in _SIDES for k in (*_CORE, "heel", "foot_index"))
_CONTACT = ("heel", "foot_index", "index", "wrist", "elbow", "knee", "hip", "shoulder", "ear")
# Approximate segment mass concentrated at adjacent landmarks, per side.
_MASS = dict(shoulder=.145, elbow=.025, wrist=.01, hip=.185, knee=.075, ankle=.025, ear=.035)


def _visible(points: Points) -> dict[str, np.ndarray]:
    return {name: np.array(point[:3], dtype=float) for name, point in points.items()
            if point[3] >= .55 and all(map(isfinite, point))}


def _segments():
    segments = {"shoulders": ("left_shoulder", "right_shoulder"), "hips": ("left_hip", "right_hip")}
    for side in ("left", "right"):
        for label, a, b in (
            ("torso", "shoulder", "hip"), ("upper arm", "shoulder", "elbow"),
            ("forearm", "elbow", "wrist"), ("thigh", "hip", "knee"), ("shin", "knee", "ankle"),
        ):
            segments[f"{side} {label}"] = (f"{side}_{a}", f"{side}_{b}")
    return segments


SEGMENTS = _segments()


def _lengths(world):
    return {name: dist(world[a], world[b]) for name, (a, b) in SEGMENTS.items()
            if a in world and b in world}


def _angle(a, b):
    cosine = np.dot(a, b) / max(1e-10, np.linalg.norm(a) * np.linalg.norm(b))
    return degrees(acos(float(np.clip(cosine, -1, 1))))


def _joint_checks(world, side, metrics):
    issues = []
    p = {k.removeprefix(side): v for k, v in world.items() if k.startswith(side)}
    for start, joint, end, minimum in (
        ("shoulder", "elbow", "wrist", 15), ("hip", "knee", "ankle", 12),
        ("elbow", "wrist", "index", 48), ("knee", "ankle", "foot_index", 32),
    ):
        if {start, joint, end} <= p.keys():
            a, b = p[start] - p[joint], p[end] - p[joint]
            angle = _angle(a, b)
            metrics[side + joint + "_degrees"] = angle
            if angle < minimum or min(np.linalg.norm(a), np.linalg.norm(b)) < .012:
                issues.append(side + joint + "_fold")
    # Project the foot onto the plane normal to the shin. In a bent knee
    # stance the toes normally point away from the thigh in that plane.
    if {"hip", "knee", "ankle", "foot_index", "heel"} <= p.keys():
        shin = p["knee"] - p["ankle"]
        shin /= max(np.linalg.norm(shin), 1e-6)
        forward = p["knee"] - p["hip"]
        forward -= shin * np.dot(forward, shin)
        if np.linalg.norm(forward) < .11:
            # Almost straight legs: use pelvis facing direction for upright stances.
            if not {"left_hip", "right_hip"} <= world.keys() or shin[1] > -.8:
                return issues
            forward = np.cross(world["left_hip"] - world["right_hip"], shin)
        toe = p["foot_index"] - p["heel"]
        toe -= shin * np.dot(toe, shin)
        if np.linalg.norm(toe) > .06 and np.linalg.norm(forward) > 1e-6:
            direction = _angle(forward, toe)
            metrics[side + "foot_direction_degrees"] = direction
            if direction > 145:
                issues.append(side + "backwards_foot")
    return issues


def _finger_checks(hands):
    issues = []
    if len(hands) > 2:
        issues.append("extra_hand")
    for hand in hands:
        if len(hand) != 21 or not np.isfinite(hand).all():
            issues.append("hand_unresolved")
            continue
        palm = dist(hand[0], hand[9])
        for start in (1, 5, 9, 13, 17):
            bones = np.diff(hand[start:start + 4], axis=0)
            if (any(not .045 * palm < np.linalg.norm(b) < .95 * palm for b in bones)
                    or any(_angle(-a, b) < 35 for a, b in zip(bones, bones[1:]))):
                issues.append("finger_geometry")
                break
    return issues


class Anatomy:
    """State for one continuous camera take. Reset at confirmed cuts."""

    def __init__(self, fps: float, reference: Points | None = None):
        if not isfinite(fps) or not 0 < fps <= 1000:
            raise ValueError("Invalid frame rate")
        self.fps = fps
        self.baseline = _lengths(_visible(reference or {}))
        # A single detection can contain both torso chains and just two arms.
        # Require actual leg measurements before claiming character calibration.
        self.calibrated = all(self.baseline.get(name, 0) > .01 for name in SEGMENTS)
        self.floor_samples = deque(maxlen=max(3, round(fps)))
        self.previous = {}
        self.center = self.floor = None
        self.air = self.imbalance = 0

    def check(self, points: Points, world: Points, hands=(), *, aspect=1.0):
        image = _visible(points)
        visible = {k for k, (x, y, _) in image.items() if 0 <= x < 1 and 0 <= y < 1}
        xyz = {k: v for k, v in _visible(world).items() if k in visible}
        metrics = {"reference_calibrated": self.calibrated, "hands_tracked": len(hands),
                   "visible_joints": sorted(xyz.keys() & set(TRACKED_JOINTS)),
                   "compared_segments": []}
        issues = _finger_checks(hands)
        lengths = _lengths(xyz)
        # Require both torso chains and enough limbs to avoid treating
        # occlusion, a partial crop or tracker dropout as clean anatomy.
        if len(lengths) < 8 or not {"left torso", "right torso"} <= lengths.keys():
            issues.append("pose_incomplete")
        elif any(length <= .01 for length in lengths.values()):
            issues.append("collapsed_segment")
        elif not self.baseline:
            self.baseline = lengths
        else:
            changed = measure_body_changes(self.baseline, lengths)
            if changed is not None:
                metrics["compared_segments"] = sorted(
                    k for k, length in lengths.items() if self.baseline.get(k, 0) > .01 and length > .01
                )
                for label in changed:
                    issues.append("length_" + label.replace(" ", "_"))
                # A driver can start side-on with one forearm hidden. Calibrate
                # newly visible segments once at the original torso scale.
                if not self.calibrated:
                    scale = median(self.baseline[k] / lengths[k] for k in metrics["compared_segments"]
                                   if k in ("shoulders", "hips", "left torso", "right torso"))
                    for k, length in lengths.items():
                        if length > .01:
                            self.baseline.setdefault(k, length * scale)
            else:
                issues.append("proportions_unresolved")
        for side in _SIDES:
            issues.extend(_joint_checks(xyz, side, metrics))
            for a, b in (("shoulder", "elbow"), ("elbow", "wrist"),
                         ("hip", "knee"), ("knee", "ankle")):
                start, end = side + a, side + b
                if {start, end} <= xyz.keys() and {start, end} <= self.previous.keys():
                    angle = _angle(xyz[end] - xyz[start], self.previous[end] - self.previous[start])
                    metrics[end + "_rotation_degrees"] = angle
                    if angle > 80 and angle * self.fps > 1700:
                        issues.append(end + "_rotation")
        self.previous = xyz
        if any(not 0 <= image[name][i] <= 1 for name in image for i in (0, 1)
               if name.endswith(_CORE)):
            issues.append("body_cropped")
        self._balance({k: image[k] for k in visible}, aspect, metrics, issues)
        return sorted(set(issues)), metrics

    def _balance(self, image, aspect, metrics, issues):
        weights = {s + part: weight for part, weight in _MASS.items()
                   for s in _SIDES if s + part in image}
        if sum(weights.values()) < .8:
            issues.append("balance_unresolved")
            self.center = None
            return
        xy = {k: v[:2] * (aspect, 1) for k, v in image.items()}
        com = np.average([xy[k] for k in weights], weights=list(weights.values()), axis=0)
        inertia = sum(mass * dist(com, xy[k]) ** 2 for k, mass in weights.items())
        metrics.update(center_x=float(com[0] / aspect), center_y=float(com[1]),
                       projected_inertia=inertia)
        # Unit total mass. Velocity is projected momentum in frame heights/s.
        speed = dist(self.center, com) * self.fps if self.center is not None else 0
        metrics["projected_momentum"] = speed
        self.center = com
        candidates = {s + k: xy[s + k] for s in _SIDES for k in _CONTACT if s + k in xy}
        lowest = max(y for _, y in candidates.values())
        # A forward kick can project below the floor for several frames.
        # Raise the floor estimate only with a majority of observations over
        # a second. Keep the original plane through a jump.
        self.floor_samples.append(float(lowest))
        if self.floor is None:
            self.floor = lowest
        elif len(self.floor_samples) == self.floor_samples.maxlen:
            self.floor = max(median(self.floor_samples), self.floor)
        support = {k: x for k, (x, y) in candidates.items() if max(self.floor, lowest) - y < .045}
        metrics["contacts"] = list(support)
        self.air = 0 if support else self.air + 1
        if self.air > .65 * self.fps:
            issues.append("sustained_float")
        if support:
            lo, hi = min(support.values()), max(support.values())
            # Static two-support approximation only, not measured force.
            if hi - lo > .025 and speed < .2:
                metrics["right_support_fraction"] = float(np.clip((com[0] - lo) / (hi - lo), 0, 1))
            unbalanced = speed < .2 and not lo - .085 <= com[0] <= hi + .085
            self.imbalance = self.imbalance + 1 if unbalanced else 0
            if self.imbalance > .4 * self.fps:
                issues.append("unsupported_balance")
        else:
            self.imbalance = 0


def _landmarks(names, landmarks, normalized):
    return {name: (p.x, p.y, p.z, min(n.visibility or 0, n.presence or 0))
            for name, p, n in zip(names, landmarks, normalized)}


class PoseTracker:
    """Inspect each RGB frame independently, without smoothing away a defect."""

    def __init__(self, fps: float, reference_rgb: np.ndarray | None = None):
        self.resources = ExitStack()
        self.fps = fps
        self.reference_rgb = reference_rgb
        self.reference_points = {}
        self.available = False

    def __enter__(self):
        try:
            import mediapipe as mp

            self.mp = mp
            models = provision(MODEL_DIR if MODEL_DIR.is_dir() else Path.home() / ".cache/silver-screen/dance")
            vision = mp.tasks.vision
            self.names = [key.name.lower() for key in vision.PoseLandmark]
            self.pose = self.resources.enter_context(vision.PoseLandmarker.create_from_options(
                vision.PoseLandmarkerOptions(
                    base_options=mp.tasks.BaseOptions(model_asset_path=str(models / POSE_MODEL)),
                    num_poses=2)))
            self.hands = self.resources.enter_context(vision.HandLandmarker.create_from_options(
                vision.HandLandmarkerOptions(
                    base_options=mp.tasks.BaseOptions(model_asset_path=str(models / HAND_MODEL)),
                    num_hands=3)))
            reference = {}
            if self.reference_rgb is not None:
                self.reference_points, reference, count = self._detect(self._image(self.reference_rgb))
                if count != 1:
                    self.reference_points, reference = {}, {}
                else:
                    reference = {k: point for k, point in reference.items()
                                 if all(0 <= v < 1 for v in self.reference_points[k][:2])}
            self.anatomy = Anatomy(self.fps, reference)
            self.available = True
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, AttributeError):
            self.resources.close()
        return self

    def _image(self, rgb):
        if rgb.ndim != 3 or rgb.shape[2] != 3 or not rgb.size or rgb.dtype != np.uint8:
            raise ValueError("Expected RGB8")
        return self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))

    def _detect(self, image):
        result = self.pose.detect(image)
        if not result.pose_landmarks:
            return {}, {}, 0
        norm = result.pose_landmarks[0]
        return (_landmarks(self.names, norm, norm),
                _landmarks(self.names, result.pose_world_landmarks[0], norm), len(result.pose_landmarks))

    def inspect(self, rgb: np.ndarray) -> dict:
        def failed(reason):
            return dict(points={}, world={}, issues=[reason], metrics={})

        if not self.available:
            return failed("pose_unavailable")
        try:
            image = self._image(rgb)
            points, world, count = self._detect(image)
            if not points:
                # Never interpret a gap as one frame of angular acceleration.
                self.anatomy.previous = {}
                self.anatomy.center = None
                return failed("pose_missing")
            hands = [[(p.x, p.y, p.z) for p in hand]
                     for hand in self.hands.detect(image).hand_world_landmarks]
            issues, metrics = self.anatomy.check(points, world, hands, aspect=rgb.shape[1] / rgb.shape[0])
            if count > 1:
                issues.append("extra_body")
            if self.reference_rgb is not None and not self.anatomy.calibrated:
                issues.append("reference_pose_incomplete")
            return dict(points=points, world=world, issues=issues, metrics=metrics)
        except (RuntimeError, ValueError, TypeError, IndexError, AttributeError):
            return failed("pose_unavailable")

    def __exit__(self, *_):
        self.available = False
        self.resources.close()
