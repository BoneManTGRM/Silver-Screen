"""Verify the small native files at the dance worker boundary.

Measure actual decoded pictures, including near the overlap between windows.
This checks container and cadence only. Pose, likeness, and human review
still run separately against the original take.
"""
from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .ai_video import VideoGenerationError
from .dance_motion import ANIMATE_WINDOW, _frame_count


def _measure(data: bytes, *, frames: int, fps: int, size, driver=False):
    if not isinstance(data, bytes) or data[4:8] != b"ftyp" or (driver and len(data) > 64 * 1024**2):
        raise ValueError("Expected a prepared MP4.")
    with TemporaryDirectory(prefix="native-dance-") as folder:
        path = Path(folder, "clip.mp4")
        path.write_bytes(data)
        probe = subprocess.run([
            "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
            "-enable_drefs", "0", "-use_absolute_path", "0", "-max_streams", "2",
            # H.264 can allocate padded 768-wide buffers for 720-wide video.
            # The exact visible dimensions are checked per picture below.
            "-max_pixels", str(768 * 1344), "-threads", "2",
            "-read_intervals", "%+#1500", "-show_entries",
            "stream=codec_type,codec_name,width,height,time_base,nb_frames,duration_ts:"
            "stream_side_data=rotation:frame=media_type,pts,width,height",
            "-of", "json", "-i", str(path),
        ], capture_output=True, check=True, timeout=60)
    if probe.stderr:
        raise ValueError("Decoder reported a damaged clip.")
    contents = json.loads(probe.stdout)
    streams = contents["streams"]
    video, = (s for s in streams if s["codec_type"] == "video")
    decoded = [p for p in contents["frames"] if p["media_type"] == "video"]
    tick = Fraction(video["time_base"])
    width, height = video["width"], video["height"]
    native = (video["codec_name"] == "h264" and (width, height) == tuple(size)
              and not any(d.get("rotation") for d in video.get("side_data_list", []))
              and (not driver or len(streams) == 1)
              and len(decoded) == int(video["nb_frames"]) == frames
              and int(video["duration_ts"]) * tick * fps == frames
              and all(p["pts"] * tick * fps == i and (p["width"], p["height"]) == tuple(size)
                      for i, p in enumerate(decoded)))
    return dict(native_format="matched" if native else "mismatch",
                decoded_frames=len(decoded), width=width, height=height,
                audio_present=any(s["codec_type"] == "audio" for s in streams))


_INVALID = (OSError, ValueError, KeyError, IndexError, TypeError, ZeroDivisionError, subprocess.SubprocessError)


def require_driver(settings):
    """Reject a short or mistimed reference before Wan pads missing motion."""
    try:
        fps = settings.get("fps", 24)
        frames = _frame_count(settings["duration"], fps)
        result = _measure(settings["reference"], frames=frames, fps=fps, size=(720, 1280), driver=True)
        if result["native_format"] == "matched":
            return
    except _INVALID:
        pass
    raise VideoGenerationError("Expected a complete silent 720 × 1280 reference at the requested frame rate.")


def measurements(data, settings, *, music_driven):
    """Keep even a failed output recoverable, with no second GPU attempt."""
    fields = {}
    try:
        if music_driven:
            from .dance_dancer import FPS, FRAMES, SIZES, _segments
            count = _segments(settings.get("duration", 5))
            frames, fps = count * FRAMES, FPS
            size = settings.get("video_size", SIZES[0])
        else:
            fps = settings.get("fps", 24)
            frames = _frame_count(settings["duration"], fps)
            count = 1 if frames <= ANIMATE_WINDOW else 2
            size = settings.get("video_size", (720, 1280))
        fields.update(target_fps=fps, target_frames=frames, conditioning_windows=count)
        fields.update(_measure(data, frames=frames, fps=fps, size=size))
    except _INVALID:
        fields["native_format"] = "unverified"
    return fields
