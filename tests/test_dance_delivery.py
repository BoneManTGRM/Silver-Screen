"""Functional checks using real frame clocks, decoded audio and presentation samples."""
from hashlib import sha256
import io
import json
import shutil
import subprocess
import wave

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

from silver_screen import dance_music as music, dance_sync as sync

media = pytest.mark.skipif(not shutil.which("ffprobe") or not shutil.which("ffmpeg"),
                           reason="Needs FFmpeg with FFprobe")


def _audio(samples, rate=48000):
    target = io.BytesIO()
    with wave.open(target, "wb") as wav:
        wav.setparams((2, 2, rate, 0, "NONE", ""))
        wav.writeframes(samples.astype("<i2").tobytes())
    return target.getvalue()


def _source(path, color, frames, fps, timescale):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    f"color={color}:s=90x160:r={fps}:d={frames/fps:.9f}",
                    "-f", "lavfi", "-i", f"sine=frequency=800:duration={frames/fps + .5:.9f}",
                    "-video_track_timescale", str(timescale), "-c:v", "libx264", "-threads", "1",
                    "-c:a", "aac", str(path)], check=True)
    return path.read_bytes()


@media
def test_mix_different_track_clocks_and_ignore_scratch_audio(tmp_path):
    # Old stream-copy concat assigned the second clip a wildly incorrect
    # timestamp (over twenty minutes) for this two-second performance.
    clips = [_source(tmp_path/"first.mp4", "red", 24, 24, 24),
             _source(tmp_path/"second.mp4", "blue", 24, 24, 12288)]
    original = np.zeros((96000, 2), dtype="<i2")
    original[48000:54000, 0] = np.sin(np.arange(6000)*np.pi/37)*18000
    rendered, stats = music.deliver_takes(clips, [0, 1], _audio(original), 2, full_hd=False)
    assert stats["frames"] == 48 and stats["cut_frames"] == [24] and not stats["interpolated"]
    assert stats["mix"]["samples"] == 96000
    movie = tmp_path/"out.mp4"
    movie.write_bytes(rendered)
    frames = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(movie),
                                      "-map", "0:v:0", "-fps_mode", "passthrough",
                                      "-vf", "scale=2:2", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
    rgb = np.frombuffer(frames, np.uint8).reshape(48, 2, 2, 3)
    assert np.all(rgb[:24, :, :, 0] > 210) and np.all(rgb[24:, :, :, 2] > 210)
    samples = np.frombuffer(subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(movie), "-map", "0:a:0", "-f", "f32le", "-"]),
        "<f4").reshape(-1, 2)
    # First large audible onset is synchronized with the first blue frame.
    assert abs(np.flatnonzero(np.abs(samples[:, 0]) > .1)[0] - 48000) < 35
    assert np.max(np.abs(samples[:, 1])) < .005
    with pytest.raises(ValueError, match="Take 1"):
        music.deliver_takes(clips, [0, 25/24], b"audio", 2)
    with pytest.raises(ValueError, match="native frames"):
        music.deliver_takes(clips, [0, .99], b"audio", 2)


@media
def test_freestyle_fractional_duration_and_true_peak_after_aac(tmp_path):
    # The old 0.93 peak limiter before resampling allowed this square wave
    # to overshoot full scale after AAC. The MP4 default also lost 32 samples.
    clip = _source(tmp_path/"pilot.mp4", "green", 149, 30, 15360)
    t = np.arange(44100*5)/44100
    hot = np.sign(np.sin(t*2*np.pi*440))*32766
    output, info = music.deliver_video(clip, _audio(np.stack([hot, hot], axis=1), 44100),
                                       149/30, full_hd=False)
    assert info["mix"]["true_peak_dbtp"] <= -1.1 and info["mix"]["integrated_lufs"] <= -14.
    assert info["mix"]["gain_db"] < 0
    movie = tmp_path/"delivered.mp4"
    movie.write_bytes(output)
    video, audio = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=duration_ts,time_base,start_pts,nb_frames", "-of", "json", str(movie)]))["streams"]
    assert int(video["nb_frames"]) == 149 and video["start_pts"] == 0
    assert audio["start_pts"] == 0 and audio["duration_ts"] == 238400
    assert audio["time_base"] == "1/48000"
    decoded = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(movie), "-map", "0:a",
                                       "-f", "f32le", "-"])
    assert np.max(np.abs(np.frombuffer(decoded, "<f4"))) < .93


@media
def test_split_rehearsal_uses_exact_sample_window_and_preserves_channel_identity():
    data = np.zeros((3*48000, 2), dtype="<i2")
    data[:48000, 0] = 1100
    data[50000:86000, 1] = np.arange(36000) % 16000
    data[86000:, 0] = 8200
    result = sync.take_window(_audio(data), 25/24, 18/24)
    with wave.open(io.BytesIO(result)) as w:
        assert w.getparams()[:4] == (2, 2, 48000, 36000)
        got = np.frombuffer(w.readframes(36000), "<i2").reshape(-1, 2)
    assert np.max(np.abs(got - data[50000:86000])) <= 1
    with pytest.raises(ValueError, match="shorter"):
        sync.take_window(_audio(data), 2.75, .5)


@media
def test_opposite_polarity_is_not_mistaken_for_silence():
    y = np.zeros(48000*6)
    for i in range(0, len(y), 24000):
        y[i:i+500] = np.sin(np.arange(500)*.2)*20000
    score = music.analyze_music(_audio(np.stack([y, -y], axis=1)), 6)
    assert score["bpm"] == 120 and len(score["beats"]) == 12


def test_preview_only_on_explicit_request_and_never_reused_between_cues(monkeypatch):
    seen = []
    monkeypatch.setattr(sync, "take_window", lambda audio, start, seconds: seen.append((start, seconds)) or b"cue")
    monkeypatch.setattr(sync.trials, "audition", lambda *args: b"movie")
    app = AppTest.from_string("""
from hashlib import sha256
from silver_screen import dance_sync
import streamlit as st
part = dict(routine_offset=st.session_state['start'], duration=3)
driver = dict(digest=sha256(b'reference').hexdigest()),[{}]
dance_sync.render_take_sync(part, driver, b'reference', b'song', key="take")
""", default_timeout=45)
    app.session_state["start"] = 5
    app.run()
    assert not app.exception and not seen
    app.button[0].click().run()
    assert not app.exception and seen == [(5, 3)] and len(app.get("video")) == 1
    app.session_state["start"] = 12
    app.run()
    assert not app.exception and seen == [(5, 3)] and not app.get("video")
