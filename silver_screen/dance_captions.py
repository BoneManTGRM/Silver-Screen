"""Optional offline Whisper captions and portrait mastering.

Only build_dance_whisper.sh downloads model files. Whisper's timings are
estimated speech segment boundaries. Review words and timing before export,
especially in music-heavy mixes where a recognizer may hallucinate speech.
"""
from __future__ import annotations

import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import wave

from .dance_music import _INPUT, _run, _video_info
from .media_probe import _ffmpeg_path

# One CPU transcription at a time per app process to bound additional memory.
_whisper_lock = threading.Lock()


def _paths():
    root = Path(os.environ.get("SILVER_SCREEN_WHISPER_DIR", "/opt/dance-whisper")).resolve()
    return root / "whisper-cli", root / "ggml-tiny.bin"


def capabilities() -> dict:
    cli, model = _paths()
    ffmpeg = _ffmpeg_path()
    whisper = bool(ffmpeg and cli.is_file() and os.access(cli, os.X_OK) and model.is_file())
    burn = False
    if ffmpeg:
        try:
            filters = _run("-filters", timeout=10).stdout
            burn = bool(re.search(rb"\bass\s+V->V", filters))
        except (ValueError, OSError):
            pass
    message = ("Local Whisper tiny uses the server CPU. Review speech and timing before export."
               if whisper else "Automatic transcription requires the optional local Whisper build and FFmpeg.")
    if not burn:
        message += " Burn-in requires FFmpeg with libass."
    return {"whisper": whisper, "burn_in": burn, "message": message}


def _segments(payload: dict, duration_ms: int) -> list[dict]:
    cues = []
    for segment in payload["transcription"]:
        offsets = segment["offsets"]  # whisper-cli JSON uses milliseconds
        start = max(0, offsets["from"])
        end = min(duration_ms, offsets["to"])
        text = segment["text"].strip()
        if text and end > start:
            cues.append({"start": start / 1000, "end": end / 1000, "text": text})
    return cues


def transcribe(media: bytes, language: str = "auto") -> list[dict]:
    """Return estimated speech cues in seconds. Never contact a remote API."""
    if not re.fullmatch(r"auto|[a-z]{2,3}", language):
        raise ValueError("Choose auto or a Whisper language code.")
    cli, model = _paths()
    if not cli.is_file() or not model.is_file():
        raise RuntimeError("Local Whisper is unavailable.")
    with _whisper_lock, tempfile.TemporaryDirectory() as root:
        source, wav = Path(root, "media"), Path(root, "speech.wav")
        source.write_bytes(media)
        _run(*_INPUT, "-i", str(source), "-map", "0:a:0", "-t", "121", "-ac", "1",
             "-ar", "16000", "-c:a", "pcm_s16le", "-map_metadata", "-1", str(wav))
        with wave.open(str(wav), "rb") as reader:
            duration_ms = round(reader.getnframes() * 1000 / reader.getframerate())
            if duration_ms > 120100:
                raise ValueError("Select up to 120 seconds of audio.")
            if not any(reader.readframes(reader.getnframes())):
                return []
        try:
            subprocess.run(
                [str(cli), "-m", str(model), "-f", wav.name, "-l", language,
                 "-ng", "-t", "2", "-ml", "44", "-sow", "-sns", "-oj", "-of", "cues"],
                cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=300, check=True,
            )
            payload = json.loads(Path(root, "cues.json").read_text(encoding="utf-8"))
            return _segments(payload, duration_ms)
        except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
            raise ValueError("Local speech recognition failed. Check the audio and language.") from None


def _validated(cues):
    last = 0
    for cue in cues:
        start, end = float(cue["start"]), float(cue["end"])
        text = " ".join(str(cue["text"]).split())
        if not text or "\0" in text or not math.isfinite(start) or not math.isfinite(end):
            raise ValueError("Check caption text and times.")
        begin, stop = round(start*1000), round(end*1000)
        if begin < last or stop <= begin:
            raise ValueError("Captions must have positive duration and cannot overlap.")
        yield begin, stop, text
        last = stop


