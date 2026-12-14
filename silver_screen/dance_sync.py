"""Session-only beat alignment for a scored, already inspected reference.

Positive offsets delay the music. Never retime a picture or change a take
boundary to improve this diagnostic. The same movement can be intentional
syncopation, so the operator must audition and explicitly apply each shift.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
import wave

import numpy as np

from . import dance_music as music, dance_studio as studio, dance_trials as trials


def alignment_summary(alignment, beats, fps, confidence):
    """Estimate signed phase only for consistent, independently observed hits."""
    if not 1 <= fps <= 120:
        raise ValueError("Invalid frame rate.")
    # At a fast tempo one motion peak can be nearest to two grid points.
    # Keep the closer hit only. Never count a missing peak as a zero offset.
    eligible = set(beats)
    hits = {}
    for row in alignment:
        beat, delta = row["beat"], row["nearest_hit_ms"]
        if beat not in eligible or delta is None or not -200 <= delta <= 200:
            continue
        frame = round((beat + delta / 1000) * fps)
        if frame not in hits or abs(delta) < abs(hits[frame]):
            hits[frame] = delta
    offsets = [hits[i] for i in sorted(hits)]
    count, total = len(offsets), len(eligible)
    result = dict(hits=count, beats=total, median_ms=None, suggested_ms=None)
    if count < 4 or count < .55 * total or not .2 <= confidence <= 1:
        return result
    center = median(offsets)
    # Reject a drifting tempo, mixed leads/lags or high scatter. Input
    # resolution is one video frame, even for sub-frame soundtrack edits.
    tolerance = max(30., 1000 / fps)
    consistent = [d for d in offsets if abs(d-center) <= tolerance]
    mid = len(consistent) // 2
    if (len(consistent) < max(4, .75 * count)
            or abs(median(consistent[:mid]) - median(consistent[-mid:])) > tolerance):
        return result
    result["median_ms"] = int(round(center / 10)) * 10
    intervals = np.diff(sorted(eligible))
    if len(intervals) and tolerance <= abs(center) <= min(160, 400 * median(intervals)):
        result["suggested_ms"] = result["median_ms"]
    return result


def _validate(seconds, offset_ms):
    if (not 1 <= seconds <= 30 or type(offset_ms) is not int or abs(offset_ms) > 500):
        raise ValueError("Choose a 1–30 second score and an offset within half a second.")


def shift_audio(audio: bytes, seconds: float, offset_ms: int) -> bytes:
    """Move only the scored samples, leaving silence at the exposed edge."""
    _validate(seconds, offset_ms)
    if not audio or len(audio) > 120 * 1024**2:
        raise ValueError("Invalid soundtrack size.")
    rate = 48000
    samples = round(seconds * rate)
    with TemporaryDirectory() as folder:
        path = Path(folder, "track")
        path.write_bytes(audio)
        source = music._stereo(path, seconds)
    shift = offset_ms * (rate // 1000)
    first, dest = max(0, -shift), max(0, shift)
    length = min(len(source), samples) - first
    length = min(length, samples - dest)
    output = np.zeros((samples, 2), dtype=np.float32)
    audible = output[dest:dest+length]
    audible[:] = source[first:first+length]
    # Ramp only newly cut edges to avoid clicks. Do not boost quiet music.
    fade = np.linspace(0, 1, rate//500)[:, None]
    if shift < 0:
        audible[:len(fade)] *= fade
    audible[-len(fade):] *= fade[::-1]
    peak = float(np.max(np.abs(output)))
    if peak < 1e-4:
        raise ValueError("No audible samples remain.")
    output *= min(1., .88 / peak)
    buf = BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setparams((2, 2, rate, samples, "NONE", ""))
        stream.writeframes(np.rint(output * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def shift_sheet(sheet: dict, offset_ms: int) -> dict:
    """Translate score timestamps, preserving the performer's timing and cuts."""
    duration = sheet["duration"]
    _validate(duration, offset_ms)
    result = deepcopy(sheet)
    score = result["music"]
    if score.get("offset_ms", 0):
        raise ValueError("Recalculate each offset from the original recording.")
    score["offset_ms"] = offset_ms
    score.pop("beat_alignment", None)

    def moved(t):
        return round(t + offset_ms / 1000, 6)

    for name in ("beats", "downbeats", "accents", "rhythm_changes"):
        score[name] = [t for t in map(moved, score.get(name, [])) if 0 <= t < duration]
    breaks = [(max(0., moved(a)), min(duration, moved(b))) for a, b in score.get("breaks", [])]
    score["breaks"] = [[a, b] for a, b in breaks if b > a]
    for shot in result["shots"]:
        a, b = shot["start"], shot["end"]
        shot["beats"] = [round(t-a, 3) for t in score["beats"] if a <= t < b]
    for take in result["takes"]:
        a, b = take["start"], take["end"]
        accents = [round(t-a, 3) for t in score["accents"] if a <= t < b]
        acting = studio.performance.performance_prompt(
            a, b, duration, result["expression"], result["energy"], shots=result["shots"])
        take["prompt"] = result["direction"] + f"Accent beats at {accents} seconds. {take['motion']} " + acting
    return result


