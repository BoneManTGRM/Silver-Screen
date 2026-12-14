"""A private, shot-based dance session. No submissions during planning or QC."""
from __future__ import annotations

from hashlib import sha256
import io
import base64
from pathlib import Path
import secrets
import subprocess
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageOps

from . import dance_motion as motion, dance_music as music, dance_performance as performance
from .ai_video import image_to_data_url
from .dance_identity import photo_for_take
from .modal_renderer import ModalComfyUIClient, modal_configured, modal_function

FPS = 24
QUALITY = {"Preview": (432, 768), "Studio": (576, 1024), "Master": (720, 1280)}


def plan(audio, duration, bpm, moves, expression, energy, style, difficulty, camera, location,
         quality, chispa=True, wardrobe="Signature tracksuit", environment="Cinema", fps=FPS):
    score = music.analyze_music(audio, duration, bpm)
    shots = motion.choreography(duration, moves, score["beats"])
    for shot in shots:
        for key in ("start", "end"):
            shot[key] = round(shot[key] * fps) / fps
        shot["beats"] = [round(t - shot["start"], 3) for t in score["beats"]
                         if shot["start"] <= t < shot["end"]]
    cues = dict(duration=duration, expression=expression, energy=energy, shots=shots)
    # Keep the transition through the smile in one continuous take.
    takes = []
    for shot in shots:
        if (takes and shot["end"] - takes[-1]["start"] <= 5 and
                (not shot["active"] or (shot["move"] == "Kick-through" and
                                        takes[-1]["moves"] == ["Coffee grinder"]))):
            takes[-1]["end"] = shot["end"]
            takes[-1]["moves"].append(shot["move"])
        else:
            takes.append(dict(start=shot["start"], end=shot["end"], moves=[shot["move"]]))
    identity = performance.chispa_prompt() if chispa else "Match the authorized adult performer and wardrobe."
    direction = (
        f"{identity} {style}, {difficulty}, {energy:.0%} effort. {wardrobe}. {location}. {camera}. "
        "Full body in portrait with margin for both shoes and hands. Soft side key, consistent "
        "contact shadows, natural shutter blur, visible pores and fabric weave. "
    )
    for take in takes:
        a, b = take["start"], take["end"]
        take["motion"] = " ".join(
            f'{s["start"]-a:.2f}s {s["move"]}. {s["direction"]}'
            for s in shots if a <= s["start"] < b)
        accents = [round(t-a, 2) for t in score["accents"] if a <= t < b]
        take["prompt"] = (
            direction + f"Accent beats at {accents} seconds. {take['motion']} "
            + performance.performance_prompt(a, b, **cues))
    return dict(duration=duration, fps=fps, size=QUALITY[quality], music=score, shots=shots,
                require_identity=bool(chispa), closing_face=bool(chispa and not shots[-1]["active"]),
                direction=direction, energy=energy, expression=expression, wardrobe=wardrobe,
                camera=camera, environment=environment,
                takes=takes, performance=performance.performance_track(fps=fps, **cues))


def match_motion(source, output, start, source_fps, aspect, *, output_fps=FPS, output_aspect=9/16):
    """Compare projected bone directions independent of scale and limb lengths."""
    errors = []
    leg_errors = []
    for index, pose in enumerate(output):
        if not source:
            break
        ref_index = round((start + index / output_fps) * source_fps)
        ref = source[min(ref_index, len(source)-1)]
        angles = []
        legs = []
        for side in ("left_", "right_"):
            for a, b in (("hip", "knee"), ("knee", "ankle"), ("shoulder", "elbow"),
                         ("elbow", "wrist"), ("hip", "shoulder")):
                vectors = []
                for points, ratio in ((pose, output_aspect), (ref, aspect)):
                    p, q = points.get(side+a), points.get(side+b)
                    if p and q and min(p[3], q[3]) >= .5:
                        delta = np.array([(p[0]-q[0])*ratio, p[1]-q[1]])
                        if np.linalg.norm(delta) > .015:
                            vectors.append(delta / np.linalg.norm(delta))
                if len(vectors) == 2:
                    angle = np.degrees(np.arccos(np.clip(vectors[0] @ vectors[1], -1, 1)))
                    angles.append(angle)
                    if b in ("knee", "ankle"):
                        legs.append(angle)
        if len(angles) >= 5:
            errors.append(float(np.median(angles)))
        # Three of four segments ensures that both legs contribute. Hands
        # and shoulders can otherwise hide wholly absent or inverted legs.
        if len(legs) >= 3:
            leg_errors.append(float(np.percentile(legs, 75)))
    return dict(coverage=len(errors)/max(1, len(output)),
                degrees_p90=float(np.percentile(errors, 90)) if errors else 180.,
                leg_coverage=len(leg_errors)/max(1, len(output)),
                leg_degrees_p90=float(np.percentile(leg_errors, 90)) if leg_errors else 180.)


