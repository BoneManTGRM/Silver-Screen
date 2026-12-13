"""Resumable long-form AI video generation with TGRM repair loops.

Replicate produces short model clips. Silver-Screen turns those clips into a
persistent film production: plan, generate, detect, minimally repair, verify,
checkpoint, reinforce successful repairs, and continue until the runtime target
or an explicit budget gate is reached.
"""

from __future__ import annotations

import base64
import io
import json
import mimetypes
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from typing import Any, Callable

from .runtime import atomic_write_text, utc_now
from .video_runtime import (
    VideoProductionConfig,
    budget_stop_reason,
    choose_tgrm_repair,
    create_video_queue,
    detect_video_fractures,
    extend_video_queue,
    is_provider_prompt_rejection,
    load_video_queue,
    normalize_video_config,
    queue_paths,
    record_video_event,
    reinforce_video_scar,
    save_video_queue,
    update_video_metrics,
)

DEFAULT_MODEL = "google/veo-3.1-fast"
TERMINAL_STATUSES = {"succeeded", "failed", "canceled"}
ProgressCallback = Callable[[int, int, str], None]
QueueUpdateCallback = Callable[[dict[str, Any]], None]


class VideoGenerationError(RuntimeError):
    """Raised when a requested AI video cannot be generated or verified."""


class PredictionPending(VideoGenerationError):
    """An existing prediction has no confirmed terminal result."""