def _alignment(sheet, driver):
    report, track = driver
    return studio.beat_alignment(track, report["fps"], report["width"]/report["height"],
                                 sheet["music"]["beats"], 0, sheet["duration"])


def _summary(sheet, driver, alignment):
    return alignment_summary(alignment, sheet["music"]["beats"], driver[0]["fps"],
                             sheet["music"].get("confidence", 0))


def _label(summary):
    text = f'{summary["hits"]} of {summary["beats"]} beats near distinct movement hits'
    delta = summary["median_ms"]
    if delta is None:
        return text + ". Too little consistent timing evidence to suggest a shift."
    if not delta:
        return text + ". Median timing is close to the beat."
    side = "after" if delta > 0 else "before"
    return text + f". Movement lands about {abs(delta)} ms {side} the beat at the median."


def render_sync(sheet: dict, driver: tuple, video: bytes, audio: bytes, *, key: str) -> tuple[dict, bytes]:
    """Call with the original score and stable reference key on each rerun."""
    import streamlit as st

    original = (sheet, audio)
    if not driver or len(driver) != 2 or not driver[1]:
        return original
    report = driver[0]
    digest = sha256(video).hexdigest()
    if not isinstance(report, dict) or report.get("digest") != digest:
        st.warning("Inspect this reference before matching the soundtrack.")
        return original
    # Scope preview, proposal and explicit selection to this private session.
    token = sha256((key + digest + sha256(audio).hexdigest()).encode()).hexdigest()
    if st.session_state.get("dance_sync", {}).get("id") != token:
        st.session_state["dance_sync"] = dict(id=token)
    state = st.session_state["dance_sync"]
    active = state.get("applied", original)
    try:
        _validate(sheet["duration"], 0)
        initial = report.get("beat_alignment")
        if initial is None:
            initial = _alignment(sheet, driver)
        baseline = _summary(sheet, driver, initial)
    except (ValueError, TypeError, KeyError, ArithmeticError):
        st.warning("Timing analysis is unavailable. Check the score and reference frame rate.")
        return active

    with st.expander("Sync music to movement"):
        st.write(_label(baseline))
        st.caption("Original timing · Hits are changes in joint speed within 200 ms of a beat. "
                   "Syncopation can be intentional. The picture stays at its original speed.")
        widget = "music_offset_" + token
        suggestion = baseline["suggested_ms"]
        if suggestion is not None and st.button(f"Try {suggestion:+d} ms", key="suggest_"+token):
            st.session_state[widget] = suggestion
        st.session_state.setdefault(widget, 0)
        offset = st.slider("Soundtrack offset (ms)", -500, 500, step=10, key=widget)
        st.caption("Negative starts the music earlier. Positive delays it. The exposed edge is silent. "
                   "Applying a change requires a fresh review.")
        if st.button("Preview reference with music", key="listen_"+token):
            state.pop("preview", None)
            try:
                with st.spinner("Preparing a local preview…"):
                    wav = shift_audio(audio, sheet["duration"], offset)
                    adjusted = shift_sheet(sheet, offset) if offset else sheet
                    if offset:
                        adjusted["music"]["beat_alignment"] = _alignment(adjusted, driver)
                    movie = trials.audition(video, wav, 0, sheet["duration"])
                    state["preview"] = (offset, movie, adjusted, wav)
            except (OSError, ValueError, RuntimeError, TypeError, KeyError, ArithmeticError):
                st.warning("Couldn’t prepare the preview. Check the music length and file formats. "
                           "Your active soundtrack is unchanged.")
        preview = state.get("preview")
        if preview and preview[0] == offset:
            _, movie, adjusted, wav = preview
            st.video(movie, width=360)
            if offset:
                st.caption(_label(_summary(adjusted, driver, adjusted["music"]["beat_alignment"])))
                if st.button("Apply this timing", key=f"apply_{token}_{offset}"):
                    active = state["applied"] = (adjusted, wav)
        if offset != active[0]["music"].get("offset_ms", 0):
            st.caption("This offset is a draft. Preview and apply it to change the active soundtrack.")
        if "applied" in state:
            def restore():
                state.pop("applied", None)
                state.pop("preview", None)
                st.session_state[widget] = 0

            st.button("Restore original timing", key="restore_"+token, on_click=restore)
            st.download_button("Save adjusted track", active[1], "synced.wav", "audio/wav",
                               key="save_music_"+token)
            st.download_button("Save adjusted timing", json.dumps(active[0]), "synced.json",
                               "application/json", key="save_time_"+token)
    if "applied" in state:
        st.caption(f'Active soundtrack · {active[0]["music"]["offset_ms"]:+d} ms')
    return active