def check_footwork(report, poses, sheet, *, start=0, end=None, driver=None):
    """Screen complete floorwork cues in source, trial and delivery timebases."""
    fps = report["fps"]
    aspect = report["width"]/report["height"]
    end = sheet["duration"] if end is None else end
    for shot in sheet["shots"]:
        if shot.get("move") not in motion.FOOTWORK or not start <= shot["start"] < shot["end"] <= end:
            continue
        a, b = shot["start"] - start, shot["end"] - start
        lo, hi = round(a*fps), min(len(poses), round(b*fps))
        window = poses[lo:hi]
        evidence = motion.footwork_evidence(window, aspect)
        span = dict(start=a, end=b, move=shot["move"], first_frame=lo, end_frame=hi)
        if not evidence["confirmed"]:
            report["issues"].append(dict(code="floorwork_unconfirmed", **span))
        if driver is not None:
            ref, track = driver
            match = match_motion(track, window, start + lo/fps, ref["fps"], ref["width"]/ref["height"],
                                 output_fps=fps, output_aspect=aspect)
            evidence.update(leg_coverage=match["leg_coverage"], leg_degrees_p90=match["leg_degrees_p90"])
            if match["leg_coverage"] < .7 or match["leg_degrees_p90"] > 45:
                report["issues"].append(dict(code="footwork_reference_mismatch", **span))
        report.setdefault("footwork", []).append(dict(**span, **evidence))
    if report["issues"]:
        report["passed"] = False


def anchor_rgb(anchor):
    if not anchor:
        return None
    with Image.open(io.BytesIO(anchor)) as image:
        image.thumbnail((960, 960))
        return np.array(ImageOps.exif_transpose(image).convert("RGB"))


def photo_ready(anchor):
    """Locally check that encoding the reference preserves one comparable face."""
    from .dance_temporal import _face_reviewer
    from .face_review import _SIMILARITY

    if not anchor:
        return False
    reviewer = _face_reviewer(anchor_rgb(anchor))
    if reviewer is None or len(reviewer.reference) != 1:
        return False
    payload = image_to_data_url(io.BytesIO(anchor), max_bytes=1_000_000)
    if not payload:
        return False
    with Image.open(io.BytesIO(base64.b64decode(payload.split(",", 1)[1]))) as image:
        score = reviewer._frame_score(image)
    return score is not None and np.isfinite(score) and score >= _SIMILARITY


def inspect(data, seconds, cuts=(), anchor=None, minimum=0., *, require_identity=False,
            closing_face=False, segment_photos=None):
    from .dance_temporal import inspect_video
    poses = []
    rgb = anchor_rgb(anchor)
    references = None
    if segment_photos is not None:
        decoded = {photo: anchor_rgb(photo) for photo in set(segment_photos)}
        references = [decoded[photo] for photo in segment_photos]
    with TemporaryDirectory() as root:
        path = Path(root, "take.mp4")
        path.write_bytes(data)
        report = inspect_video(path, cuts=cuts, expected_seconds=seconds,
                               min_active_fraction=minimum, reference_rgb=rgb, pose_sink=poses,
                               require_identity=require_identity, closing_face=closing_face,
                               segment_references=references)
    return report, poses


