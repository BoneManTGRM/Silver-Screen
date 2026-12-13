"""Private camera rehearsal, using a local Three.js perspective projection.

The export includes only choreography labels, timing and camera data.
The in-session rehearsal can also play a local audio mix and show pose data.
"""
from __future__ import annotations

from bisect import bisect_right
from io import BytesIO
import json
import math
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ENVIRONMENTS = ("Cinema", "Rooftop", "Warehouse")
CAMERAS = ("Locked wide", "Slow dolly in", "Smooth lateral track")
_STAGE = Path(__file__).with_name("stage")


def stage_timeline(sheet, camera="Locked wide", environment="Cinema"):
    """Bake a reproducible, frame-addressable 9:16 camera path in metres."""
    if camera not in CAMERAS or environment not in ENVIRONMENTS:
        raise ValueError("Unknown camera or environment.")
    duration, fps = float(sheet["duration"]), int(sheet["fps"])
    if not 1 <= duration <= 120 or not 1 <= fps <= 120:
        raise ValueError("Duration or frame rate outside preview range.")

    def times(field):
        return sorted({float(t) for t in sheet["music"].get(field, ()) if 0 <= float(t) < duration})

    beats, downbeats, accents = times("beats"), times("downbeats"), times("accents")
    shots = [{"move": str(s["move"])[:48], "start": float(s["start"]), "end": float(s["end"])}
             for s in sheet["shots"]]
    if not shots or shots[0]["start"] != 0 or not math.isclose(shots[-1]["end"], duration):
        raise ValueError("The camera requires a complete shot list.")
    # Ease across the whole move, reaching the final composition on a musical
    # accent just before the last hold. Never jump the camera on a drum hit.
    stop = shots[-1]["start"] if not sheet["shots"][-1]["active"] else duration
    stop = stop or duration
    arrival = max((t for t in downbeats + accents if max(.8 * stop, stop - .65) <= t <= stop),
                  default=stop)

    def pulse(t, marks):
        i = bisect_right(marks, t)
        return max(0., 1 - (t - marks[i - 1]) / .24) ** 2 if i else 0.

    frames = []
    for i in range(round(duration * fps)):
        t = i / fps
        u = min(t / arrival, 1.)
        progress = u * u * (3 - 2 * u)
        x = 1.9 * (progress - .5) if camera == CAMERAS[2] else 0.
        z = 6.4 - (progress * 1.05 if camera == CAMERAS[1] else 0.)
        frames.append({
            "position": [round(x, 5), 1.45, round(z, 5)],
            "light": round(max(.5 * pulse(t, beats), pulse(t, downbeats), .72 * pulse(t, accents)), 4),
            "beat": bisect_right(beats, t),
        })
    return dict(camera=camera, environment=environment, duration=duration, fps=fps,
                width=540, height=960, target=[0, .72, 0], verticalFov=44,
                frames=frames, shots=shots, downbeats=downbeats, accents=accents, beats=beats)


def _viewer(data, audio=None):
    if audio:
        from base64 import b64encode
        from tempfile import TemporaryDirectory
        from .dance_music import _INPUT, _run
        # Send only the scored window to the private browser, without tags or
        # attached artwork. Use the audio clock so dropped draws cannot drift.
        with TemporaryDirectory() as root:
            source = Path(root, "audio")
            source.write_bytes(audio)
            mix = _run(*_INPUT, "-i", str(source), "-t", str(data["duration"]),
                       "-map", "0:a:0", "-map_metadata", "-1", "-ac", "2", "-ar", "48000",
                       "-b:a", "160k", "-f", "mp3", "-").stdout
        data["sound"] = "data:audio/mpeg;base64," + b64encode(mix).decode("ascii")

    payload = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")

    def read(name):
        return (_STAGE / name).read_text(encoding="utf-8")

    return (read("viewer.html")
            .replace("/*THREE*/", "/*" + read("THREE-LICENSE") + "*/\n" + read("three.min.js.txt"))
            .replace("/*TIMELINE*/", payload))


def stage_html(sheet, camera="Locked wide", environment="Cinema", *, audio=None):
    """Return a seekable, self-contained preview suitable for an iframe."""
    return _viewer(stage_timeline(sheet, camera, environment), audio)


def stage_export(sheet, camera="Locked wide", environment="Cinema"):
    """Portable editorial handoff with no external dependencies in the viewer."""
    data = stage_timeline(sheet, camera, environment)
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("stage.html", _viewer(data))
        archive.writestr("timeline.json", json.dumps(data, allow_nan=False))
        # Bundle a self-contained timeline for local HyperFrames composition.
        # An operator with a compatible license supplies the GSAP runtime.
        adapter = (_STAGE / "adapters.mjs").read_text().replace("export function", "function")
        payload = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
        html = ((_STAGE / "graphics.html").read_text()
                .replace("DURATION", str(data["duration"]))
                .replace("/*ADAPTER*/", adapter)
                .replace("/*TIMELINE*/", payload))
        archive.writestr("index.html", html)
        for name in ("adapters.mjs", "README.md", "Composition.jsx"):
            archive.writestr(name, (_STAGE / name).read_bytes())
    return output.getvalue()


def rehearsal_html(sheet, driver, *, audio=None):
    """Session-only projection of the driver's measured joints, without gap filling.

    Normalize the track to the guide for framing. The coordinate scale is
    arbitrary, and depth comes from the pose estimator, not a calibrated lens.
    """
    report, track = driver
    if not track or len(track) != report["frames"]:
        raise ValueError("Incomplete motion track.")
    plan = stage_timeline(sheet, sheet["camera"], sheet["environment"])
    aspect = report["width"]/report["height"]
    parts = ("shoulder", "elbow", "wrist", "hip", "knee", "ankle", "heel", "foot_index")
    names = tuple(side + part for side in ("left_", "right_") for part in parts)
    points = []
    for frame in track:
        sample = []
        for name in names:
            x, y, z, confidence = frame.get(name, (0, 0, 0, 0))
            valid = 0 <= x <= 1 and 0 <= y <= 1 and abs(z) < 3 and confidence >= .55
            sample.append((x, y, z) if valid else None)
        points.append(sample)
    observed = sorted(p[1] for frame in points for p in frame if p)
    if not observed:
        raise ValueError("No visible joint positions.")
    floor = observed[int(.98 * len(observed))]
    scale = 1.35 / max(.25, floor - observed[int(.02 * len(observed))])
    for i, item in enumerate(plan["frames"]):
        index = min(len(points)-1, round(i * report["fps"] / plan["fps"]))
        item["bones"] = [
            [round((p[0]-.5)*aspect*scale, 4), round((floor-p[1])*scale, 4),
             round(-p[2]*aspect*scale, 4) or 0.0] if p else None for p in points[index]
        ]
    return _viewer(plan, audio)