class ReplicateVideoClient:
    """Small official-model HTTP client with resumable prediction polling."""

    def __init__(
        self,
        token: str | None = None,
        model: str | None = None,
        *,
        timeout_seconds: int = 1200,
        poll_seconds: float = 3.0,
    ) -> None:
        self.token = (token or os.getenv("REPLICATE_API_TOKEN") or "").strip()
        self.model = (
            model or os.getenv("SILVER_SCREEN_VIDEO_MODEL") or DEFAULT_MODEL
        ).strip()
        self.timeout_seconds = max(60, int(timeout_seconds))
        self.poll_seconds = max(0.25, float(poll_seconds))
        if not self.token:
            raise VideoGenerationError(
                "REPLICATE_API_TOKEN is not configured. Add it to deployment secrets "
                "before requesting AI video."
            )
        if "/" not in self.model:
            raise VideoGenerationError(
                "SILVER_SCREEN_VIDEO_MODEL must use owner/model format"
            )

    @property
    def headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _request_json(
        self,
        method: str,
        url: str,
        payload: dict[str, Any] | None = None,
        *,
        prefer_wait: bool = False,
    ) -> dict[str, Any]:
        headers = dict(self.headers)
        if prefer_wait:
            headers["Prefer"] = "wait=60"
        cancel_after = os.getenv("SILVER_SCREEN_VIDEO_CANCEL_AFTER", "20m").strip()
        if method == "POST" and cancel_after:
            headers["Cancel-After"] = cancel_after
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            url, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=75) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise VideoGenerationError(
                f"Replicate returned HTTP {exc.code}: {detail[:1200]}"
            ) from exc
        except urllib.error.URLError as exc:
            raise VideoGenerationError(
                f"Could not reach Replicate: {exc.reason}"
            ) from exc
        try:
            result = json.loads(body)
        except json.JSONDecodeError as exc:
            raise VideoGenerationError("Replicate returned invalid JSON") from exc
        if not isinstance(result, dict):
            raise VideoGenerationError("Replicate returned an unexpected response")
        return result

    def create_prediction(
        self,
        prompt: str,
        *,
        seed: int,
        duration: int = 8,
        image: str | None = None,
        generate_audio: bool | None = None,
    ) -> dict[str, Any]:
        owner, name = self.model.split("/", 1)
        endpoint = (
            f"https://api.replicate.com/v1/models/{owner}/{name}/predictions"
        )
        inputs: dict[str, Any] = {
            "prompt": prompt,
            "duration": max(4, min(8, int(duration))),
            "resolution": os.getenv(
                "SILVER_SCREEN_VIDEO_RESOLUTION", "720p"
            ),
            "aspect_ratio": os.getenv(
                "SILVER_SCREEN_VIDEO_ASPECT_RATIO", "16:9"
            ),
            "generate_audio": (
                os.getenv("SILVER_SCREEN_VIDEO_AUDIO", "1") != "0"
                if generate_audio is None
                else bool(generate_audio)
            ),
            "seed": int(seed) & 0x7FFFFFFF,
            "negative_prompt": (
                "text overlays, subtitles, logos, watermarks, malformed hands, "
                "duplicate people, flicker, abrupt identity changes, identity drift, "
                "wardrobe drift, low detail"
            ),
        }
        if image:
            inputs["image"] = image
        return self._request_json(
            "POST", endpoint, {"input": inputs}, prefer_wait=True
        )

    def get_prediction(
        self, prediction_id: str, prediction_url: str | None = None
    ) -> dict[str, Any]:
        url = (
            prediction_url
            or f"https://api.replicate.com/v1/predictions/{prediction_id}"
        )
        return self._request_json("GET", url)

    def wait(
        self,
        prediction: dict[str, Any],
        *,
        on_update: QueueUpdateCallback | None = None,
    ) -> dict[str, Any]:
        started = time.monotonic()
        current = prediction
        if on_update:
            on_update(current)
        while str(current.get("status")) not in TERMINAL_STATUSES:
            if time.monotonic() - started > self.timeout_seconds:
                raise PredictionPending(
                    f"Prediction {current.get('id', '?')} is still running. Check this saved job again."
                )
            prediction_id = str(current.get("id") or "")
            get_url = str((current.get("urls") or {}).get("get") or "")
            if not prediction_id:
                raise VideoGenerationError(
                    "Prediction did not include a persistent ID"
                )
            time.sleep(self.poll_seconds)
            current = self.get_prediction(prediction_id, get_url or None)
            if on_update:
                on_update(current)
        status = str(current.get("status"))
        if status != "succeeded":
            raise VideoGenerationError(
                f"Prediction {current.get('id', '?')} ended as {status}: "
                f"{current.get('error') or 'no provider detail'}"
            )
        return current

    def download_output(
        self, prediction: dict[str, Any], destination: Path
    ) -> Path:
        output = prediction.get("output")
        if isinstance(output, list):
            output = next(
                (item for item in output if isinstance(item, str)), None
            )
        if isinstance(output, dict):
            output = output.get("url") or output.get("video")
        if not isinstance(output, str) or not output.startswith("https://"):
            raise VideoGenerationError(
                "Prediction succeeded but did not return a downloadable video URL"
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        requests = [
            urllib.request.Request(
                output,
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Accept": "video/mp4,*/*",
                },
            ),
            urllib.request.Request(output, headers={"Accept": "video/mp4,*/*"}),
        ]
        last_error: Exception | None = None
        for request in requests:
            try:
                with urllib.request.urlopen(
                    request, timeout=240
                ) as response, destination.open("wb") as handle:
                    shutil.copyfileobj(response, handle)
                verify_mp4(destination)
                return destination
            except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
                last_error = exc
                destination.unlink(missing_ok=True)
        raise VideoGenerationError(
            f"Could not download generated video: {last_error}"
        )


def _ffmpeg_path() -> str | None:
    path = shutil.which("ffmpeg")
    if path:
        return path
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _ffprobe_path() -> str | None:
    path = shutil.which("ffprobe")
    if path:
        return path
    ffmpeg = _ffmpeg_path()
    if ffmpeg:
        sibling = str(Path(ffmpeg).with_name("ffprobe"))
        if Path(sibling).exists():
            return sibling
    return None


def verify_mp4(
    path: Path, *, expected_duration: float | None = None
) -> dict[str, Any]:
    """Verify the MP4 container and return available media metadata."""

    if not path.exists() or path.stat().st_size < 16_384:
        raise VideoGenerationError(
            f"Generated video is missing or too small: {path}"
        )
    with path.open("rb") as handle:
        head = handle.read(128)
    if b"ftyp" not in head:
        raise VideoGenerationError(
            f"Generated artifact is not a valid MP4 container: {path}"
        )
    metadata: dict[str, Any] = {
        "bytes": path.stat().st_size,
        "durationSeconds": None,
        "videoDurationSeconds": None,
        "width": None,
        "height": None,
        "frameRate": None,
    }
    ffprobe = _ffprobe_path()
    if not ffprobe:
        return metadata
    command = [
        ffprobe,
        "-v",
        "error",
        "-select_streams",
        "V:0",
        "-show_entries",
        "format=duration:stream=codec_type,duration,width,height,avg_frame_rate",
        "-of",
        "json",
        str(path),
    ]
    completed = subprocess.run(
        command, capture_output=True, text=True, timeout=30
    )
    if completed.returncode != 0:
        return metadata
    try:
        payload = json.loads(completed.stdout)
        duration = float((payload.get("format") or {}).get("duration") or 0)
        video_stream = next(
            (
                stream
                for stream in payload.get("streams") or []
                if stream.get("codec_type") == "video"
            ),
            {},
        )
    except (ValueError, TypeError, json.JSONDecodeError):
        return metadata
    if duration <= 0:
        raise VideoGenerationError(f"FFprobe found no usable duration: {path}")
    if expected_duration and duration < max(1.0, expected_duration * 0.5):
        raise VideoGenerationError(
            f"Generated clip is too short ({duration:.2f}s; expected about "
            f"{expected_duration:.2f}s)"
        )
    try:
        frame_rate = float(Fraction(video_stream.get("avg_frame_rate", "0"))) or None
    except (TypeError, ValueError, ZeroDivisionError):
        frame_rate = None
    try:
        video_duration = float(video_stream.get("duration") or 0) or None
    except (TypeError, ValueError):
        video_duration = None
    metadata.update(
        {
            "durationSeconds": round(duration, 3),
            "videoDurationSeconds": video_duration,
            "width": video_stream.get("width"),
            "height": video_stream.get("height"),
            "frameRate": frame_rate,
        }
    )
    return metadata


def _compress_image_bytes(
    image_bytes: bytes, *, max_bytes: int = 245_000
) -> bytes:
    try:
        from PIL import Image, ImageOps
    except Exception:
        return image_bytes
    with Image.open(io.BytesIO(image_bytes)) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((1280, 1280))
        qualities = (84, 74, 64, 54, 44, 34)
        if max_bytes > 256_000:
            qualities = (92, *qualities)
        for quality in qualities:
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=quality, optimize=True)
            data = buffer.getvalue()
            if len(data) <= max_bytes:
                return data
    return data


def image_to_data_url(image: Any, *, max_bytes: int = 256_000) -> str | None:
    """Encode a small authorized image as a Replicate-compatible data URL."""

    if image is None:
        return None
    try:
        if isinstance(image, (str, os.PathLike)):
            path = Path(image)
            data = path.read_bytes()
            mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
        elif hasattr(image, "read"):
            data = image.read()
            if hasattr(image, "seek"):
                image.seek(0)
            mime = getattr(image, "type", None) or "image/jpeg"
        else:
            return None
        data = _compress_image_bytes(data, max_bytes=max_bytes)
        if len(data) > max_bytes:
            return None
        if data.startswith(b"\xff\xd8\xff") or mime not in {"image/jpeg", "image/png", "image/webp"}:
            mime = "image/jpeg"
        return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    except Exception:
        return None


def extract_last_frame_data_url(
    clip: Path, destination: Path
) -> tuple[str | None, Path | None]:
    """Extract and persist the accepted clip's final frame for continuity."""

    ffmpeg = _ffmpeg_path()
    if not ffmpeg:
        return None, None
    destination.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg,
        "-y",
        "-sseof",
        "-0.15",
        "-i",
        str(clip),
        "-frames:v",
        "1",
        "-vf",
        "scale='min(1280,iw)':-2",
        "-q:v",
        "4",
        str(destination),
    ]
    completed = subprocess.run(
        command, capture_output=True, text=True, timeout=60
    )
    if completed.returncode != 0 or not destination.exists():
        destination.unlink(missing_ok=True)
        return None, None
    data = _compress_image_bytes(destination.read_bytes())
    destination.write_bytes(data)
    if len(data) > 256_000:
        return None, destination
    return (
        f"data:image/jpeg;base64,{base64.b64encode(data).decode('ascii')}",
        destination,
    )


def _scene_by_number(
    state: dict[str, Any], scene_number: int
) -> dict[str, Any]:
    for scene in state.get("scenes") or []:
        if (
            isinstance(scene, dict)
            and int(scene.get("number", -1) or -1) == scene_number
        ):
            return scene
    scenes = [scene for scene in state.get("scenes") or [] if isinstance(scene, dict)]
    if not scenes:
        raise VideoGenerationError("Film state contains no scenes")
    return scenes[min(len(scenes) - 1, max(0, scene_number - 1))]


