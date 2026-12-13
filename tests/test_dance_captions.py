"""Timestamp fidelity, offline operation and actual libass export."""
import os
from pathlib import Path
import subprocess

import numpy as np
import pytest

from silver_screen import dance_captions as captions

CUES = [{"start": 0.125, "end": 0.625, "text": "¡Vamos, Lucía!"}]


def test_preserves_whisper_offsets_and_punctuation():
    payload = {"transcription": [
        {"offsets": {"from": 125, "to": 625}, "text": " ¡Vamos, Lucía! "},
        {"offsets": {"from": 890, "to": 1200}, "text": "Go <now>!"},
    ]}
    cues = captions._segments(payload, 1000)
    assert cues[0] == CUES[0]
    assert cues[1]["end"] == 1.0
    files = captions.sidecars(cues)
    srt, vtt = files["srt"].decode(), files["vtt"].decode()
    assert "00:00:00,125 --> 00:00:00,625\n¡Vamos, Lucía!" in srt
    assert vtt.startswith("WEBVTT\n\n1\n00:00:00.125 --> 00:00:00.625\n¡Vamos, Lucía!")
    assert "00:00:00.890 --> 00:00:01.000\nGo &lt;now&gt;!" in vtt


def test_invalid_cues_and_style_injection():
    for invalid in (CUES * 2, [dict(CUES[0], start=-1)], [dict(CUES[0], end=float("nan"))]):
        with pytest.raises(ValueError):
            captions.sidecars(invalid)
    assert r"{\pos" not in captions._ass([dict(CUES[0], text=r"{\pos(0,0)}Hello")])


def test_missing_local_model_never_falls_back_to_remote(monkeypatch, tmp_path):
    monkeypatch.setenv("SILVER_SCREEN_WHISPER_DIR", str(tmp_path))
    monkeypatch.setattr(captions, "_ffmpeg_path", lambda: None)
    assert not captions.capabilities()["whisper"]
    with pytest.raises(RuntimeError, match="unavailable"):
        captions.transcribe(b"")
    with pytest.raises(ValueError):
        captions.transcribe(b"", "--help")


def test_portrait_caption_pixels_audio_and_timing(tmp_path):
    if not captions.capabilities()["burn_in"]:
        pytest.skip("FFmpeg with libass required")
    ffmpeg = captions._ffmpeg_path()
    master = tmp_path / "master.mp4"
    output = tmp_path / "subtitled.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                    "color=c=black:size=180x320:rate=24:duration=1", "-f", "lavfi",
                    "-i", "sine=frequency=440:duration=1", "-c:a", "aac", "-ac", "2",
                    "-c:v", "libx264", "-threads", "2", str(master)], check=True)
    output.write_bytes(captions.burn_in(master.read_bytes(), CUES))
    frames = subprocess.check_output([
        ffmpeg, "-v", "error", "-i", str(output), "-map", "0:v:0", "-fps_mode", "passthrough",
        "-f", "rawvideo", "-pix_fmt", "gray", "-", "-map", "0:a:0", "-f", "null", "-",
    ])
    pixels = np.frombuffer(frames, dtype=np.uint8).reshape(24, 320, 180)
    assert pixels[0].max() < 10 and pixels[-1].max() < 10
    assert pixels[10, 200:270, 15:165].max() > 150
    assert pixels[:, 280:, :].max() < 10


def test_whisper_reference_phrase():
    # Opt-in local integration with samples/jfk.wav from the pinned source.
    sample = os.environ.get("SILVER_SCREEN_WHISPER_SAMPLE")
    if not sample:
        pytest.skip("Set SILVER_SCREEN_WHISPER_SAMPLE to the upstream JFK WAV")
    cues = captions.transcribe(Path(sample).read_bytes(), "en")
    assert "country" in " ".join(c["text"] for c in cues).lower()
    assert 0 <= cues[0]["start"] < cues[-1]["end"] <= 11.1
    assert captions.sidecars(cues)["srt"]