def _stamp(ms, separator):
    hours, rest = divmod(ms, 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{millis:03}"


def sidecars(cues) -> dict[str, bytes]:
    """UTF-8 SRT and WebVTT, without modifying punctuation in speech."""
    srt, vtt = [], ["WEBVTT\n"]
    for i, (begin, stop, text) in enumerate(_validated(cues), 1):
        escaped = html.escape(text, quote=False)
        for target, sep in ((srt, ","), (vtt, ".")):
            target.append(f"{i}\n{_stamp(begin, sep)} --> {_stamp(stop, sep)}\n{escaped}\n")
    return {"srt": "\n".join(srt).encode(), "vtt": "\n".join(vtt).encode()}


_ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes
WrapStyle: 0
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Portrait,DejaVu Sans,58,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,5,2,2,130,130,330,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""


def _ass(cues):
    events = []
    for begin, stop, text in _validated(cues):
        # ASS uses centiseconds. Keep text from introducing style/position overrides.
        start, end = (_stamp(round(t / 10) * 10, ".")[:-1] for t in (begin, stop))
        if start == end:
            raise ValueError("Caption is too short for burn-in.")
        plain = text.translate(str.maketrans({"{": "｛", "}": "｝", "\\": "＼"}))
        events.append(f"Dialogue: 0,{start},{end},Portrait,,0,0,0,,{plain}\n")
    if not events:
        raise ValueError("Add captions before burn-in.")
    return _ASS + "".join(events)


def _decoded_count(path: Path) -> int:
    result = _run(*_INPUT, "-threads", "2", "-i", str(path), "-map", "0:v:0",
                  "-fps_mode", "passthrough", "-progress", "pipe:1", "-f", "null", "-",
                  timeout=180)
    counts = re.findall(rb"(?m)^frame=(\d+)", result.stdout)
    if not counts or int(counts[-1]) == 0:
        raise ValueError("Could not verify decoded frame count.")
    return int(counts[-1])


def burn_in(video: bytes, cues) -> bytes:
    """Burn reviewed cues on an existing portrait master without retiming it."""
    cues = list(cues)
    subtitles = _ass(cues)
    ffmpeg = _ffmpeg_path()
    if not ffmpeg or not capabilities()["burn_in"]:
        raise RuntimeError("FFmpeg with libass is required for subtitle export.")
    with tempfile.TemporaryDirectory() as root:
        source, output = Path(root, "master.mp4"), Path(root, "captioned.mp4")
        source.write_bytes(video)
        if shutil.which("ffprobe"):
            # Respect display rotation in iPhone MOVs. Use the same duration,
            # dimensions and timestamp limits as the final review pipeline.
            from .dance_temporal import _probe
            meta = _probe(source)
            info = {"width": meta.width, "height": meta.height, "fps": round(meta.fps, 2)}
            frames = meta.frames
            duration = frames / meta.fps
        else:
            info = _video_info(source)
            frames = _decoded_count(source)
            duration = frames / info["fps"]
        if duration > 120.05 or float(cues[-1]["end"]) > duration + 0.001:
            raise ValueError("Keep captions within the master and use up to 120 seconds.")
        if info["width"] * 16 != info["height"] * 9:
            raise ValueError("Use the 9:16 Dance Studio master for caption export.")
        Path(root, "captions.ass").write_text(subtitles, encoding="utf-8")
        try:
            subprocess.run(
                [ffmpeg, "-nostdin", "-v", "error", "-xerror", *_INPUT, "-i", source.name,
                 "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1", "-map_chapters", "-1",
                 "-vf", "ass=captions.ass", "-fps_mode", "passthrough", "-c:v", "libx264", "-threads", "2",
                 "-crf", "16", "-preset", "fast", "-pix_fmt", "yuv420p", "-c:a", "copy",
                 "-movflags", "+faststart", output.name],
                cwd=root, check=True, capture_output=True, timeout=600,
            )
        except (OSError, subprocess.SubprocessError):
            raise ValueError("Caption export failed. Check the source and FFmpeg installation.") from None
        delivered = _video_info(output)
        if (delivered["width"] != info["width"] or delivered["height"] != info["height"]
                or abs(delivered["fps"] - info["fps"]) > 0.01):
            raise ValueError("Captioned export changed video dimensions or frame rate.")
        if frames != _decoded_count(output):
            raise ValueError("Captioned export changed the decoded frame count.")
        return output.read_bytes()
