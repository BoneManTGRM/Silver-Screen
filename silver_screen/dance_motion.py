"""Beat-aligned breaking shots and the private Wan 2.2 Animate motion path.

The timing sheet is a specification for the reference dancer. Condition the
model on the corresponding recorded movement, never on the text alone.
"""

from __future__ import annotations

import json
import math
import secrets
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

from .ai_video import VideoGenerationError
from .comfyui import ComfyUIClient, WAN_MOTION_NEGATIVE_PROMPT
from .voice_config import _ffmpeg_path

MOVES = {
    "Toprock": "Challenge the lens with an open palm. Bounce, cross right, reopen, cross left, counter-swing arms.",
    "Indian step": "Hop on the right, flick left forward, switch support and cross right diagonally. Rebound and mirror.",
    "Six-step": "From front support, thread the right under left, tuck left behind right, open into crab, wrap left over right, step right back, return left to front support. Repeat in time.",
    "Three-step": "From low front support cross one leg under, hop the rear foot around into crab and swing both feet back to front support.",
    "CC kick": "Pivot from a squat onto one palm and the opposite shoe, twist the hips, punch the free heel across, recoil and switch sides.",
    "Coffee grinder": "Stay low on one bent leg, sweep the straight leg in a full circle, transfer to both hands as the planted shoe hops over it.",
    "Kick-through": "Rotate on one palm and the opposite forefoot. Thread the free leg under the hips, drive the heel out, retract and reverse.",
    "Backspin": "From a seated sweep roll onto the upper back. Scissor wide for torque, then draw knees in for a faster spin.",
    "Windmill": "Launch from a tucked elbow support. Scissor the straddle up, roll across shoulders and upper back, lift the hips and replant for the next revolution.",
    "Flare": "Swing a wide straddle around raised hips, shift onto alternate palms to clear each passing leg, keep both heels off the floor.",
    "Baby freeze": "Plant both palms, brace one elbow against the hip and support the opposite bent knee. Shift onto the tripod, stack the knees and catch the shape.",
    "Chair freeze": "Brace the elbow behind the hip, plant the palm and one shoe, rotate chest upward into a low chair with the free knee bent.",
    "Elbow freeze": "Set a forearm and opposite palm, stack the shoulder over the elbow, lift hips and split the legs in balance.",
    "Handstand freeze": "Press through spread palms, lift shoulders away from the floor, stack the pelvis and arrest a controlled split overhead.",
}
POWER = {"Backspin", "Windmill", "Flare"}
STANDING = {"Toprock", "Indian step"}
FOOTWORK = {"Six-step", "Three-step", "CC kick", "Coffee grinder", "Kick-through"}
# Active time includes the catch into the freeze. Verify activity on footage.
_TARGET = [
    ("Toprock", 2), ("Six-step", 5), ("Coffee grinder", 6.5),
    ("Kick-through", 8), ("Windmill", 12), ("Baby freeze", 14), ("Baby freeze", 15),
]


def _transition(previous: str, move: str) -> str:
    if not previous or previous == move:
        return ""
    if previous in STANDING and move not in STANDING:
        return "Drop through bent knees, catch the floor on open palms."
    if move in STANDING and previous not in STANDING:
        return "Collect both feet under the hips and rebound to standing."
    if previous in POWER:
        return "Open the leg arc to brake, catch the floor and redirect the remaining rotation."
    if move in POWER:
        return "Load the supporting arm and carry the leg sweep into rotation."
    if previous.endswith("freeze"):
        return "Release the tuck, return one shoe to the floor and transfer weight."
    return "Carry the previous weight shift through the next downbeat."


