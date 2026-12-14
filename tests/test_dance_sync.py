"""Local soundtrack timing, no GPU or remote worker calls."""
from copy import deepcopy
from hashlib import sha256
import io
import json
import shutil
import subprocess
import wave

import numpy as np
import pytest
from streamlit.testing.v1 import AppTest

from silver_screen import dance_sync as sync, dance_music, dance_studio as studio

media = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="Requires FFmpeg")


def _summary(offsets, confidence=.6, period=.5):
    beats = [i*period for i in range(len(offsets))]
    alignment = [dict(beat=b, nearest_hit_ms=d) for b, d in zip(beats, offsets)]
    return sync.alignment_summary(alignment, beats, 24, confidence)


def test_suggestion_matches_direction_and_ignores_isolated_bad_hits():
    assert _summary([None,82,83,84,85,-100]) == dict(hits=5, beats=6, median_ms=80, suggested_ms=80)
    assert _summary([None,-79,-80,-81,-78,-82])["suggested_ms"] == -80
    assert _summary([0,1,1,-1,0,2])["suggested_ms"] is None
    # Two neighboring beats point to the same frame at 200 bpm.
    assert _summary([142,-158,82,82,82,82],period=.3)["hits"] == 5


@pytest.mark.parametrize("deltas", [
    [80,80,80,None,None,None], [80]*4 + [None]*6,
    [70,75,85,-85,-100,-110], [35,55,65,100,120,145], [None]*12,
])
def test_no_suggestion_on_weak_or_drifting_evidence(deltas):
    assert _summary(deltas)["median_ms"] is None
    assert _summary(deltas)["suggested_ms"] is None
    assert _summary([90]*8, confidence=.1)["suggested_ms"] is None


def _score(monkeypatch):
    score = dict(beats=[0,.5,1,1.5,2,2.5], accents=[0,1.45,1.5,2.95], confidence=.65,
                 downbeats=[0,2], rhythm_changes=[1,2.98], breaks=[[0,.25],[2.5,3]])
    monkeypatch.setattr(studio.music, "analyze_music", lambda *a: score)
    return studio.plan(b"audio",3,120,["Toprock","Six-step"], "Mischievous smile",.9,
                       "Breaking","Pro","Locked wide","Cinema","Master")


def test_two_frame_motion_delay_is_corrected_without_retiming_poses(monkeypatch):
    sheet = _score(monkeypatch)
    # Six deliberate direction changes two 24 fps frames after each beat.
    poses = []
    for i in range(72):
        x = .25 + .02*abs((i-2+6) % 12 - 6)
        pose = {"left_hip":(.5,.5,0,1), "right_hip":(.5,.5,0,1)}
        pose.update({side+part:(x,.6,0,1) for side in ("left_", "right_") for part in ("ankle","wrist")})
        poses.append(pose)
    before = deepcopy(poses)
    driver = (dict(fps=24,width=720,height=1280), poses)
    hits = sync._alignment(sheet, driver)
    assert [h["nearest_hit_ms"] for h in hits] == [83]*6
    suggestion = sync._summary(sheet, driver, hits)["suggested_ms"]
    assert suggestion == 80
    adjusted = sync.shift_sheet(sheet, suggestion)
    assert [h["nearest_hit_ms"] for h in sync._alignment(adjusted, driver)] == [3]*6
    assert poses == before


def test_cues_follow_music_across_fixed_take_boundaries(monkeypatch):
    sheet = _score(monkeypatch)
    before = deepcopy(sheet)
    adjusted = sync.shift_sheet(sheet, 100)
    assert sheet == before
    assert adjusted["performance"] == before["performance"]
    assert adjusted["music"]["downbeats"] == [.1,2.1]
    assert adjusted["music"]["accents"] == [.1,1.55,1.6]
    assert adjusted["music"]["rhythm_changes"] == [1.1]
    assert adjusted["music"]["breaks"] == [[.1,.35],[2.6,3]]
    assert adjusted["shots"][1]["beats"] == [.1,.6,1.1]
    first, second = adjusted["takes"]
    assert first["end"] == second["start"] == 1.5
    assert "Accent beats at [0.1] seconds." in first["prompt"]
    assert "Accent beats at [0.05, 0.1] seconds." in second["prompt"]
    assert second["motion"] == before["takes"][1]["motion"]
    early = sync.shift_sheet(sheet,-100)
    assert early["music"]["downbeats"] == [1.9]
    assert early["music"]["breaks"] == [[0.,.15],[2.4,2.9]]
    assert early["shots"][0]["beats"] == [.4,.9,1.4]
    with pytest.raises(ValueError):
        sync.shift_sheet(adjusted, -100)


def _samples(audio):
    with wave.open(io.BytesIO(audio)) as wav:
        assert wav.getparams()[:3] == (2, 2, 48000)
        return np.frombuffer(wav.readframes(wav.getnframes()), "<i2").reshape(-1, 2)