def scene_prompt(
    state: dict[str, Any],
    scene: dict[str, Any],
    shot: dict[str, Any] | None = None,
    repair: dict[str, Any] | None = None,
) -> str:
    characters = {
        str(character.get("id")): character
        for character in state.get("characters") or []
        if isinstance(character, dict)
    }
    cast_details = []
    for character_id in scene.get("characters") or []:
        character = characters.get(str(character_id), {})
        name = str(character.get("name") or "").strip()
        if name:
            description = str(character.get("description") or "").strip()
            cast_details.append(
                f"{name}{f', {description}' if description else ''}"
            )
    bible = state.get("storyBible") or {}
    segment = int((shot or {}).get("segment", 1) or 1)
    total_scene_segments = sum(
        1
        for candidate in (state.get("_videoShots") or [])
        if int((candidate.get("sourceScene") or {}).get("number", -1))
        == int(scene.get("number", -2))
    )
    repair_suffix = str((repair or {}).get("promptSuffix") or "")
    continuity = (
        "Begin from the supplied previous-frame image and preserve the exact "
        "character identity, wardrobe, lighting direction, camera axis, and physical "
        "action. Continue motion naturally without resetting the scene."
        if (shot or {}).get("continuityUsed")
        else "Establish a stable visual identity that can continue into later shots."
    )
    prompt = " ".join(
        part
        for part in [
            "Cinematic live-action film footage, coherent physical motion, realistic lighting.",
            f"Genre: {state.get('genre', 'drama')}; tone: {state.get('tone', 'cinematic')}.",
            f"Setting: {scene.get('slugline', '')}.",
            f"Characters: {'; '.join(cast_details)}." if cast_details else "",
            f"Scene segment {segment}"
            + (f" of {total_scene_segments}" if total_scene_segments else "")
            + ".",
            str(scene.get("action") or scene.get("summary") or ""),
            f"Conflict: {scene.get('conflict', '')}.",
            f"Turn: {scene.get('turn', '')}." if scene.get("turn") else "",
            f"Visual motif: {bible.get('motif', '')}." if bible.get("motif") else "",
            continuity,
            repair_suffix,
            "One continuous cinematic shot. No titles, captions, logos, or watermark.",
        ]
        if part
    )
    return prompt[:3500]


def _escape_concat_path(path: Path) -> str:
    return path.resolve().as_posix().replace("'", "'\\''")


def assemble_clips(clips: list[Path], destination: Path) -> Path:
    """Re-encode clips into one stable MP4."""

    if not clips:
        raise VideoGenerationError("No generated clips were available for assembly")
    for clip in clips:
        verify_mp4(clip)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if len(clips) == 1:
        shutil.copy2(clips[0], destination)
        verify_mp4(destination)
        return destination
    ffmpeg = _ffmpeg_path()
    if not ffmpeg:
        raise VideoGenerationError(
            "FFmpeg is required to assemble multiple generated scenes"
        )
    list_file = destination.parent / f".{destination.stem}-concat.txt"
    list_file.write_text(
        "\n".join(f"file '{_escape_concat_path(clip)}'" for clip in clips),
        encoding="utf-8",
    )
    command = [
        ffmpeg,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-movflags",
        "+faststart",
        str(destination),
    ]
    completed = subprocess.run(
        command, capture_output=True, text=True, timeout=1800
    )
    list_file.unlink(missing_ok=True)
    if completed.returncode != 0:
        raise VideoGenerationError(
            f"FFmpeg assembly failed: {completed.stderr[-1800:]}"
        )
    verify_mp4(destination)
    return destination


def _shot_path(root: Path, shot: dict[str, Any]) -> Path | None:
    value = shot.get("path")
    if not value:
        return None
    path = Path(str(value))
    return path if path.is_absolute() else (root / path).resolve()


def _store_relative(root: Path, path: Path) -> str:
    resolved = path.resolve()
    if root.resolve() not in resolved.parents:
        raise VideoGenerationError("Video artifact escaped the production directory")
    return resolved.relative_to(root.resolve()).as_posix()