def render_take_sync(part: dict, driver: tuple, video: bytes, audio: bytes, *, key: str):
    """Audition a separate motion take against its position in the full score."""
    import streamlit as st

    if not driver or not driver[1] or driver[0].get("digest") != sha256(video).hexdigest():
        return
    report = driver[0]
    start, length = part["routine_offset"], part["duration"]
    token = sha256(f"{key}-{start}-{length}-{sha256(audio).hexdigest()}".encode()).hexdigest()
    with st.expander("Listen to this take with music"):
        st.caption(f"Soundtrack {start:.3f}–{start+length:.3f} s · The reference keeps its original timing.")
        hits = report.get("beat_alignment")
        if hits and "confidence" in part["music"]:
            st.write(_label(_summary(part, driver, hits)))
        if st.button("Play with the scored music", key="hear_take_"+token):
            st.session_state.pop("take_audition", None)
            try:
                with st.spinner("Matching the selected motion to this part of the soundtrack…"):
                    wav = take_window(audio, start, length)
                    movie = trials.audition(video, wav, 0, length)
                    st.session_state["take_audition"] = token, movie, wav
            except (OSError, ValueError, RuntimeError):
                st.warning("Couldn’t prepare this preview. Check the music and video lengths.")
        cached = st.session_state.get("take_audition")
        if cached and cached[0] == token:
            st.video(cached[1], width=360)
            st.download_button("Save practice music for this take", cached[2],
                               f"rehearsal-{start:.3f}s.wav", "audio/wav", key="save_take_music_"+token)


def take_window(audio: bytes, start: float, length: float) -> bytes:
    """Export a stereo practice cue from the scored song, never its first N seconds by default."""
    with TemporaryDirectory() as folder:
        source = Path(folder, "song")
        source.write_bytes(audio)
        samples = music._stereo(source, length, start)
    samples *= min(1., .85 / float(np.abs(samples).max()))
    out = BytesIO()
    with wave.open(out, "wb") as stream:
        stream.setparams((2, 2, 48000, len(samples), "NONE", ""))
        stream.writeframes(np.rint(samples * 32767).astype("<i2").tobytes())
    return out.getvalue()