@media
@pytest.mark.parametrize("offset", [-120, 80])
def test_exact_stereo_shift_no_wraparound_or_extra_tail(offset):
    audio = dance_music.original_breakbeat(4)
    original = _samples(audio)
    result = _samples(sync.shift_audio(audio, 3, offset))
    assert result.shape == (144000, 2)
    amount = offset * 48
    silent = result[:amount] if offset > 0 else result[amount:]
    assert not silent.any()
    first, dest = max(-amount,0), max(amount,0)
    # Allow a 2 ms anti-click ramp at cuts. The middle is sample accurate.
    count = len(result) - abs(amount)
    assert np.max(np.abs(result[dest+100:dest+count-100].astype(float) -
                         original[first+100:first+count-100])) <= 1
    assert 14000 < np.abs(result).max() < 19000


@media
def test_rejects_bad_offset_short_or_unsafe_audio():
    for offset in (501,-600,1.2,True):
        with pytest.raises(ValueError):
            sync.shift_audio(b"bad", 3, offset)
    for audio in (dance_music.original_breakbeat(1), b"#EXTM3U\nfile:///etc/passwd\n", b""):
        with pytest.raises(ValueError):
            sync.shift_audio(audio, 3, 50)


@media
def test_peak_protection_preserves_channel_balance():
    audio = io.BytesIO()
    with wave.open(audio, "wb") as stream:
        stream.setparams((2, 2, 48000, 48000, "NONE", ""))
        stream.writeframes(np.array([32767, -16384], dtype="<i2").tobytes()*48000)
    samples = _samples(sync.shift_audio(audio.getvalue(), 1, 100))
    assert 28000 < samples.max() < 29000
    assert samples[6000,0] == pytest.approx(-2*int(samples[6000,1]),abs=2)


@media
@pytest.mark.skipif(not shutil.which("ffprobe"), reason="Requires ffprobe")
def test_preview_keeps_reference_packet_hashes_and_times(tmp_path):
    path = tmp_path/"reference.mp4"
    subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=s=90x160:r=24:d=3",
                    "-c:v","libx264","-threads","2",str(path)],check=True)
    audio = sync.shift_audio(dance_music.original_breakbeat(3),3,80)
    target = tmp_path/"preview.mp4"
    target.write_bytes(sync.trials.audition(path.read_bytes(),audio,0,3))

    def packets(source):
        return json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","v",
            "-show_entries","packet=pts_time,duration_time,data_hash","-show_data_hash","sha256",
            "-of","json",str(source)]))["packets"]
    before = packets(path)
    assert len(before)==72 and all("data_hash" in p for p in before)
    assert before==packets(target)
    streams = json.loads(subprocess.check_output(["ffprobe","-v","error","-show_entries",
        "stream=duration,channels,sample_rate","-of","json",str(target)]))["streams"]
    assert len(streams)==2 and streams[1]["channels"]==2
    assert streams[1]["sample_rate"]=="48000"
    assert all(float(s["duration"]) == pytest.approx(3,abs=.025) for s in streams)


def test_preview_is_session_local_and_requires_explicit_apply(monkeypatch):
    monkeypatch.setattr(sync, "shift_audio", lambda *args: b"shifted")
    monkeypatch.setattr(sync.trials, "audition", lambda *args: b"preview")
    script = """
import streamlit as st
from silver_screen.dance_sync import render_sync
sheet,audio=render_sync(st.session_state['sheet'],st.session_state['driver'],b'ref',b'original',
                        key=st.session_state['project'])
st.session_state['active'] = sheet['music'].get('offset_ms',0),audio
"""
    app = AppTest.from_string(script,default_timeout=60)
    score = _score(monkeypatch)
    hits = [dict(beat=b,nearest_hit_ms=83) for b in score["music"]["beats"]]
    report = dict(digest=sha256(b"ref").hexdigest(), fps=24,width=720,height=1280,beat_alignment=hits)
    app.session_state["sheet"] = score
    app.session_state["driver"] = (report, [{}]*72)
    app.session_state["project"] = "one"
    app.run()

    def press(label):
        assert not app.exception
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception

    press("Try +80 ms")
    assert app.slider[0].value == 80
    press("Preview reference with music")
    assert app.session_state["active"] == (0,b"original")
    press("Apply this timing")
    assert app.session_state["active"] == (80,b"shifted")
    app.slider[0].set_value(-20).run()
    assert app.session_state["active"] == (80,b"shifted")
    assert all(b.label != "Apply this timing" for b in app.button)
    press("Restore original timing")
    assert app.session_state["active"] == (0,b"original")
    assert app.slider[0].value == 0
    app.slider[0].set_value(-20).run()
    press("Preview reference with music")
    press("Apply this timing")
    app.session_state["project"] = "two"
    app.run()
    assert app.session_state["active"] == (0,b"original")
    assert "offset_ms" not in app.session_state["sheet"]["music"]