def _verified_shots(queue: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(
        [
            shot
            for shot in queue.get("shots") or []
            if isinstance(shot, dict) and shot.get("status") == "verified"
        ],
        key=lambda shot: int(shot.get("order", 0) or 0),
    )


def assemble_verified_production(
    queue: dict[str, Any], root: Path, *, complete: bool
) -> dict[str, Any]:
    """Assemble verified clips chapter-first so large productions stay manageable."""

    shots = _verified_shots(queue)
    if not shots:
        return {}
    chapter_dir = root / "chapters"
    chapter_dir.mkdir(parents=True, exist_ok=True)
    chapter_groups: dict[int, list[Path]] = {}
    for shot in shots:
        path = _shot_path(root, shot)
        if path is None:
            continue
        chapter = int((shot.get("sourceScene") or {}).get("chapter", 1) or 1)
        chapter_groups.setdefault(chapter, []).append(path)
    chapter_paths: list[Path] = []
    for chapter, clips in sorted(chapter_groups.items()):
        destination = chapter_dir / f"chapter_{chapter:03d}.mp4"
        assemble_clips(clips, destination)
        chapter_paths.append(destination)
    final_name = "final_ai_film.mp4" if complete else "partial_ai_film.mp4"
    final_path = assemble_clips(chapter_paths, root / final_name)
    artifacts = {
        "chapterReels": [_store_relative(root, path) for path in chapter_paths],
        "finalFilm" if complete else "partialFilm": _store_relative(
            root, final_path
        ),
    }
    queue.setdefault("artifacts", {}).update(artifacts)
    return artifacts


def _prediction_snapshot(prediction: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": prediction.get("id"),
        "status": prediction.get("status"),
        "model": prediction.get("model"),
        "metrics": prediction.get("metrics") or {},
        "error": prediction.get("error"),
        "urls": prediction.get("urls") or {},
        "created_at": prediction.get("created_at"),
        "started_at": prediction.get("started_at"),
        "completed_at": prediction.get("completed_at"),
    }


def _ensure_queue(
    state: dict[str, Any],
    root: Path,
    config: VideoProductionConfig,
    *,
    queue: dict[str, Any] | None,
    backend: str,
) -> dict[str, Any]:
    if queue is None:
        queue = create_video_queue(state, config)
        record_video_event(
            queue,
            "production_planned",
            detail=(
                f"{len(queue.get('shots') or [])} clips for "
                f"{queue.get('plannedRuntimeSeconds')} seconds"
            ),
        )
    else:
        queue = extend_video_queue(queue, state, config)
        record_video_event(
            queue,
            "production_resumed",
            detail=f"Resumed at {queue.get('metrics', {}).get('verifiedShots', 0)} verified shots",
        )
    queue["backend"] = backend
    state["_videoShots"] = queue.get("shots") or []
    save_video_queue(root, queue)
    return queue


def _reconcile_verified_files(
    queue: dict[str, Any], root: Path
) -> None:
    for shot in queue.get("shots") or []:
        if not isinstance(shot, dict) or shot.get("status") != "verified":
            continue
        path = _shot_path(root, shot)
        try:
            if path is None:
                raise VideoGenerationError("Verified shot has no artifact path")
            metadata = verify_mp4(
                path,
                expected_duration=float(
                    shot.get("plannedDurationSeconds", 0) or 0
                ),
            )
            shot["verification"] = metadata
        except VideoGenerationError as exc:
            shot["status"] = "pending"
            shot["lastError"] = f"Reconciliation: {exc}"
            shot["path"] = None
            shot["verifiedDurationSeconds"] = 0.0
            record_video_event(
                queue,
                "verified_artifact_reopened",
                shot_id=str(shot.get("id")),
                detail=str(exc),
            )


def _next_incomplete_shot(queue: dict[str, Any]) -> dict[str, Any] | None:
    shots = sorted(
        [shot for shot in queue.get("shots") or [] if isinstance(shot, dict)],
        key=lambda shot: int(shot.get("order", 0) or 0),
    )
    for shot in shots:
        if shot.get("status") != "verified":
            order = int(shot.get("order", 0) or 0)
            if order > 1:
                previous = next(
                    (
                        candidate
                        for candidate in shots
                        if int(candidate.get("order", 0) or 0) == order - 1
                    ),
                    None,
                )
                if previous and previous.get("status") != "verified":
                    return previous
            return shot
    return None


def _previous_verified_shot(
    queue: dict[str, Any], shot: dict[str, Any]
) -> dict[str, Any] | None:
    order = int(shot.get("order", 0) or 0)
    return next(
        (
            candidate
            for candidate in queue.get("shots") or []
            if isinstance(candidate, dict)
            and int(candidate.get("order", 0) or 0) == order - 1
            and candidate.get("status") == "verified"
        ),
        None,
    )


def _continuity_input(
    queue: dict[str, Any],
    root: Path,
    shot: dict[str, Any],
    config: VideoProductionConfig,
    initial_image: str | None,
    *,
    starting_frame: tuple[str, str] | None = None,
) -> tuple[str | None, str | None]:
    shot["continuityUsed"] = False
    if starting_frame:
        shot["continuityUsed"] = True
        return starting_frame
    if initial_image and (
        int(shot.get("order", 0) or 0) == 1
        or queue.get("referenceMode") == "product"
    ):
        shot["continuityUsed"] = True
        return initial_image, "operator_reference"
    if not config.use_continuity_frames:
        return None, None
    previous = _previous_verified_shot(queue, shot)
    if not previous:
        return None, None
    previous_path = _shot_path(root, previous)
    if previous_path is None:
        return None, None
    frame_path_value = previous.get("continuityFrame")
    if frame_path_value:
        frame_path = (
            Path(str(frame_path_value))
            if Path(str(frame_path_value)).is_absolute()
            else root / str(frame_path_value)
        )
        if frame_path.exists():
            data_url = image_to_data_url(frame_path)
            if data_url:
                shot["continuityUsed"] = True
                return data_url, _store_relative(root, frame_path)
    frame_path = root / "continuity" / f"{previous.get('id')}_last.jpg"
    data_url, persisted = extract_last_frame_data_url(
        previous_path, frame_path
    )
    if persisted:
        previous["continuityFrame"] = _store_relative(root, persisted)
    if data_url:
        shot["continuityUsed"] = True
        return data_url, (
            _store_relative(root, persisted) if persisted else None
        )
    return None, None


def _update_prediction_in_queue(
    queue: dict[str, Any],
    root: Path,
    shot: dict[str, Any],
    prediction: dict[str, Any],
) -> None:
    snapshot = _prediction_snapshot(prediction)
    shot["providerPredictionId"] = snapshot.get("id")
    shot["providerStatus"] = snapshot.get("status")
    shot["providerPredictionUrl"] = str(
        (snapshot.get("urls") or {}).get("get") or ""
    ) or shot.get("providerPredictionUrl")
    shot["provider"] = snapshot
    save_video_queue(root, queue)


def _episode_video_settings(
    options: dict, image: str | None, opening_size: tuple[int, int] | None = None,
) -> dict[str, Any]:
    from .comfyui import WAN_14B_LANDSCAPE_HD, WAN_LANDSCAPE_HD, WAN_MOTION_NEGATIVE_PROMPT, wan_aspect_size
    from .direct_generation import prepare_wan_reference

    premium = options["model"] == "wan14"
    aspect = options["aspect"]
    size = WAN_14B_LANDSCAPE_HD if premium else WAN_LANDSCAPE_HD
    if aspect == "9:16":
        size = size[::-1] if premium else wan_aspect_size(aspect, wan_14b=False)
    elif aspect == "16:9" and not premium:
        size = wan_aspect_size(aspect, wan_14b=False)
    settings: dict[str, Any] = {"video_size": opening_size or size, "negative_prompt": WAN_MOTION_NEGATIVE_PROMPT}
    if premium:
        settings.update(wan_14b=True, steps=28)
    if image:
        photo = io.BytesIO(base64.b64decode(image.split(",", 1)[1], validate=True))
        reference_size = opening_size if aspect == "auto" else size
        prepared, size = prepare_wan_reference(photo, reference_size, wan_14b=premium, preserve_framing=True)
        settings.update(image="data:image/jpeg;base64," + base64.b64encode(prepared).decode("ascii"), video_size=size)
    return settings


def _process_prediction(
    *,
    client: ReplicateVideoClient,
    queue: dict[str, Any],
    root: Path,
    state: dict[str, Any],
    shot: dict[str, Any],
    config: VideoProductionConfig,
    initial_image: str | None,
    starting_frame: tuple[str, str] | None = None,
) -> None:
    repair = (
        choose_tgrm_repair(
            str(shot.get("lastError") or ""),
            int(shot.get("attempts", 0) or 0) + 1,
        )
        if int(shot.get("attempts", 0) or 0) > 0
        else None
    )
    series_episode = state.get("screenplayWriter") == "series_episode"
    direction = state.get("shotDirection") or {}
    image, continuity_frame = _continuity_input(
        queue, root, shot, config, initial_image, starting_frame=starting_frame,
    )
    if continuity_frame:
        shot["inputContinuityFrame"] = continuity_frame
    explicit_reference = starting_frame is not None
    source_scene = _scene_by_number(
        state, int((shot.get("sourceScene") or {}).get("number", 1) or 1)
    )
    prompt = scene_prompt(state, source_scene, shot, repair)
    if series_episode and (notes := shot.get("openingRetakeNotes")):
        prompt = f"Opening shot retake direction: {notes}. {prompt}"[:3500]
    if repair and queue.get("referenceMode") == "product":
        directive = str((shot.get("visualQuality") or {}).get("repairDirective") or "")
        if directive:
            prompt = f"{prompt.rstrip()} Retake direction: {directive}"[:3500]
    episode_video = direction.get("episodeVideo")
    seedance_episode = bool(episode_video and series_episode and queue.get("backend") == "seedance")
    portrait_asset = episode_video["portraitAsset"] if seedance_episode else ""
    if image and not portrait_asset and (explicit_reference or queue.get("referenceMode") == "cast"):
        from .direct_generation import preserve_reference_appearance

        prompt = preserve_reference_appearance(prompt)
    attempt_seed = (
        int(shot.get("seed", 0) or 0)
        + int((repair or {}).get("seedDelta", 0) or 0)
    ) & 0x7FFFFFFF
    shot["prompt"] = prompt
    shot["promptRevision"] = int(shot.get("promptRevision", 0) or 0) + (
        1 if repair else 0
    )
    shot["attempts"] = int(shot.get("attempts", 0) or 0) + 1
    shot["attemptSeed"] = attempt_seed
    shot["status"] = "submitting"
    shot["startedAt"] = shot.get("startedAt") or utc_now()
    shot["lastError"] = None
    save_video_queue(root, queue)
    settings = {
        "seed": attempt_seed,
        "duration": config.clip_duration_seconds,
        "image": image,
        "generate_audio": False if (repair or {}).get("disableAudio") else None,
    }
    if image and queue.get("referenceMode") != "product":
        from .modal_renderer import ModalComfyUIClient

        if isinstance(client, ModalComfyUIClient):
            settings["check_hands"] = True
            settings["check_face"] = True
            settings["check_body"] = True
            if initial_image and initial_image != image and not explicit_reference:
                settings["face_reference"] = initial_image
    if queue.get("referenceMode") == "product":
        from .modal_renderer import ModalComfyUIClient

        settings["generate_audio"] = False
        if isinstance(client, ModalComfyUIClient):
            settings["ad_render_session"] = sha256(os.fsencode(root)).hexdigest()
            settings["record_stats"] = True
        if queue.get("backend") == "comfyui":
            from .comfyui import video_controls_ready

            # Legacy custom workflows may have no negative-prompt control.
            if video_controls_ready("reference" if image else "video"):
                settings["negative_prompt"] = (
                    "product morphing, changing colors, changing logos, warped geometry, "
                    "duplicate products, jump cuts, unrelated objects, camera shake, "
                    "unreadable lettering, subtitles, watermarks, on-screen captions"
                )
    if seedance_episode:
        from .seedance import seedance_frame_size

        ratio = episode_video["aspect"] if episode_video["aspect"] != "auto" else "16:9"
        resolution = episode_video["resolution"]
        settings.update(ratio=ratio, resolution=resolution, portrait_asset=portrait_asset, generate_audio=False)
        shot["requestedFrameSize"] = list(seedance_frame_size(resolution, ratio))
    elif episode_video and series_episode:
        opening = queue["shots"][0]
        opening_size = opening.get("requestedFrameSize") if opening is not shot and opening.get("status") == "verified" else None
        settings.update(_episode_video_settings(episode_video, image, tuple(opening_size) if opening_size else None))
        shot["requestedFrameSize"] = list(settings["video_size"])
    elif queue.get("writtenProduction") and queue.get("backend") == "comfyui":
        from .comfyui import ComfyUIClient, video_controls_ready

        if isinstance(client, ComfyUIClient) and video_controls_ready("reference" if image else "video"):
            if image:
                from .direct_generation import prepare_wan_reference

                photo = io.BytesIO(base64.b64decode(image.split(",", 1)[1], validate=True))
                prepared, size = prepare_wan_reference(photo, (832, 480), preserve_framing=True)
                settings["image"] = "data:image/jpeg;base64," + base64.b64encode(prepared).decode("ascii")
                settings["video_size"] = size
    prediction = client.create_prediction(prompt, **settings)
    shot["status"] = "submitted"
    _update_prediction_in_queue(queue, root, shot, prediction)
    record_video_event(
        queue,
        "prediction_submitted",
        shot_id=str(shot.get("id")),
        data={
            "predictionId": prediction.get("id"),
            "attempt": shot.get("attempts"),
            "repair": repair,
            "continuityUsed": shot.get("continuityUsed"),
        },
    )
    save_video_queue(root, queue)
    prediction = client.wait(
        prediction,
        on_update=lambda current: _update_prediction_in_queue(
            queue, root, shot, current
        ),
    )
    _verify_prediction_output(client, prediction, queue, root, shot, config)
    if repair:
        shot.setdefault("repairHistory", []).append(repair)
        reinforce_video_scar(queue, shot=shot, repair=repair)
    record_video_event(
        queue,
        "shot_verified",
        shot_id=str(shot.get("id")),
        detail=(
            f"{shot.get('verifiedDurationSeconds')} verified seconds "
            f"after {shot.get('attempts')} attempt(s)"
        ),
    )
    save_video_queue(root, queue)


def _verify_prediction_output(
    client: ReplicateVideoClient,
    prediction: dict[str, Any],
    queue: dict[str, Any],
    root: Path,
    shot: dict[str, Any],
    config: VideoProductionConfig,
) -> None:
    from .face_review import face_review_message
    from .hand_review import body_review_message, hand_review_message

    clip_path = root / "clips" / f"{shot.get('id')}.mp4"
    client.download_output(prediction, clip_path)
    verification = verify_mp4(clip_path, expected_duration=config.clip_duration_seconds)
    expected_size = shot.get("requestedFrameSize")
    if expected_size and expected_size != [verification.get("width"), verification.get("height")]:
        width, height = expected_size
        raise VideoGenerationError(f"The shot did not match the requested {width} × {height} framing.")
    reviews = (
        ("face_review", "faceReview", "possible_drift", face_review_message),
        ("body_review", "bodyReview", "possible_distortion", body_review_message),
        ("hand_review", "handReview", "possible_loss", hand_review_message),
    )
    explicit_reference = str(shot.get("inputContinuityFrame") or "").startswith("shot-references/")
    for key, field, flagged, message in reviews:
        shot.pop(field, None)
        review = prediction.get(key)
        if isinstance(review, dict):
            shot[field] = review
            inconclusive = key == "face_review" and (explicit_reference or queue.get("referenceMode") == "cast") and (
                review.get("status") in {"inconclusive", "unavailable"}
                or (review.get("status") == "no_reference_face" and not explicit_reference)
            )
            if review.get("status") == flagged or inconclusive:
                rejected = clip_path.parent / "review" / f"{clip_path.stem}-attempt-{int(shot.get('attempts') or 1):02d}.mp4"
                rejected.parent.mkdir(exist_ok=True)
                clip_path.replace(rejected)
                shot[f"{field}Candidate"] = _store_relative(root, rejected)
                raise VideoGenerationError(message(review))
    shot.pop("renderStats", None)
    if isinstance(prediction.get("render_stats"), dict):
        shot["renderStats"] = prediction["render_stats"]
    duration = verification.get("durationSeconds")
    if queue.get("writtenProduction") or queue.get("referenceMode") == "product":
        from .direct_generation import _verify_render_motion, finish_short_video

        fps = verification.get("frameRate")
        duration = verification.get("videoDurationSeconds") or duration
        if not duration or not fps or not verification.get("width") or not verification.get("height"):
            raise VideoGenerationError("The shot does not have a readable video track.")
        expected_seconds = config.clip_duration_seconds
        if duration + 1 / fps + 0.001 < expected_seconds:
            raise VideoGenerationError(f"The shot is {duration:.2f}s. It needs {expected_seconds}s.")
        _verify_render_motion(clip_path, duration)
        if abs(duration - expected_seconds) >= 0.5 / fps:
            finish_short_video(clip_path, clip_path, seconds=config.clip_duration_seconds)
            verification = verify_mp4(clip_path)
            duration = verification["durationSeconds"]
    shot.update(
        path=_store_relative(root, clip_path), status="verified", providerStatus="succeeded",
        verification=verification,
        verifiedDurationSeconds=float(duration or shot.get("plannedDurationSeconds") or config.clip_duration_seconds),
        completedAt=utc_now(), lastError=None,
    )


def _resume_submitted_prediction(
    *,
    client: ReplicateVideoClient,
    queue: dict[str, Any],
    root: Path,
    shot: dict[str, Any],
    config: VideoProductionConfig,
) -> None:
    prediction_id = str(shot.get("providerPredictionId") or "")
    if not prediction_id:
        shot["status"] = "pending"
        shot["lastError"] = "Orphaned submitted shot lacked a prediction ID"
        return
    prediction = client.get_prediction(
        prediction_id, str(shot.get("providerPredictionUrl") or "") or None
    )
    prediction = client.wait(
        prediction,
        on_update=lambda current: _update_prediction_in_queue(
            queue, root, shot, current
        ),
    )
    _verify_prediction_output(client, prediction, queue, root, shot, config)
    record_video_event(
        queue,
        "submitted_prediction_recovered",
        shot_id=str(shot.get("id")),
        data={"predictionId": prediction_id},
    )
    save_video_queue(root, queue)


def generate_ai_video(
    state: dict[str, Any],
    out_dir: str | os.PathLike[str],
    *,
    scene_limit: int | None = None,
    max_shots: int | None = None,
    duration: int | None = None,
    model: str | None = None,
    progress: ProgressCallback | None = None,
    target_runtime_seconds: int | None = None,
    batch_size: int | None = None,
    max_retries_per_shot: int | None = None,
    max_provider_calls: int | None = None,
    max_spend_usd: float | None = None,
    cost_per_second_usd: float | None = None,
    use_continuity_frames: bool | None = None,
    continuous: bool = False,
    resume: bool = True,
    initial_image: Any = None,
    client_factory: Callable[..., ReplicateVideoClient] = ReplicateVideoClient,
) -> dict[str, Any]:
    """Run or resume a bounded long-form AI video production.

    The function checkpoints after every provider transition and accepted shot.
    ``batch_size`` limits new paid predictions in one invocation. Set
    ``continuous=True`` to keep working until completion or a budget/repair gate.
    """

    root = Path(out_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    effective_max_shots = (
        max(1, int(max_shots))
        if max_shots is not None
        else (max(1, int(scene_limit)) if scene_limit is not None else None)
    )
    effective_target = target_runtime_seconds
    if effective_target is None and scene_limit is not None:
        effective_target = max(1, int(scene_limit)) * int(duration or 8)
    config = normalize_video_config(
        target_runtime_seconds=effective_target,
        clip_duration_seconds=duration,
        max_shots=effective_max_shots,
        batch_size=batch_size,
        max_retries_per_shot=max_retries_per_shot,
        max_provider_calls=max_provider_calls,
        max_spend_usd=max_spend_usd,
        cost_per_second_usd=cost_per_second_usd,
        use_continuity_frames=use_continuity_frames,
    )
    from .comfyui import make_comfyui_client, video_backend
    from .seedance import SEEDANCE_BACKEND, SeedanceRequestRejected, SeedanceSubmissionUnknown, SeedanceVideoClient

    saved_queue = load_video_queue(root) if resume else None
    episode_video = (state.get("shotDirection") or {}).get("episodeVideo")
    is_episode = state.get("screenplayWriter") == "series_episode"
    use_seedance = is_episode and (episode_video or {}).get("model") == "seedance25"
    backend = str(saved_queue.get("backend") or "replicate") if saved_queue else (
        SEEDANCE_BACKEND if use_seedance else video_backend()
    )
    if backend == SEEDANCE_BACKEND:
        if not use_seedance:
            raise VideoGenerationError("The Seedance episode settings are unavailable.")
        config = replace(config, use_continuity_frames=False)
    initial_image_data = image_to_data_url(initial_image)
    is_ad = state.get("screenplayWriter") == "ad"
    written = bool(state.get("screenplayWriter"))
    if is_ad:
        config = replace(config, use_continuity_frames=False)
        reference = root / "ad-product-reference.txt"
        if initial_image is not None and not initial_image_data:
            raise VideoGenerationError("The product photo could not be prepared.")
        if initial_image_data:
            if not reference.exists():
                atomic_write_text(reference, initial_image_data)
            elif reference.read_text(encoding="ascii") != initial_image_data:
                raise VideoGenerationError("Start a new advertisement to use a different product photo.")
        elif reference.is_file():
            initial_image_data = reference.read_text(encoding="ascii")
    elif written:
        reference = root / "cast-reference.txt"
        if initial_image is not None and not initial_image_data:
            raise VideoGenerationError("The lead photo could not be prepared.")
        if initial_image_data:
            if not reference.exists():
                atomic_write_text(reference, initial_image_data)
            elif reference.read_text(encoding="ascii") != initial_image_data:
                raise VideoGenerationError("Start a new production to use a different lead photo.")
        elif reference.is_file():
            initial_image_data = reference.read_text(encoding="ascii")
    starting_frames = {}
    if state.get("screenplayWriter") == "series_episode":
        for order in (state.get("shotDirection") or {}).get("episodeStartingFrames", ()):
            path = root / "shot-references" / f"{order:04d}.jpg"
            if not (data_url := image_to_data_url(path)):
                raise VideoGenerationError(f"The starting frame for shot {order} could not be prepared.")
            starting_frames[order] = (data_url, _store_relative(root, path))
    if backend == "comfyui":
        client = make_comfyui_client()
        if (initial_image_data or starting_frames) and not client.supports_reference:
            raise VideoGenerationError("Configure a ComfyUI reference workflow to use the supplied image.")
        if not client.supports_reference:
            config = replace(config, use_continuity_frames=False)
    elif backend == "replicate":
        client = client_factory(model=model)
    elif backend == SEEDANCE_BACKEND:
        client = SeedanceVideoClient()
    else:
        raise VideoGenerationError("SILVER_SCREEN_VIDEO_BACKEND must be replicate or comfyui.")
    if episode_video and is_episode and backend != SEEDANCE_BACKEND:
        from .comfyui import video_controls_ready
        from .modal_renderer import ModalComfyUIClient

        if episode_video.get("model") == "wan14" and not isinstance(client, ModalComfyUIClient):
            raise VideoGenerationError("Wan 2.2 14B episode rendering requires the Modal renderer.")
        if backend != "comfyui" or not (
            isinstance(client, ModalComfyUIClient) or
            (video_controls_ready("video") and video_controls_ready("reference"))
        ):
            raise VideoGenerationError("Episode framing requires a ComfyUI workflow with video size controls.")
    queue = _ensure_queue(state, root, config, queue=saved_queue, backend=backend)
    if is_ad:
        queue["referenceMode"] = "product"
        queue.setdefault("allowStillProductShots", bool((state.get("shotDirection") or {}).get("allowStillProductShots")))
    elif written and initial_image_data and backend == "comfyui":
        from .modal_renderer import ModalComfyUIClient

        if isinstance(client, ModalComfyUIClient):
            queue["referenceMode"] = "cast"
    if written:
        queue["writtenProduction"] = True
    if is_episode:
        # TV Series requests hard cuts for its fixed runtime. Apply them
        # before finishing too, including when resuming an older queue.
        queue["initialTransitionMode"] = "off"
    _reconcile_verified_files(queue, root)
    update_video_metrics(queue)
    save_video_queue(root, queue)
    call_limit = (
        config.provider_call_budget
        if continuous or config.batch_size <= 0
        else config.batch_size
    )
    calls_at_start = int(
        (queue.get("metrics") or {}).get("providerCalls", 0) or 0
    )
    calls_this_run = 0
    queue["status"] = "running"
    queue["stopReason"] = None
    save_video_queue(root, queue)

    while True:
        update_video_metrics(queue)
        verified = int(
            (queue.get("metrics") or {}).get("verifiedShots", 0) or 0
        )
        planned = int(
            (queue.get("metrics") or {}).get("plannedShots", 0) or 0
        )
        if progress:
            progress(
                verified,
                planned,
                f"Verified {verified} of {planned} long-film shots",
            )
        if planned and verified >= planned:
            queue["status"] = "complete"
            queue["stopReason"] = "target_runtime_reached"
            queue["completedAt"] = utc_now()
            break
        shot = _next_incomplete_shot(queue)
        if shot is None:
            queue["status"] = "complete"
            queue["stopReason"] = "target_runtime_reached"
            queue["completedAt"] = utc_now()
            break
        submitted = shot.get("status") == "submitted"
        if backend == SEEDANCE_BACKEND and shot.get("status") == "submitting":
            shot["lastError"] = shot.get("lastError") or (
                "BytePlus submission was interrupted. Check ModelArk for a task before starting a fresh render."
            )
            queue.update(status="blocked", stopReason="provider_submission_unknown")
            break
        if not submitted and is_provider_prompt_rejection(shot.get("lastError")):
            shot["status"] = "blocked"
            queue.update(status="blocked", stopReason="provider_prompt_rejected")
            break
        reason = None if submitted else budget_stop_reason(queue, config)
        if reason:
            queue["status"] = "blocked"
            queue["stopReason"] = reason
            record_video_event(queue, "budget_gate", detail=reason)
            break
        if calls_this_run >= call_limit:
            queue["status"] = "partial"
            queue["stopReason"] = "batch_checkpoint"
            break
        allowed_attempts = config.max_retries_per_shot + 1
        if (
            not submitted
            and int(shot.get("attempts", 0) or 0) >= allowed_attempts
        ):
            shot["status"] = "blocked"
            queue["status"] = "blocked"
            queue["stopReason"] = "shot_retry_budget_exhausted"
            record_video_event(
                queue,
                "shot_blocked",
                shot_id=str(shot.get("id")),
                detail=str(shot.get("lastError") or "Retry budget exhausted"),
            )
            break
        attempts_before = int(shot.get("attempts") or 0)
        try:
            if submitted:
                _resume_submitted_prediction(
                    client=client,
                    queue=queue,
                    root=root,
                    shot=shot,
                    config=config,
                )
            else:
                _process_prediction(
                    client=client,
                    queue=queue,
                    root=root,
                    state=state,
                    shot=shot,
                    config=config,
                    initial_image=initial_image_data,
                    starting_frame=starting_frames.get(int(shot.get("order") or 0)),
                )
            calls_this_run += 1
        except SeedanceSubmissionUnknown as exc:
            shot["lastError"] = str(exc)
            queue.update(status="blocked", stopReason="provider_submission_unknown")
            save_video_queue(root, queue)
            break
        except SeedanceRequestRejected as exc:
            shot.update(status="blocked", lastError=str(exc))
            queue.update(status="blocked", stopReason="provider_request_rejected")
            save_video_queue(root, queue)
            break
        except PredictionPending as exc:
            shot["lastError"] = str(exc)
            queue["status"] = "partial"
            queue["stopReason"] = "prediction_pending"
            save_video_queue(root, queue)
            break
        except Exception as exc:
            update_video_metrics(queue)
            current_calls = int(
                (queue.get("metrics") or {}).get("providerCalls", 0) or 0
            )
            calls_this_run = max(
                calls_this_run, current_calls - calls_at_start
            )
            error = str(exc)
            shot["lastError"] = error
            shot["providerStatus"] = "failed"
            if is_provider_prompt_rejection(error):
                shot["status"] = "blocked"
                queue.update(status="blocked", stopReason="provider_prompt_rejected")
                record_video_event(queue, "shot_blocked", shot_id=str(shot.get("id")), detail=error)
                save_video_queue(root, queue)
                break
            if not submitted and int(shot.get("attempts") or 0) == attempts_before:
                shot["status"] = "pending"
                queue.update(status="partial", stopReason="shot_preparation_failed")
                record_video_event(queue, "shot_preparation_failed", shot_id=str(shot.get("id")), detail=error)
                save_video_queue(root, queue)
                break
            repair = choose_tgrm_repair(
                error, int(shot.get("attempts", 0) or 0) + 1
            )
            shot.setdefault("repairHistory", []).append(repair)
            if int(shot.get("attempts", 0) or 0) < allowed_attempts:
                shot["status"] = "pending"
                record_video_event(
                    queue,
                    "tgrm_repair_scheduled",
                    shot_id=str(shot.get("id")),
                    detail=error,
                    data=repair,
                )
            else:
                shot["status"] = "blocked"
                queue["status"] = "blocked"
                queue["stopReason"] = "shot_retry_budget_exhausted"
                record_video_event(
                    queue,
                    "shot_blocked",
                    shot_id=str(shot.get("id")),
                    detail=error,
                    data=repair,
                )
            save_video_queue(root, queue)
            if shot.get("status") == "blocked":
                break

    update_video_metrics(queue)
    complete = queue.get("status") == "complete"
    assembly_error: str | None = None
    if _verified_shots(queue):
        try:
            assemble_verified_production(queue, root, complete=complete)
        except Exception as exc:
            assembly_error = str(exc)
            queue["status"] = "blocked" if complete else queue.get("status")
            queue["stopReason"] = (
                "assembly_failed" if complete else queue.get("stopReason")
            )
            record_video_event(
                queue, "assembly_failed", detail=assembly_error
            )
    update_video_metrics(queue)
    save_video_queue(root, queue)

    shots = _verified_shots(queue)
    scene_paths = [
        str(_shot_path(root, shot))
        for shot in shots
        if _shot_path(root, shot) is not None
    ]
    artifacts = queue.get("artifacts") or {}
    complete = queue.get("status") == "complete"
    final_relative = artifacts.get("finalFilm" if complete else "partialFilm")
    final_path = str((root / final_relative).resolve()) if final_relative else None
    chapter_paths = [
        str((root / path).resolve())
        for path in artifacts.get("chapterReels") or []
    ]
    fractures = detect_video_fractures(queue)
    note = (
        f"Verified {(queue.get('metrics') or {}).get('verifiedShots', 0)} of "
        f"{(queue.get('metrics') or {}).get('plannedShots', 0)} clips "
        f"({(queue.get('metrics') or {}).get('verifiedSeconds', 0)} seconds). "
        f"Status: {queue.get('status')}."
    )
    if queue.get("status") == "partial":
        note += " Run the resume command or Continue button to process the next batch."
    return {
        "ok": queue.get("status") in {"complete", "partial"},
        "status": queue.get("status"),
        "resumeRequired": queue.get("status") in {"partial", "blocked"},
        "stopReason": queue.get("stopReason"),
        "provider": backend,
        "model": client.model,
        "mode": "ai-video",
        "video_paths": scene_paths,
        "scene_paths": scene_paths,
        "chapter_paths": chapter_paths,
        "hero_path": final_path,
        "final_video_path": final_path if complete else None,
        "partial_video_path": final_path if not complete else None,
        "predictions": [
            {
                "id": shot.get("providerPredictionId"),
                "status": shot.get("providerStatus"),
                "scene": (shot.get("sourceScene") or {}).get("number"),
                "shot": shot.get("id"),
                "attempts": shot.get("attempts"),
                "path": str(_shot_path(root, shot))
                if _shot_path(root, shot)
                else None,
            }
            for shot in queue.get("shots") or []
            if isinstance(shot, dict) and shot.get("providerPredictionId")
        ],
        "queue": queue,
        "metrics": queue.get("metrics") or {},
        "msil": queue.get("msil") or {},
        "fractures": fractures,
        "scars": queue.get("scars") or [],
        "queue_path": str(queue_paths(root)["queue"].resolve()),
        "runtime_path": str(queue_paths(root)["runtime"].resolve()),
        "scar_memory_path": str(queue_paths(root)["scars"].resolve()),
        "warnings": [assembly_error] if assembly_error else [],
        "error": assembly_error
        if queue.get("status") == "blocked" and assembly_error
        else (
            str(
                next(
                    (
                        shot.get("lastError")
                        for shot in queue.get("shots") or []
                        if isinstance(shot, dict)
                        and shot.get("status") == "blocked"
                    ),
                    "",
                )
            )
            or None
        ),
        "note": note,
        "out_dir": str(root),
        "config": queue.get("config") or {},
    }


def resume_ai_video(
    state: dict[str, Any],
    out_dir: str | os.PathLike[str],
    **kwargs: Any,
) -> dict[str, Any]:
    kwargs["resume"] = True
    return generate_ai_video(state, out_dir, **kwargs)


def video_production_status(
    out_dir: str | os.PathLike[str],
) -> dict[str, Any] | None:
    queue = load_video_queue(out_dir)
    if queue is None:
        return None
    update_video_metrics(queue)
    return {
        "productionId": queue.get("productionId"),
        "status": queue.get("status"),
        "stopReason": queue.get("stopReason"),
        "metrics": queue.get("metrics") or {},
        "msil": queue.get("msil") or {},
        "fractures": detect_video_fractures(queue),
        "artifacts": queue.get("artifacts") or {},
        "updatedAt": queue.get("updatedAt"),
    }
