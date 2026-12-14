"""Private phone-video intake. Sample original pictures by presentation time."""
from __future__ import annotations

import json
import math
import subprocess
from bisect import bisect_left
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from .media_probe import _ffmpeg_path, _ffprobe_path


_FPS = 24
_PICTURE = Fraction(1, _FPS)
_MAX_GAP = _PICTURE + Fraction(1, 500)  # Up to 2 ms of phone-clock jitter.
_MAX_OUTPUT = 64 * 1024**2
_INPUT = [
    "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0",
    "-use_absolute_path", "0", "-max_streams", "16", "-max_pixels", str(4096 * 2304),
    "-threads", "2",
]


def _run(command, timeout, *, hdr=False):
    if not command[0]:
        raise ValueError("Dance Studio needs FFmpeg and FFprobe for reference videos.")
    try:
        return subprocess.run(command, check=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        if hdr:
            raise ValueError("Could not prepare the HDR recording. Export a shorter SDR copy "
                             "or install FFmpeg with zscale and tonemap.") from None
        raise ValueError("Could not read the complete MP4 or MOV. Try a shorter export.") from None


def _sdr_filter(info):
    """Map tagged HLG/PQ phone footage into the motion model's SDR range."""
    if not info.get("hdr_transfer"):
        return ""
    # Apply the same linear-light conversion for scouting and for the private
    # conditioning clip. No change of speed or spatial crop. Do this after
    # resizing to bound the intermediate floating-point buffers for 4K input.
    return (",zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
            "tonemap=tonemap=mobius:desat=2,zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


def _read(path):
    # Inspect bounded packet metadata first, without decoding an entire 4K movie.
    raw = _run([
        _ffprobe_path(), "-v", "error", "-max_alloc", str(128 * 1024**2), *_INPUT,
        "-select_streams", "v:0", "-read_intervals", "%+#14401", "-show_entries",
        "stream=codec_name,width,height,sample_aspect_ratio,time_base,nb_frames,start_pts,duration_ts,"
        "color_transfer:"
        "stream_disposition=attached_pic:stream_side_data=rotation:format=duration:packet=pts,flags",
        "-of", "json", "-i", str(path),
    ], 30)
    try:
        data = json.loads(raw)
        stream = data["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
        cover = stream["disposition"]["attached_pic"]
        rotation = sum(s.get("rotation", 0) for s in stream.get("side_data_list", []))
        tick = Fraction(stream["time_base"])
        count, origin = int(stream["nb_frames"]), int(stream["start_pts"])
        length = int(stream["duration_ts"])
        seconds = float(length * tick)
        container = float(data["format"]["duration"])
        # Decode order differs from presentation order for B-frames.
        pts = sorted(int(p["pts"]) for p in data["packets"] if "C" not in p["flags"] and "D" not in p["flags"])
    except (IndexError, KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        raise ValueError("Missing or invalid video timestamps. Export a complete MP4 or MOV.") from None

    if (stream.get("codec_name") not in ("h264", "hevc") or cover
            or stream.get("sample_aspect_ratio", "1:1") != "1:1" or rotation % 90
            or not 32 <= min(width, height) <= max(width, height) <= 4096
            or width * height > 4096 * 2304):
        raise ValueError("Use square-pixel H.264 or HEVC footage up to 4K with standard orientation.")
    if rotation % 180:
        width, height = height, width

    # Match the driver's nominal-rate guard. A 24000/1001 source is a real
    # 24p acquisition, and a phone's individual exposures can straddle slots.
    if not (0 < tick <= _MAX_GAP and .25 <= seconds <= 120 and 0 < container <= 120
            and 6 <= count <= 14400 and _FPS - .05 <= count / seconds <= 120):
        raise ValueError("Choose 0.25–120 seconds at 24–120 fps (including 23.976).")
    if (len(pts) != count or len(data["packets"]) != count or pts[0] != origin
            or not 0 <= origin * tick <= 120 or pts[-1] >= 2**53):
        raise ValueError("The recording has incomplete or unreliable frame timestamps.")
    gaps = [b - a for a, b in zip(pts, pts[1:] + [origin + length])]
    if min(gaps) <= 0 or max(gaps) * tick > _MAX_GAP:
        raise ValueError("The recording contains a frame gap or duplicate timestamp. Choose a continuous take.")
    info = dict(duration=seconds, width=width, height=height, fps=count / seconds,
                variable_rate=len(set(gaps[:-1])) > 1, rotation=rotation)
    if stream.get("color_transfer") in ("arib-std-b67", "smpte2084"):
        info["hdr_transfer"] = stream["color_transfer"]
    return info, pts, tick


def _source(video, root):
    if not isinstance(video, bytes) or not 0 < len(video) <= 120 * 1024**2:
        raise ValueError("Choose a private MP4 or MOV up to 120 MiB.")
    path = Path(root, "source.mov")
    path.write_bytes(video)
    return path


def probe(video: bytes) -> dict:
    """Return displayed dimensions, duration, average fps, VFR flag and signed rotation."""
    with TemporaryDirectory(prefix="dance-probe-") as root:
        return _read(_source(video, root))[0]


def _samples(pts, tick, start, count):
    # Use one distinct picture shown during each requested output interval.
    # At 23.976 or with phone-clock jitter, a picture can start just before
    # a slot and be displayed throughout it. Resolve from the end so a later
    # slot can claim that picture first, without ever duplicating it.
    # Recover frame-aligned cuts (for example 7 / 24) from floating point UI times.
    begin = Fraction(start).limit_denominator(1_000_000)
    edges = [pts[0] + (begin + i * _PICTURE) / tick for i in range(count + 1)]
    chosen = []
    hi = len(pts)
    for i in reversed(range(count)):
        hi = bisect_left(pts, edges[i+1], hi=hi)
        lo = bisect_left(pts, edges[i])
        if lo < hi:
            mid = (edges[i] + edges[i + 1]) / 2
            index = min(range(lo, hi), key=lambda k: abs(pts[k] - mid))
        elif (lo == hi and lo > 0 and (lo == len(pts) or pts[lo] > edges[i])
              and (edges[i] - pts[lo-1]) * tick < _MAX_GAP):
            index = lo - 1
        else:
            raise ValueError("Missing motion frames in the selected range. Choose another take.")
        chosen.append(pts[index])
        hi = index
    return chosen[::-1]


def prepare(video: bytes, start: float, duration: float) -> bytes:
    """Make one silent, upright, full-frame H.264 reference for a 0.25–30 s window."""
    if not (type(start) in (int, float) and type(duration) in (int, float)
            and 0 <= start <= 119.75 and .25 <= duration <= 30
            and math.isclose(duration * _FPS, round(duration * _FPS), abs_tol=1e-7)):
        raise ValueError("Choose a 0.25–30 second duration in whole frames at 24 fps.")
    count = round(duration * _FPS)
    with TemporaryDirectory(prefix="dance-intake-") as root:
        source = _source(video, root)
        info, pts, tick = _read(source)
        if start + count / _FPS > info["duration"] + 1e-8:
            raise ValueError("The recording ends before the selected range.")
        chosen = _samples(pts, tick, start, count)
        # Group by second to stay below FFmpeg's expression nesting limit.
        terms = [f"eq(pts,{p})" for p in chosen]
        match = "+".join("(" + "+".join(terms[i:i + _FPS]) + ")" for i in range(0, count, _FPS))
        filters = (f"select='{match}',settb=1/24,setpts=N,"
                   "scale=720:1280:force_original_aspect_ratio=decrease:force_divisible_by=2"
                   f"{_sdr_filter(info)},"
                   "pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1")
        output = Path(root, "motion.mp4")
        # Preserve source PTS up to selection. FFmpeg applies the MOV display
        # matrix before scaling. Passthrough prevents encoder-side frame filling.
        _run([
            _ffmpeg_path(), "-nostdin", "-v", "error", "-xerror", "-copyts", "-err_detect", "explode",
            "-max_alloc", str(128 * 1024**2), *_INPUT, "-ss", f"{max(0, start - 1):.6f}", "-i", str(source),
            "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-map_metadata:s:v", "-1",
            "-map_chapters", "-1",
            "-filter_threads", "2", "-vf", filters, "-frames:v", str(count), "-fps_mode", "passthrough",
            "-enc_time_base", "1:24", "-video_track_timescale", "24", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-threads", "2", "-preset", "veryfast", "-crf", "16",
            # A short VFR picture can round down to zero ticks in FFmpeg 9.
            # Give each packet one 24 Hz tick and retain B-frame reordering.
            "-bsf:v", "setts=pts=PTS:dts=DTS:duration=1",
            "-fs", str(_MAX_OUTPUT), "-movflags", "+faststart", str(output),
        ], 120, hdr=bool(info.get("hdr_transfer")))
        result, stamps, step = _read(output)
        if (output.stat().st_size > _MAX_OUTPUT or (result["width"], result["height"]) != (720, 1280)
                or result["rotation"] or result.get("hdr_transfer")
                or result["fps"] != _FPS or step != Fraction(1, _FPS)
                or stamps != list(range(count))):
            raise ValueError("Could not preserve every selected frame at 24 fps.")
        return output.read_bytes()
