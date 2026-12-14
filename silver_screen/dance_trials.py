"""Comparable five-second trials and a native, music-driven freestyle path.

An approved action launches one job. Comparison and playback are CPU-only.
"""
from __future__ import annotations

import io
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import dance_motion as motion, dance_studio as studio
from .ai_video import image_to_data_url
from .comfyui import WAN_14B_FPS, WAN_14B_STEPS, WAN_MOTION_NEGATIVE_PROMPT

ANIMATE = "Wan-Animate-2"
DANCER = "Wan-Dancer"
BASELINE = "Wan 2.2 I2V A14B"
MODELS = (ANIMATE, DANCER, BASELINE)


def trial_plan(sheet, start, duration=5):
    if start < 0 or duration not in (5, 10, 15) or start + duration > sheet["duration"]:
        raise ValueError("Choose a complete music window.")
    end = start + duration
    motion_text = " ".join(
        f'{max(0, s["start"]-start):.2f}s {s["move"]}. {s["direction"]}'
        for s in sheet["shots"] if start < s["end"] and s["start"] < end)
    accents = [round(t-start, 2) for t in sheet["music"]["accents"] if start <= t < end]
    acting = studio.performance.performance_prompt(
        start, end, sheet["duration"], sheet["expression"], sheet["energy"], shots=sheet["shots"])
    return dict(start=start, duration=duration, motion=motion_text,
                prompt=sheet["direction"] + f"Accent beats at {accents} seconds. {motion_text} {acting}")


def submit_trial(model, sheet, start, seed, anchor, audio, *, approved, reviewed,
                 duration=5, video=None, driver=None, freestyle=False):
    if model not in MODELS or not approved or not reviewed or not anchor or not audio:
        raise ValueError("Select a model, authorize the inputs and approve this job.")
    if not isinstance(seed, int) or not 0 <= seed < 2**31:
        raise ValueError("Choose a valid trial seed.")
    if freestyle:
        if model != DANCER:
            raise ValueError("Freestyle requires the music model.")
    elif (duration != 5 or not video or not driver or not driver[0]["passed"]
          or driver[0]["digest"] != sha256(video).hexdigest()):
        raise ValueError("Compare against a verified five-second reference window.")
    if sheet.get("require_identity") and not studio.photo_ready(anchor):
        raise ValueError("Choose a clear, single-person reference before rendering.")
    trial = trial_plan(sheet, start, duration)
    photo = image_to_data_url(io.BytesIO(anchor), max_bytes=1_000_000)
    if not photo:
        raise ValueError("Provide a full-body reference image.")
    kwargs = dict(seed=seed, image=photo, duration=duration, video_size=tuple(sheet["size"]))
    if model == DANCER:
        from .dance_dancer import DancerClient, prepare_audio
        kind, client = "dancer", DancerClient
        kwargs.update(audio=prepare_audio(audio, duration, start=start), energy=sheet["energy"])
    elif model == ANIMATE:
        kind, client = "dance", motion.DanceClient
        with TemporaryDirectory() as root:
            path = Path(root, "driver.mp4")
            path.write_bytes(video)
            segment = motion.trim_reference(path, start, start+duration, studio.FPS)
        kwargs.update(reference=segment, fps=studio.FPS, steps=10, motion_prompt=trial["motion"])
    else:
        # Use only the existing 14B function, never an arbitrary default reference workflow.
        kind, client = "video", None
        kwargs.update(steps=WAN_14B_STEPS, negative_prompt=WAN_MOTION_NEGATIVE_PROMPT,
                      allow_retake=False, dance_trial=True)
    if studio.modal_configured():
        _, function = studio.modal_function("render_wan14", app_setting="SILVER_SCREEN_MODAL_APP")
        return function.spawn(kind, trial["prompt"], kwargs).object_id
    if client is None:
        raise ValueError("Import an existing baseline or configure the 14B worker.")
    return client().create_prediction(trial["prompt"], **kwargs)["id"]


def check_freestyle(clip, sheet, duration, anchor):
    """Compare native cadence, activity, power attempts and real audio accents."""
    frames = 149 * (duration // 5)
    report, poses = studio.inspect(clip, frames/30, anchor=anchor, minimum=.85,
                                    require_identity=sheet.get("require_identity", False),
                                    closing_face=sheet.get("closing_face", False))
    if (report["frames"] != frames or abs(report["fps"] - 30) > .001
            or (report["width"], report["height"]) != tuple(sheet["size"])):
        report["issues"].append(dict(code="native_format_mismatch"))
    studio.check_footwork(report, poses, sheet, end=duration)
    for shot in sheet["shots"]:
        if shot["power"] and shot["end"] <= duration:
            lo = round(shot["start"] * 30)
            hi = round(shot["end"] * 30)
            if not motion.rotation_evidence(poses[lo:hi], 9/16):
                report["issues"].append(dict(code="rotation_unconfirmed", start=shot["start"]))
    report["beat_alignment"] = studio.beat_alignment(poses, report["fps"], 9/16,
                                                     sheet["music"]["beats"], 0, frames/30)
    report["passed"] = not report["issues"]
    return report


def costs(seconds):
    """Public list rates, USD for one worker. Not a quote or spending limit."""
    return {"H100": round(seconds*.001192, 4), "L40S": round(seconds*.000553, 4)}


def formats():
    return {ANIMATE: studio.FPS, DANCER: 30, BASELINE: WAN_14B_FPS}


def audition(data, audio, start, seconds):
    """Mux the scored music window for listening. Preserve every native video packet."""
    from .dance_music import _INPUT, _run

    if not 0 <= start <= 120 or not 0 < seconds <= 30:
        raise ValueError("Select a valid music window.")
    with TemporaryDirectory() as root:
        clip, music, output = (Path(root, f) for f in ("clip.mp4", "music", "audition.mp4"))
        clip.write_bytes(data)
        music.write_bytes(audio)
        _run("-protocol_whitelist", "file", "-f", "mov", "-i", str(clip),
             *_INPUT, "-i", str(music), "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "-1",
             "-map_chapters", "-1", "-c:v", "copy", "-af",
             f"atrim=start={start}:duration={seconds},asetpts=PTS-STARTPTS",
             "-c:a", "aac", "-b:a", "256k", "-ac", "2", "-ar", "48000",
             "-movflags", "+faststart", str(output))
        return output.read_bytes()
