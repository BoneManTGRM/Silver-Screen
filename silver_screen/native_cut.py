"""Lossless cuts for compatible, silent, constant-rate episode takes."""
from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .ai_video import _ffmpeg_path, _ffprobe_path


def _profile(path, probe):
    """Conservatively reject edits, rotation, VFR, multiple streams and open starts."""
    command = [probe, "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
               "-show_data_hash", "sha256", "-show_streams", "-show_entries",
               "packet=pts,dts,duration,flags:format=duration", "-of", "json", str(path)]
    result = subprocess.run(command, capture_output=True, timeout=30, check=True)
    if result.stderr:
        raise ValueError("Probe errors")
    info = json.loads(result.stdout)
    stream, = info["streams"]
    if (stream["codec_name"] != "h264" or stream["codec_tag_string"] != "avc1"
            or stream["pix_fmt"] != "yuv420p" or stream["field_order"] != "progressive"
            or stream.get("side_data_list") or stream.get("tags", {}).get("rotate")
            or not stream.get("extradata_hash") or stream["start_pts"] != 0):
        raise ValueError("Needs normalization")
    rate = Fraction(stream["avg_frame_rate"])
    tick = 1 / (rate * Fraction(stream["time_base"]))
    packets = info["packets"]
    count = int(stream["nb_frames"])
    if (rate not in (16, 24, 30) or tick.denominator != 1 or len(packets) != count or not count
            or "K" not in packets[0]["flags"] or stream["duration_ts"] != count * tick
            or abs(Fraction(info["format"]["duration"]) - count / rate) > Fraction(1, 1000)):
        raise ValueError("Inexact frame timing")
    if (sorted(p["pts"] for p in packets) != [i * int(tick) for i in range(count)]
            or any(p["duration"] != tick or p["dts"] != packets[0]["dts"] + i * tick
                   or "D" in p["flags"] or "C" in p["flags"] for i, p in enumerate(packets))):
        raise ValueError("Irregular packets")
    fields = ("width", "height", "sample_aspect_ratio", "time_base", "extradata_hash",
              "color_range", "color_space", "color_primaries", "color_transfer")
    return (rate, *(stream.get(key) for key in fields)), count


def native_cut(clips, destination):
    """Return False to retain the existing encoder if any compatibility check fails."""
    probe, ffmpeg = _ffprobe_path(), _ffmpeg_path()
    if not probe or not ffmpeg or not clips:
        return False
    try:
        with TemporaryDirectory(dir=destination.parent) as directory:
            root = Path(directory)
            sources = []
            for i, clip in enumerate(clips):
                source = root / f"{i}.mp4"
                os.link(clip, source)
                sources.append(source)
            profiles = [_profile(s, probe) for s in sources]
            spec = profiles[0][0]
            if any(s != spec for s, _ in profiles):
                return False
            (root / "list.txt").write_text("".join(f"file {s.name}\n" for s in sources))
            output = root / "joined.mp4"
            subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file",
                            "-f", "concat", "-safe", "1", "-i", "list.txt", "-map", "0:v:0",
                            "-map_metadata", "-1", "-map_chapters", "-1", "-c:v", "copy",
                            "-movflags", "+faststart", output.name], cwd=root, capture_output=True,
                           check=True, timeout=120)
            if _profile(output, probe) != (spec, sum(n for _, n in profiles)):
                return False
            output.replace(destination)
            return True
    except (OSError, subprocess.SubprocessError, ArithmeticError, KeyError, TypeError, ValueError):
        return False