def check_take(data, sheet, index, anchor, driver):
    take = sheet["takes"][index]
    report, poses = inspect(data, take["end"] - take["start"], anchor=anchor,
                            require_identity=sheet.get("require_identity", False),
                            closing_face=sheet.get("closing_face", False) and index == len(sheet["takes"])-1)
    ref, track = driver
    match = match_motion(track, poses, take["start"], ref["fps"], ref["width"]/ref["height"],
                         output_fps=report["fps"], output_aspect=report["width"]/report["height"])
    report["motion_match"] = match
    check_footwork(report, poses, sheet, start=take["start"], end=take["end"], driver=driver)
    report["beat_alignment"] = beat_alignment(poses, report["fps"], 9/16, sheet["music"]["beats"],
                                               take["start"], take["end"])
    for shot in sheet["shots"]:
        if shot["power"] and take["start"] <= shot["start"] < take["end"]:
            if not motion.rotation_evidence(poses, 9/16):
                report["issues"].append({"code": "rotation_unconfirmed"})
    if match["coverage"] < .8 or match["degrees_p90"] > 45:
        report["issues"].append({"code": "reference_motion_mismatch"})
    if (abs(report["fps"] - FPS) > .001 or
            (report["width"], report["height"]) != tuple(sheet["size"])):
        report["issues"].append({"code": "native_format_mismatch"})
    report["passed"] = not report["issues"]
    return report


def reference_duration(video):
    """Bound and probe a phone recording before any driver preparation."""
    from .dance_intake import probe
    return probe(video)["duration"]


def prepare_reference(video, start, end):
    from .dance_intake import prepare
    return prepare(video, start, end-start)


def submit(sheet, index, anchor, video, driver, *, approved, reviewed):
    report, _ = driver
    if not (approved and reviewed and report["passed"] and anchor and video
            and report["digest"] == sha256(video).hexdigest()):
        raise ValueError("Approval and verified references are required.")
    take = sheet["takes"][index]
    if sheet.get("require_identity") and not photo_ready(anchor):
        raise ValueError("Choose a clear, single-person reference before rendering.")
    image = image_to_data_url(io.BytesIO(anchor), max_bytes=1_000_000)
    if not image:
        raise ValueError("Could not prepare identity reference.")
    # The short test already inspected the exact clipped, silent 9:16 driver.
    # Its digest is verified above. Avoid an extra generation of compression.
    if (report.get("prepared_window") and take["start"] == 0
            and report["fps"] == FPS and report["frames"] == round(take["end"]*FPS)
            and (report["width"], report["height"]) == (720, 1280)):
        clip = video
    else:
        with TemporaryDirectory() as root:
            path = Path(root, "driver.mp4")
            path.write_bytes(video)
            clip = motion.trim_reference(path, take["start"], take["end"], FPS)
    kwargs = dict(image=image, reference=clip, seed=secrets.randbits(48), fps=FPS, steps=10,
                  video_size=tuple(sheet["size"]), duration=take["end"]-take["start"],
                  motion_prompt=take["motion"])
    if modal_configured():
        _, function = modal_function("render_wan14", app_setting="SILVER_SCREEN_MODAL_APP")
        return function.spawn("dance", take["prompt"], kwargs).object_id
    return motion.DanceClient().create_prediction(take["prompt"], **kwargs)["id"]


def fetch(job, *, stats=None):
    client = ModalComfyUIClient() if modal_configured() else motion.DanceClient()
    prediction = (client.get_prediction(job, prefer_saved=True) if modal_configured()
                  else client.get_prediction(job))
    if prediction["status"] == "failed":
        raise ValueError("Render failed.")
    if prediction["status"] == "succeeded":
        if stats is not None:
            stats.update(prediction.get("render_stats") or {})
        return client.read_output(prediction)


def assemble(sheet, accepted, audio, anchor, full_hd, *, floor=None):
    """Join exact-frame accepted takes, then recheck the encoded delivery."""
    with TemporaryDirectory() as root:
        files = []
        for i in range(len(sheet["takes"])):
            data, qc = accepted[i]
            if not qc["passed"]:
                raise ValueError("Replace rejected footage before assembly.")
            Path(root, f"{i}.mp4").write_bytes(data)
            files.append(f"file '{i}.mp4'")
        Path(root, "cuts.txt").write_text("\n".join(files))
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-f", "concat",
                        "-safe", "1", "-i", "cuts.txt", "-map", "0:v:0", "-an", "-c:v", "copy",
                        "joined.mp4"], cwd=root, check=True, timeout=90)
        data, info = music.deliver_video(Path(root, "joined.mp4").read_bytes(), audio,
                                         sheet["duration"], full_hd=full_hd)
    cuts = [s["start"] for s in sheet["takes"][1:]]
    photos = [photo_for_take(take, anchor, floor) for take in sheet["takes"]] if floor else None
    report, poses = inspect(data, sheet["duration"], cuts, anchor, .85, segment_photos=photos,
                        require_identity=sheet.get("require_identity", False),
                        closing_face=sheet.get("closing_face", False))
    if sheet.get("shots"):
        check_footwork(report, poses, sheet)
    return data, info, report