def choreography(duration=15, moves=None, beats=None):
    """Create contiguous shots of <=5 s, snapping internal cuts to nearby beats."""
    if not math.isfinite(duration) or not 1 <= duration <= 120:
        raise ValueError("Choose a duration between 1 and 120 seconds.")
    if moves is None:
        timeline = [(move, end * duration / 15) for move, end in _TARGET]
    else:
        if not moves or any(move not in MOVES for move in moves):
            raise ValueError("Choose at least one known breaking move.")
        timeline = [(move, duration * i / len(moves)) for i, move in enumerate(moves, 1)]
    if any(end - start < 0.45 for start, (_, end) in zip([0] + [t for _, t in timeline], timeline)):
        raise ValueError("Allow more time for these moves.")
    grid = sorted(t for t in (beats if beats is not None else []) if 0 < t < duration)
    shots = []
    previous = ""
    start = 0.0
    for index, (move, target) in enumerate(timeline):
        end = target
        if index < len(timeline) - 1:
            radius = min(0.26, (target - start) / 4, (timeline[index + 1][1] - target) / 4)
            candidates = [t for t in grid if abs(t - target) <= radius]
            end = min(candidates, key=lambda t: abs(t - target), default=target)
        hold = move.endswith("freeze") and previous == move
        direction = MOVES[move] if not hold else "Keep every contact fixed. Look into the lens, exhale and let the chosen expression develop."
        transition = _transition(previous, move)
        parts = math.ceil((end - start) / 5)
        base = start
        for part in range(1, parts + 1):
            cut = base + (end - base) * part / parts if part < parts else end
            counts = [round(t - start, 3) for t in grid if start <= t < cut]
            shots.append({
                "start": start, "end": cut, "move": move, "beats": counts,
                "direction": f"{transition} {direction}".strip() if part == 1 else direction,
                "active": not hold, "power": move in POWER,
            })
            start = cut
        previous = move
    return shots


def _frame_count(duration: float, fps: int) -> int:
    if fps not in (16, 24) or not 0.25 <= duration <= 5.000001:
        raise ValueError("Choose a 0.25–5 second shot at 16 or 24 fps.")
    return round(duration * fps)


def trim_reference(path, start, end, fps=24) -> bytes:
    """Decode only a local movie, letterbox the complete dancer and strip audio.

    The fps filter samples source frames, never synthesizing intermediate poses.
    Reject truncated sources before making a network request.
    """
    frames = _frame_count(end - start, fps)
    source = Path(path)
    ffmpeg = _ffmpeg_path()
    if start < 0 or not source.is_file() or not ffmpeg:
        raise ValueError("Provide a local reference and install FFmpeg.")
    with TemporaryDirectory(prefix="driver-") as directory:
        destination = Path(directory, "reference.mp4")
        filters = (f"fps={fps},scale=720:1280:force_original_aspect_ratio=decrease:"
                   "force_divisible_by=2,pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1")
        cmd = [
            ffmpeg, "-nostdin", "-loglevel", "error", "-protocol_whitelist", "file",
            "-f", "mov", "-ss", str(start), "-i", str(source.resolve()),
            "-map", "0:v:0", "-an", "-map_metadata", "-1", "-map_chapters", "-1",
            "-filter_threads", "2", "-vf", filters, "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast", "-crf", "15",
            "-pix_fmt", "yuv420p", "-threads", "2", "-progress", "pipe:1", str(destination),
        ]
        try:
            result = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=90)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("Could not decode the MP4 or MOV reference.") from exc
        if f"frame={frames}" not in result.stdout.splitlines():
            raise ValueError("The reference ended before this shot was complete.")
        return destination.read_bytes()


