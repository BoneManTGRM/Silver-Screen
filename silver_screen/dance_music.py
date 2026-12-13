"""Original stereo breakbeats, beat maps and conservative portrait delivery.

No sample downloads, rendering service, network decoder or temporal upsampling.
Tempo and meter estimates assume a 4/4 recording with a mostly steady pulse.
"""
from __future__ import annotations

import io
import math
from pathlib import Path
import re
import subprocess
import tempfile
import wave

import numpy as np

from .media_probe import _ffmpeg_path

_RATE = 48000
_TAU = 2 * np.pi
# Keep playlists, scripts and network protocols out of the upload path.
_INPUT = [
    "-protocol_whitelist", "file",
    "-format_whitelist", "wav,mp3,flac,aac,ogg,mov,mp4,m4a,3gp,3g2,mj2,matroska,webm",
]


def _validate(duration: float, bpm: float | None = None) -> None:
    if not 1 <= duration <= 120:
        raise ValueError("Choose a duration between 1 and 120 seconds.")
    if bpm is not None and not 60 <= bpm <= 200:
        raise ValueError("Choose a tempo between 60 and 200 BPM.")


def original_breakbeat(duration: float = 15, bpm: float = 120) -> bytes:
    """Synthesize a deterministic, swung funk break in E minor at 48 kHz."""
    _validate(duration, bpm)
    mix = np.zeros((round(duration * _RATE), 2), dtype=np.float32)
    rng = np.random.default_rng(1709)
    step = 15 / bpm
    clock = np.arange(_RATE) / _RATE

    def play(at, signal, gain=1.0, pan=0.0):
        start = round(at * _RATE)
        target = mix[start:start + len(signal)]
        if len(target):
            x = signal[:len(target)] * gain
            target[:, 0] += x * math.sqrt(1 - pan)
            target[:, 1] += x * math.sqrt(1 + pan)

    def transient(t):
        return np.diff(rng.standard_normal(len(t) + 1)) / 2

    t = clock[:24000]
    # Pitch sweep with a short beater click and a separate tuned snare body.
    kick = np.sin(_TAU * (49*t + 2.1*(1-np.exp(-72*t)))) * np.exp(-12*t)
    kick += 0.14 * transient(t) * np.exp(-440*t)
    snare = 0.55 * np.sin(_TAU * (185*t - 0.5*np.exp(-160*t))) * np.exp(-33*t)
    snare += 0.43 * rng.standard_normal(len(t)) * np.exp(-22*t)
    snare += 0.22 * transient(t) * np.exp(-16*t) * np.sin(480*t)**2
    hat = transient(t) + 0.18 * np.sign(np.sin(39100*t) * np.sin(11760*t))
    closed, opened = hat*np.exp(-56*t), hat*np.exp(-13*t)
    crash = transient(clock) * np.exp(-5*clock)

    def note(at, midi, length, gain, pan, brass=False):
        t = clock[:min(_RATE, round(length * _RATE))]
        frequency = 440 * 2**((midi-69)/12)
        phase = _TAU * frequency * (t + (0.0003 if brass else 0.0007)*(1-np.exp(-110*t)))
        tone = np.sin(phase) + 0.35*np.sin(2*phase) + 0.17*np.sin(3*phase)
        if brass:
            tone += sum(np.sin(h*phase)/h for h in range(4, 10))
        env = (1-np.exp(-500*t)) * np.exp(-t*(5 if brass else 8))
        env *= np.minimum(1, (length-t)*90)
        play(at, np.tanh(1.4*tone)*env, gain, pan)

    # Forward/reverse needle chirps made by tracing a velocity curve through
    # a voiced oscillator. Short crossfader cuts answer the brass.
    def scratch(at, length, pan):
        t = clock[:round(length*_RATE)]
        u = t / length
        phase = 260 * length * np.sin(_TAU*u)
        gate = np.sin(np.pi*u)**2 * np.clip(4*np.sin(5*np.pi*u)+1, 0, 1)
        voice = np.sin(phase) + 0.6*np.sin(3*phase) + 0.45*np.sin(5*phase)
        play(at, gate * (voice + transient(t)*0.23), 0.16, pan)

    # Four phrase variations, a denser power section, then a stop and a sting.
    bass = ((0, 40), (3, 40), (6, 43), (8, 40), (10, 47), (13, 50), (15, 43))
    kicks = ({0, 3, 6, 10, 14}, {0, 6, 8, 11, 15}, {0, 3, 8, 10, 14})
    for n in range(math.ceil(duration / step)):
        bar, i = divmod(n, 16)
        at = step * (n + (0.075 if i % 2 else 0))
        power = bar % 8 in (4, 5)
        if n and n*step >= duration - 1:
            continue
        if n and n*step >= duration - 1.5:
            if (n+1)*step >= duration - 1:
                scratch(at, step, 0.4)
            continue
        if i in kicks[bar % 3] or (power and i in (7, 8)):
            play(at, kick, 0.97 if i == 0 else 0.81)
        if i in (4, 12):
            play(at+0.003, snare, 0.96)
            play(at+0.022, snare, 0.17, -0.65)
        elif i == 7 or (i in (13, 14, 15) and bar % 2):
            play(at, snare, 0.24 + i%3 * 0.09, -0.25)
        if i % 2 == 0 or power or i in (3, 11):
            play(at, opened if i in (6, 14) else closed,
                 0.17 if i % 2 == 0 else 0.095, 0.36 if i % 2 else -0.24)
        if i == 0:
            play(at, crash, 0.15 if power else 0.10, 0.25)
        for pos, pitch in bass:
            if i == pos:
                note(at+0.006, pitch-12 if i in (0, 8) else pitch, step*1.7, 0.42, 0)
        if i in ((0, 3, 10) if bar % 2 == 0 else (2, 8)):
            chord = (64, 67, 71, 74) if i != 10 else (62, 66, 69, 72)
            for j, pitch in enumerate(chord):
                note(at+j*0.002, pitch, step*1.35, 0.105, -0.6+j*0.4, True)
                note(at+3*step, pitch, step, 0.032, 0.6-j*0.4, True)
        if i in (9, 12) and bar % 2:
            scratch(at, step*2.6, 0.38 if i == 9 else -0.38)

    if duration >= 2:
        end = duration - 1
        play(end, kick)
        play(end, crash, 0.16)
        for j, pitch in enumerate((40, 64, 67, 71, 78)):
            note(end + j*0.017, pitch, 0.95, 0.28 if not j else 0.14, 0.15*j, True)
    mix[-2400:] *= np.linspace(1, 0, 2400)[:, None]
    # Gentle saturation with true-peak headroom for subsequent AAC encoding.
    pcm = (np.tanh(mix * 1.4) * 18300).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((2, 2, _RATE, len(pcm), "NONE", ""))
        wav.writeframes(pcm.tobytes())
    return out.getvalue()


