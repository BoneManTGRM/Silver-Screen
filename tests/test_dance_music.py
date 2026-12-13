"""Exercise real synthesis, transient analysis and FFmpeg portrait export."""
import io
import subprocess
import wave

import numpy as np
import pytest

from silver_screen.dance_music import analyze_music, deliver_video, original_breakbeat
from silver_screen.media_probe import _ffmpeg_path

media = pytest.mark.skipif(not _ffmpeg_path(), reason="FFmpeg required")


@pytest.fixture(scope="module")
def track():
    return original_breakbeat()


def test_original_is_stereo_and_has_headroom(track):
    with wave.open(io.BytesIO(track)) as wav:
        assert wav.getnchannels() == 2 and wav.getframerate() == 48000
        assert wav.getnframes() == 15 * 48000
        samples = np.frombuffer(wav.readframes(wav.getnframes()), "<i2").reshape(-1, 2)
    assert 15000 < np.abs(samples).max() < 19000
    assert np.mean(np.abs(samples[:, 0] - samples[:, 1])) > 50


@media
def test_detect_target_timing_from_audio(track):
    result = analyze_music(track)
    assert result["bpm"] == 120
    assert result["beats"] == [n/2 for n in range(30)]
    assert result["downbeats"] == list(range(0, 15, 2))
    assert {5, 8, 12, 14}.issubset(result["accents"])
    assert result["rhythm_changes"]
    assert any(13 <= a < b <= 14 for a, b in result["breaks"])


@media
def test_uploaded_pulse_with_intro_and_tempo_override():
    # Independent 100 BPM click track with a 200 ms pickup.
    signal = np.zeros(12000*8, dtype="<i2")
    click = (np.sin(np.arange(600)*0.27)*20000).astype("<i2")
    for pos in range(2400, len(signal)-600, 7200):
        signal[pos:pos+600] = click
    audio = io.BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, 12000, len(signal), "NONE", ""))
        wav.writeframes(signal.tobytes())
    result = analyze_music(audio.getvalue(), 8)
    assert result["bpm"] == 100
    assert result["beats"][0] == pytest.approx(0.2, abs=0.02)
    assert analyze_music(audio.getvalue(), 8, 110)["bpm"] == 110
    with pytest.raises(ValueError, match="shorter"):
        analyze_music(audio.getvalue(), 10)


def test_invalid_settings():
    with pytest.raises(ValueError):
        original_breakbeat(15, 0)
    with pytest.raises(ValueError):
        original_breakbeat(float("nan"))
    with pytest.raises(ValueError):
        analyze_music(b"", 15, float("inf"))


@media
def test_portrait_export_keeps_every_native_frame(track, tmp_path):
    source = tmp_path/"native.mp4"
    subprocess.run([_ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=90x160:rate=16:duration=1", str(source)], check=True)
    data, report = deliver_video(source.read_bytes(), track, 1)
    assert report["native"] == {"width": 90, "height": 160, "fps": 16}
    assert report["delivery"] == {"width": 1080, "height": 1920, "fps": 16}
    assert report["upscaled"] and not report["interpolated"]
    target = tmp_path/"target.mp4"
    target.write_bytes(data)
    decoded = subprocess.run([_ffmpeg_path(), "-v", "error", "-i", str(target),
                              "-map", "0:v:0", "-vf", "scale=18:32", "-pix_fmt",
                              "gray", "-f", "rawvideo", "-", "-map", "0:a:0",
                              "-f", "null", "-"], capture_output=True, check=True)
    assert len(decoded.stdout) == 16*18*32
    with pytest.raises(ValueError, match="shorter"):
        deliver_video(source.read_bytes(), track, 2, full_hd=False)