# Comfy-Org/workflow_templates, templates/video_wan_animate2_distilled.json.
# Use the native Animate 2 RGB branch, not the older DWPose image branch.
_MODELS = {
    "UNETLoader": ("unet_name", "wan_animate_2_distill_int8_convrot.safetensors"),
    "CLIPLoader": ("clip_name", "umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
    "VAELoader": ("vae_name", "Wan2_1_VAE_bf16.safetensors"),
    "CLIPVisionLoader": ("clip_name", "clip_vision_h.safetensors"),
}
SIZES = ((432, 768), (576, 1024), (720, 1280))


def _graph(prompt, motion_prompt, seed, video_size, frames, fps, image, reference):
    def node(kind, **inputs):
        if kind in _MODELS:
            key, name = _MODELS[kind]
            inputs[key] = name
        return {"class_type": kind, "inputs": inputs}

    # Wan encodes 4n+1 frames. It pads the driver internally with its last
    # frame. Drop those extra frames before encoding, not after soundtrack sync.
    length = 4 * math.ceil((frames - 1) / 4) + 1
    return {
        "1": node("UNETLoader", weight_dtype="default"),
        "2": node("CLIPLoader", type="wan", device="default"),
        "3": node("VAELoader"),
        "4": node("CLIPVisionLoader"),
        "5": node("CLIPTextEncode", clip=["2", 0], text=prompt),
        "6": node("CLIPTextEncode", clip=["2", 0], text=WAN_MOTION_NEGATIVE_PROMPT),
        "7": node("CLIPTextEncode", clip=["2", 0], text=motion_prompt),
        "8": node("LoadImage", image=image),
        "9": node("LoadVideo", file=reference),
        "10": node("GetVideoComponents", video=["9", 0]),
        "11": node("ImageFromBatch", image=["10", 0], batch_index=0, length=1),
        "12": node("CLIPVisionEncode", clip_vision=["4", 0], image=["8", 0], crop="none"),
        "13": node("CLIPVisionEncode", clip_vision=["4", 0], image=["11", 0], crop="none"),
        "14": node(
            "WanAnimate2ToVideo", positive=["5", 0], negative=["6", 0], vae=["3", 0],
            reference_image=["8", 0], pose_video=["10", 0], positive_pose=["7", 0],
            clip_vision_output=["12", 0], clip_vision_output_pose=["13", 0],
            width=video_size[0], height=video_size[1], length=length, batch_size=1,
            video_frame_offset=0, pose_strength=1.0, pose_start_percent=0.0,
            pose_end_percent=1.0, reference_image_strength=1.0,
        ),
        "15": node("ModelSamplingSD3", model=["1", 0], shift=5.0),
        "16": node(
            "KSampler", model=["15", 0], positive=["14", 0], negative=["14", 1],
            latent_image=["14", 2], seed=seed, steps=10, cfg=1.0, sampler_name="lcm",
            scheduler="simple", denoise=1.0,
        ),
        "17": node("TrimVideoLatent", samples=["16", 0], trim_amount=["14", 3]),
        "18": node("VAEDecode", samples=["17", 0], vae=["3", 0]),
        "19": node("ImageFromBatch", image=["18", 0], batch_index=0, length=frames),
        "20": node("CreateVideo", images=["19", 0], fps=fps),
        "21": node("SaveVideo", video=["20", 0], filename_prefix="SilverScreen/Dance",
                   format="mp4", **{"format.codec": "h264", "format.codec.encoding": "re-encode",
                                    "format.codec.encoding.crf": 16.0}),
    }


class DanceClient(ComfyUIClient):
    """Direct private renderer. Do not fall back to text or image-only Wan."""

    model = "wan/animate-2-14b-distilled"

    def __init__(self, *, kind="video"):
        super().__init__(kind=kind)
        url = urlsplit(self.base_url)
        if url.hostname not in {"127.0.0.1", "::1", "localhost"} and not (url.scheme == "https" and self.token):
            raise VideoGenerationError("Use loopback or authenticated HTTPS for private dance renders.")
        self.supports_reference = True

    def preflight(self):
        """Check the native node and weights before uploading either input."""
        if "WanAnimate2ToVideo" not in self._json("/object_info/WanAnimate2ToVideo"):
            raise VideoGenerationError("This renderer lacks WanAnimate2ToVideo.")
        self._check_loaders(_MODELS.items())

    def _check_loaders(self, loaders):
        for loader, (key, name) in loaders:
            schema = self._json(f"/object_info/{loader}")
            try:
                options = schema[loader]["input"]["required"][key]
                files = options[0] if isinstance(options[0], list) else options[1]["options"]
                if name not in files:
                    raise ValueError
            except (IndexError, KeyError, TypeError, ValueError) as exc:
                raise VideoGenerationError(f"Renderer missing {name}.") from exc

    def _upload_driver(self, data, *, audio=False):
        boundary = secrets.token_hex(24)
        extension, mime = ("wav", "audio/wav") if audio else ("mp4", "video/mp4")
        filename = f"{uuid4().hex}.{extension}"
        prefix = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="{filename}"\r\n'
            f"Content-Type: {mime}\r\n\r\n"
        ).encode()
        body = prefix + data + f"\r\n--{boundary}--\r\n".encode()
        response = self._request("/upload/image", body, content_type=f"multipart/form-data; boundary={boundary}")
        try:
            result = json.loads(response)
            if result["name"] != filename or result.get("subfolder"):
                raise ValueError
        except (ValueError, TypeError, KeyError) as exc:
            raise VideoGenerationError("ComfyUI did not acknowledge the motion reference.") from exc
        return filename

    def create_prediction(
        self, prompt, *, seed, image, reference, duration, video_size=(720, 1280),
        fps=24, steps=10, motion_prompt="An adult breaker performing the recorded choreography.",
    ):
        frames = _frame_count(duration, fps)
        if self.kind != "video" or tuple(video_size) not in SIZES or steps != 10:
            raise VideoGenerationError("Choose a supported vertical Animate 2 preset.")
        if not prompt.strip() or not image or not motion_prompt.strip():
            raise VideoGenerationError("Provide the character, appearance and motion.")
        if not isinstance(reference, bytes) or reference[4:8] != b"ftyp" or len(reference) > 64 * 1024**2:
            raise VideoGenerationError("Provide a trimmed MP4 motion reference up to 64 MiB.")
        self.preflight()
        video_name = self._upload_driver(reference)
        workflow = _graph(prompt, motion_prompt, seed, video_size, frames, fps, self._upload_image(image), video_name)
        prediction_id = self._json("/prompt", {"prompt": workflow}).get("prompt_id")
        if not isinstance(prediction_id, str) or not prediction_id:
            raise VideoGenerationError("ComfyUI did not accept the dance workflow.")
        return {"id": prediction_id, "status": "starting", "model": self.model}