def _run(*args: str, timeout: int = 45) -> subprocess.CompletedProcess:
    exe = _ffmpeg_path()
    if not exe:
        raise RuntimeError("FFmpeg is required for Dance Studio.")
    try:
        return subprocess.run(
            [exe, "-nostdin", "-hide_banner", "-nostats", "-xerror", *args],
            capture_output=True, timeout=timeout, check=True,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Unable to process media. Check the format and duration.") from exc


def _decode(path: Path, duration: float) -> np.ndarray:
    result = _run(*_INPUT, "-i", str(path), "-map", "0:a:0", "-t", str(duration),
                  "-ac", "1", "-ar", "12000", "-f", "f32le", "-")
    mono = np.frombuffer(result.stdout, dtype="<f4")
    if len(mono) < round(12000*duration) - 120:
        raise ValueError("The soundtrack is shorter than the performance.")
    if not np.isfinite(mono).all() or np.max(np.abs(mono)) < 1e-4:
        raise ValueError("The soundtrack is silent or invalid.")
    return mono


def _breaks(mono: np.ndarray) -> list[list[float]]:
    blocks = mono[:len(mono)//600*600].reshape(-1, 600)
    rms = np.sqrt(np.mean(blocks**2, axis=1))
    quiet = rms < np.percentile(rms, 85)*0.12
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    return [[a/20, b/20] for a, b in edges.reshape(-1, 2).tolist() if b-a >= 5]


def analyze_music(audio: bytes, duration: float = 15, bpm: float | None = None) -> dict:
    """Estimate beats from positive spectral flux, following nearby transients.

    BPM overrides the pulse period, not its phase. Downbeats are estimates from
    grouped bass and full-band transients. Confidence measures beat regularity.
    """
    _validate(duration, bpm)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/"soundtrack"
        path.write_bytes(audio)
        mono = _decode(path, duration)
    # Center a 40 ms Hann window every 10 ms and separate bass from hats.
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(mono, 240), 480)[::120]
    bins = np.abs(np.fft.rfft(frames * np.hanning(480), axis=1))
    increase = np.maximum(0, np.diff(np.sqrt(bins), axis=0, prepend=0))
    bass = increase[:, 1:8].sum(axis=1)
    flux = increase.sum(axis=1) + bass * 3
    # Sharp note endings can also spread energy into nearby bins. Suppress
    # those false attacks when the total window energy is falling rapidly.
    energy = np.sum(bins**2, axis=1)
    flux[np.r_[False, energy[1:] < 0.90 * energy[:-1]]] *= 0.1
    flux = np.maximum(0, flux - np.median(flux))
    flux = np.convolve(flux, [0.25, 0.5, 0.25], "same")
    if flux.max() < 1e-5:
        raise ValueError("No musical pulse detected.")
    flux /= flux.max()
    peaks = np.flatnonzero((flux >= np.roll(flux, 1)) & (flux > np.roll(flux, -1))
                           & (flux > 0.09))
    if len(peaks) < 2:
        raise ValueError("Too few transients to place the beats.")
    if bpm is None:
        # Score integer tempos with fractional lags. Reward repetition at both
        # a beat and a bar, with a modest preference for ordinary dance tempi.
        lags = np.arange(min(len(flux), 402))
        corr = np.array([np.dot(flux[k:], flux[:len(flux)-k]) for k in lags])
        tempos = np.arange(60, 201)
        periods = 6000 / tempos
        strength = sum(
            weight * np.interp(periods*n, lags, corr, right=0)
            for n, weight in ((1, 1.0), (2, 0.65), (4, 0.35))
        )
        bpm = int(tempos[np.argmax(strength * (1 - 0.15*np.log2(tempos/120)**2))])
    period = 6000 / bpm
    positions = np.arange(len(flux))
    phases = np.rint(positions % period).astype(int) % round(period)
    phase = np.bincount(phases, weights=flux).argmax()
    if phase >= period - 2:
        phase = 0
    grid = np.arange(float(phase), duration*100-1, period)
    beats, weights, patterns = [], [], []
    max_bass = max(1e-8, bass.max())
    for center in grid:
        nearby = peaks[np.abs(peaks-center) <= min(period/5, 7)]
        tick = int(nearby[np.argmax(flux[nearby])]) if len(nearby) else round(center)
        # Treat a one-hop difference as analysis jitter. Retain larger
        # performance offsets from the predicted beat.
        if abs(tick-center) <= 1:
            tick = round(center)
        beats.append(0.0 if tick <= 2 else min(tick/100, duration))
        weights.append(flux[tick] + bass[tick] / max_bass)
        patterns.append(np.interp(center + period*np.arange(4)/4, positions, flux))
    bar = max(range(4), key=lambda i: sum(weights[i::4]))
    changes = []
    for i in range(4, len(patterns)):
        if np.linalg.norm(patterns[i]-patterns[i-4]) > 0.45:
            if not changes or beats[i]-changes[-1] >= 1:
                changes.append(beats[i])
    return {
        "bpm": bpm,
        "beats": beats,
        "downbeats": beats[bar::4],
        "accents": [float(i)/100 if i > 2 else 0.0 for i in peaks
                    if flux[i] >= 0.45 and i+1 < duration*100],
        "rhythm_changes": changes,
        "breaks": _breaks(mono),
        "confidence": round(float(np.mean(np.minimum(1, weights))), 3),
    }


def _video_info(path: Path) -> dict:
    # The imageio distribution includes FFmpeg but may not include ffprobe.
    result = _run(*_INPUT, "-i", str(path), "-map", "0:v:0", "-frames:v", "1",
                  "-f", "null", "-")
    report = result.stderr.decode(errors="replace").split("Output #", 1)[0]
    video = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b.*?([\d.]+) fps", report)
    if not video or float(video[3]) <= 0:
        raise ValueError("Unable to verify video dimensions and frame rate.")
    return {"width": int(video[1]), "height": int(video[2]), "fps": float(video[3])}


def deliver_video(video: bytes, audio: bytes, duration: float = 15,
                  full_hd: bool = True) -> tuple[bytes, dict]:
    """Fit the entire dancer on a 9:16 canvas, preserving input frame timing.

    All dimensions and rates in 'native' describe the supplied render. No
    assumption is made about enhancements performed upstream by a provider.
    """
    _validate(duration)
    with tempfile.TemporaryDirectory() as folder:
        source, track, output = (Path(folder)/p for p in ("render", "track", "output.mp4"))
        source.write_bytes(video)
        track.write_bytes(audio)
        native = _video_info(source)
        _decode(track, duration)
        w, h = native["width"], native["height"]
        unit = 120 if full_hd else min(120, 2*math.ceil(max(w/18, h/32)))
        width, height = unit*9, unit*16
        # Preserve the entire silhouette, including hands and feet in freezes.
        # A slight contrast/saturation lift avoids whitening skin or crushing shadows.
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:"
            "force_divisible_by=2:flags=lanczos,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,"
            "eq=contrast=1.025:saturation=1.035,format=yuv420p"
        )
        _run(*_INPUT, "-i", str(source), *_INPUT, "-i", str(track),
             "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
             "-t", str(duration), "-vf", vf, "-fps_mode", "passthrough", "-c:v", "libx264",
             "-preset", "fast", "-crf", "16", "-threads", "4",
             "-af", f"afade=t=out:st={duration-0.05}:d=0.05,alimiter=limit=0.93:level=false:latency=1",
             "-ar", "48000", "-ac", "2", "-c:a", "aac", "-b:a", "256k",
             "-movflags", "+faststart", str(output), timeout=600)
        delivery = _video_info(output)
        # The audio track can mask truncated picture duration at container level.
        check = _run(*_INPUT, "-i", str(output), "-map", "0:v:0", "-progress",
                     "pipe:1", "-f", "null", "-", timeout=180)
        times = re.findall(rb"out_time_us=(\d+)", check.stdout)
        if not times or int(times[-1])/1e6 < duration - 1/native["fps"]:
            raise ValueError("Picture is shorter than the performance. Replace the missing shots.")
        return output.read_bytes(), {
            "native": native,
            "delivery": delivery,
            "upscaled": min(width/w, height/h) > 1,
            "interpolated": False,
            "audio": "Stereo AAC 48 kHz",
            "grade": "Contrast +2.5%, saturation +3.5%",
        }