def slow_motion(data):
    """Review all actual frames at quarter speed without interpolation."""
    with TemporaryDirectory() as root:
        Path(root, "input.mp4").write_bytes(data)
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-protocol_whitelist",
                        "file", "-f", "mov", "-i", "input.mp4", "-map", "0:v:0", "-an",
                        "-vf", "scale=432:-2", "-fps_mode", "passthrough",
                        # Stretch packet duration too, including the last frame on FFmpeg 7.
                        "-bsf:v", "setts=pts=PTS*4:dts=DTS*4:duration=DURATION*4",
                        "-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart", "review.mp4"], cwd=root, check=True, timeout=120)
        return Path(root, "review.mp4").read_bytes()


def inspect_driver(data, sheet):
    report, poses = inspect(data, sheet["duration"], minimum=sheet.get("minimum_activity", .85))
    check_footwork(report, poses, sheet)
    report["digest"] = sha256(data).hexdigest()
    report["beat_alignment"] = beat_alignment(poses, report["fps"], report["width"]/report["height"],
                                               sheet["music"]["beats"], 0, sheet["duration"])
    if report["fps"] < FPS - .05:
        report["passed"] = False
        report["issues"].append({"code": "reference_below_24_fps"})
    for shot in sheet["shots"]:
        if shot["power"]:
            start, end = shot["start"], shot["end"]
            section = poses[round(start*report["fps"]):round(end*report["fps"])]
            if not motion.rotation_evidence(section, report["width"]/report["height"]):
                report["issues"].append(dict(code="rotation_unconfirmed", start=start, end=end))
                report["passed"] = False
    return report, poses


def beat_alignment(track, fps, aspect, beats, start, end):
    """Diagnostic only. Estimate whether changes in joint velocity land on beats.

    Subtract pelvic drift. A change of direction is often a hit, but a smooth
    power move or a syncopation can be musical without matching this detector.
    """
    hits = []
    previous, velocity = {}, {}
    for i, frame in enumerate(track):
        visible = {name: np.array([x*aspect, y]) for name, (x,y,_,v) in frame.items() if v >= .55}
        if "left_hip" not in visible or "right_hip" not in visible:
            previous, velocity = {}, {}
            continue
        pelvis = (visible["left_hip"] + visible["right_hip"]) / 2
        joints = {name: point-pelvis for name, point in visible.items()
                  if name.endswith(("_wrist", "_ankle", "_shoulder", "_knee"))}
        speed = {k: (joints[k]-previous[k])*fps for k in previous.keys() & joints.keys()}
        accel = [np.linalg.norm(speed[k]-velocity[k]) for k in speed.keys() & velocity.keys()]
        if len(accel) >= 4:
            hits.append((start + (i-1)/fps, float(np.percentile(accel, 75))))
        previous, velocity = joints, speed
    if not hits:
        return []
    threshold = max(.05, float(np.percentile([value for _,value in hits], 70)))
    peaks = [t for i,(t,value) in enumerate(hits) if value >= threshold and
             value == max(v for _,v in hits[max(0,i-2):i+3])]
    results = []
    for beat in beats:
        if start <= beat < end:
            near = min(peaks, key=lambda t: abs(t-beat), default=None)
            delta = round(1000 * (near-beat)) if near is not None and abs(near-beat) <= .2 else None
            results.append(dict(beat=beat, nearest_hit_ms=delta))
    return results


def repair(data, replacement, first, stop, fps, anchor=None, *, require_identity=False, closing_face=False):
    """Replace a half-open interval and retain only a strictly better edit."""
    from .dance_temporal import replace_segment
    with TemporaryDirectory() as root:
        original, patch, output = (Path(root, n + ".mp4") for n in ("original", "patch", "edit"))
        original.write_bytes(data)
        patch.write_bytes(replacement)
        result = replace_segment(original, patch, first/fps, stop/fps, output,
                                 reference_rgb=anchor_rgb(anchor), min_active_fraction=.85,
                                 require_identity=require_identity, closing_face=closing_face)
        return (output.read_bytes() if result["saved"] else None), result