def footwork_evidence(points: list[dict], aspect: float) -> dict:
    """Screen for hand support near shoe level and moving feet in the same frames.

    Assumes a roughly level camera. Measure the ankles relative to the hips
    so a camera pan or upper-body gesture alone cannot qualify. This is a
    projected movement check, not recognition of a complete six-step.
    """
    import numpy as np

    low = []
    tracked = 0
    legs = 0
    sides = ("left_", "right_")
    for frame in points:
        visible = {k: complex(x*aspect, y) for k, (x, y, _, v) in frame.items()
                   if v >= .5 and math.isfinite(x) and math.isfinite(y)}
        # The paired comparison needs at least three usable leg directions.
        # Fail early if even a perfect transfer couldn't reach its minimum.
        segments = sum(s+a in visible and s+b in visible and abs(visible[s+a]-visible[s+b]) > .015
                       for s in sides for a, b in (("hip", "knee"), ("knee", "ankle")))
        legs += int(segments >= 3)
        if not all(s + part in visible for s in sides for part in ("hip", "ankle", "shoulder")):
            continue
        wrists = [visible[s+"wrist"].imag for s in sides if s+"wrist" in visible]
        if not wrists:
            continue
        # Scale by this performer's projected torso, not inferred adult height.
        scale = sum(abs(visible[s+"shoulder"] - visible[s+"hip"]) for s in sides) / 2
        if scale < .035:
            continue
        tracked += 1
        pelvis = (visible["left_hip"] + visible["right_hip"]) / 2
        ankles = [visible[s+"ankle"] for s in sides]
        floor = max(a.imag for a in ankles)
        if floor - max(wrists) <= .5*scale and floor - pelvis.imag <= 1.3*scale:
            low.append((scale, *(a - pelvis for a in ankles)))
    travel = 0.
    if len(low) >= 4:
        # Use the middle 80% of samples to discount isolated tracker jumps.
        scale, left, right = zip(*low)
        xy = np.asarray([left, right])
        spans = [np.diff(np.percentile(axis, [10, 90], axis=1), axis=0)[0]
                 for axis in (xy.real, xy.imag)]
        travel = float(np.max(np.hypot(*spans)) / np.median(scale))
    supported = len(low) >= max(4, math.ceil(.25 * len(points)))
    coverage = legs / max(1, len(points))
    return dict(frames=len(points), tracked_frames=tracked, supported_frames=len(low),
                ankle_travel=round(travel, 3), visible_leg_fraction=coverage,
                confirmed=supported and travel >= .35 and coverage >= .7)


