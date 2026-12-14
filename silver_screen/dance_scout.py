"""Suggest three-second floorwork windows for later full-frame inspection.

The rank is a heuristic, not a probability, technique check or approval.
Only local pose weights are used. No images leave the process for inference.
"""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from hashlib import sha256
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Timer

import numpy as np

from . import dance_intake as intake
from .dance_anatomy import _landmarks
from .dance_models import MODELS
from .dance_motion import footwork_evidence
from .hand_review import MODEL_DIR, POSE_MODEL
from .media_probe import _ffmpeg_path

_RATE = 6
_WINDOW = 3 * _RATE
_MAX_SAMPLES = 120 * _RATE


@contextmanager
def _detector():
    """Use the installed model without provisioning or running the hand model."""
    import mediapipe as mp

    for directory in (MODEL_DIR, Path.home() / ".cache/silver-screen/dance"):
        path = directory / POSE_MODEL
        if path.is_file() and sha256(path.read_bytes()).hexdigest() == MODELS[POSE_MODEL]:
            break
    else:
        raise ValueError("The verified local pose model is unavailable.")
    vision = mp.tasks.vision
    names = [key.name.lower() for key in vision.PoseLandmark]
    options = vision.PoseLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(path)), num_poses=2)
    with vision.PoseLandmarker.create_from_options(options) as detector:
        def detect(rgb):
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            poses = detector.detect(image).pose_landmarks
            if len(poses) != 1:
                return {}
            points = _landmarks(names, poses[0], poses[0])
            return {k: point for k, point in points.items()
                    if 0 <= point[0] < 1 and 0 <= point[1] < 1}

        yield detect


def _rank(poses, aspect, *, timing=None, latest=None):
    """Keep a rolling window of landmarks, then suppress near-duplicate picks."""
    window = deque(maxlen=_WINDOW)
    candidates = []
    for n, pose in enumerate(poses, 1):
        window.append(pose)
        if n < _WINDOW:
            continue
        track = list(window)
        metrics = footwork_evidence(track, aspect)
        if not metrics["confirmed"]:
            continue
        # Alternating frames form two disjoint measurements. One bad ankle
        # detection cannot generate travel in both. Each needs at least four
        # supported poses for the shared travel estimate.
        travel = min(footwork_evidence(track[k::2], aspect)["ankle_travel"] for k in (0, 1))
        if travel < .35:
            continue
        support = metrics["supported_frames"] / _WINDOW
        coverage = metrics["visible_leg_fraction"]
        # Beyond one torso length, prefer visibility over larger excursions.
        score = .45 * support + .35 * coverage + .20 * min(1., travel)
        start = (n - _WINDOW) / _RATE
        if latest is not None:
            # Validate the exact cut the centisecond phone slider will select.
            start = min(latest, round(start, 2))
        candidates.append(dict(start=start, end=start + 3, score=score,
                               supported_fraction=support, leg_coverage=coverage))

    picks = []
    for pick in sorted(candidates, key=lambda item: -item["score"]):
        if all(abs(pick["start"] - prior["start"]) >= 1.5 for prior in picks):
            if timing is not None:
                # The coarse 6 Hz signal can hide a missing 24 fps slot on
                # phone footage. Skip any cut that cannot actually be prepared.
                try:
                    intake._samples(*timing, pick["start"], 3 * intake._FPS)
                except ValueError:
                    continue
            picks.append(pick)
            if len(picks) == 3:
                break
    return picks


def _scan(path, metadata, detect):
    info, pts, tick = metadata
    ffmpeg = _ffmpeg_path()
    if not ffmpeg:
        raise ValueError("Dance Studio needs FFmpeg for the local scan.")
    scale = min(1., 640 / max(info["width"], info["height"]))
    w, h = max(1, round(info["width"] * scale)), max(1, round(info["height"] * scale))
    if info.get("hdr_transfer"):
        w, h = w + w % 2, h + h % 2  # 4:2:0 chroma grid for the SDR conversion
    # Round down so every proposed window fits even at fractional frame rates.
    samples = min(_MAX_SAMPLES, math.floor(info["duration"] * _RATE + 1e-8))
    command = [
        ffmpeg, "-nostdin", "-v", "error", "-xerror", "-err_detect", "explode",
        "-max_alloc", str(128 * 1024**2), *intake._INPUT, "-i", str(path),
        "-map", "0:v:0", "-an", "-sn", "-dn", "-filter_threads", "2",
        "-vf", f"setpts=PTS-STARTPTS,fps={_RATE},scale={w}:{h}{intake._sdr_filter(info)}",
        "-frames:v", str(samples),
        "-threads", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1",
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        def poses():
            for _ in range(samples):
                raw = proc.stdout.read(w * h * 3)
                if len(raw) != w * h * 3:
                    raise ValueError("Incomplete footwork scan. Check the source file.")
                yield detect(np.frombuffer(raw, np.uint8).reshape(h, w, 3))

        # Also bound a stalled read from a damaged input, not just wait().
        timeout = Timer(120, proc.kill)
        timeout.start()
        try:
            latest = math.floor((info["duration"] - 3 + 1e-8) * 100) / 100
            picks = _rank(poses(), w / h, timing=(pts, tick), latest=latest)
            if proc.wait(timeout=10):
                raise ValueError("Could not finish the footwork scan.")
            return picks
        finally:
            timeout.cancel()
            if proc.poll() is None:
                proc.kill()


def scout(video: bytes) -> list[dict]:
    """Rank up to three local MP4/MOV windows. A result never authorizes a render."""
    try:
        with TemporaryDirectory(prefix="dance-scout-") as root:
            path = intake._source(video, root)
            metadata = intake._read(path)
            if metadata[0]["duration"] < 3:
                raise ValueError("Provide at least three seconds at 24 fps or higher.")
            with _detector() as detect:
                return _scan(path, metadata, detect)
    except (ImportError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        raise ValueError("Local scan unavailable. Check FFmpeg and the pose model.") from exc