def rotation_evidence(points: list[dict], aspect: float) -> bool:
    """Screen for a floor-level revolution, not a specific named move.

    MediaPipe depth is relative to the hip midpoint in image-width units.
    Track the horizontal plane in those units, accepting a near-full winding
    only when two axes agree. Reject tracking gaps, sudden swaps, oscillatory
    kicks, standing turns and a lone circling foot. Assumes a level camera.
    """
    if len(points) < 10 or not math.isfinite(aspect) or aspect <= 0:
        return False
    tracks = [[] for _ in range(4)]
    floor = []
    joints = ("left_hip", "right_hip", "left_shoulder", "right_shoulder", "left_ankle", "right_ankle")
    for pose in points:
        samples = [pose.get(name) for name in joints]
        if any(not p or p[3] < .5 or not all(map(math.isfinite, p)) for p in samples):
            floor.append(False)
            for track in tracks:
                track.append(None)
            continue
        lh, rh, ls, rs, la, ra = [complex(p[0], p[2]) * aspect for p in samples]
        pelvis = (lh + rh) * .5
        y = [p[1] for p in samples]
        # Low torso or an elevated foot. A vertical spin on two shoes fails.
        hip_y, shoulder_y = sum(y[:2]) / 2, sum(y[2:4]) / 2
        torso = abs((ls + rs) * .5 - pelvis)
        floor.append(hip_y - shoulder_y < torso or min(y[4:]) <= hip_y)
        for track, axis in zip(tracks, (lh - rh, ls - rs, la - pelvis, ra - pelvis)):
            track.append(math.atan2(axis.imag, axis.real) if abs(axis) >= .025 else None)

    # Require agreement over a common interval. Restart after any dropped
    # sample or >75°/frame discontinuity rather than integrating through it.
    for pair in ((0, 1), (2, 3)):
        run = 0
        grounded = 0
        totals = [0., 0.]
        travel = [0., 0.]
        for i in range(1, len(points)):
            steps = []
            for j in pair:
                a, b = tracks[j][i-1:i+1]
                if a is not None and b is not None:
                    steps.append(math.remainder(b - a, 2 * math.pi))
            if len(steps) < 2 or max(map(abs, steps)) > math.radians(75):
                run = grounded = 0
                totals, travel = [0., 0.], [0., 0.]
                continue
            run += 1
            grounded += int(floor[i])
            for k, step in enumerate(steps):
                totals[k] += step
                travel[k] += abs(step)
            if (run >= 9 and grounded >= run * .6 and totals[0] * totals[1] > 0
                    and all(abs(t) >= max(math.radians(340), d * .65) for t, d in zip(totals, travel))):
                return True
    return False
