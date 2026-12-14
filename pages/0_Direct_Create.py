"""Streamlit workspace for direct image and clip generation."""

from __future__ import annotations

import base64
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from subprocess import SubprocessError
from tempfile import TemporaryDirectory
from time import monotonic

import streamlit as st
from PIL import Image

from silver_screen.action_short import SHOTS
from silver_screen.dance_quarantine import rejected
from silver_screen.ai_video import (
    PredictionPending,
    ReplicateVideoClient,
    TERMINAL_STATUSES,
    VideoGenerationError,
    image_to_data_url,
)
from silver_screen.cast_library import cast_library_root, saved_cast_photos, saved_clone_samples, saved_voice_takes
from silver_screen.chispa import EXPRESSIONS, FINISH, ROUNDS, available_moves, motion_prompt
from silver_screen.comfyui import (
    IMAGE_SIZES, ComfyUIClient, VIDEO_SIZES, WAN_14B_EXTENDED_MAX_SECONDS, WAN_14B_LANDSCAPE_HD,
    WAN_14B_STEPS, WAN_14B_VIDEO_SIZES,
    WAN_LANDSCAPE_HD, comfyui_ready, image_size_ready, make_comfyui_client, video_controls_ready, wan_aspect_size,
)
from silver_screen.direct_generation import (
    CLIP_MODEL,
    FILM_CANVASES,
    FILM_LIMIT,
    IMAGE_MODEL,
    assemble_direct_film,
    direct_prompt_aspect,
    direct_prompt_seconds,
    finish_direct_clip,
    prepare_edit_reference,
    prepare_wan_reference,
    preserve_reference_appearance,
    read_direct_output,
    submit_direct_generation,
    verify_direct_clip,
    verify_direct_output,
)
from silver_screen.face_review import face_review_message
from silver_screen.hand_review import body_review_message, hand_review_message
from silver_screen.modal_clip_archive import MODAL_RENDER_ID, RecentRender
from silver_screen.modal_renderer import (
    ModalComfyUIClient, delete_modal_render, modal_configured, recent_modal_renders, remember_modal_render,
)
from silver_screen.seedance import (
    SEEDANCE_LABEL, SEEDANCE_PORTRAIT_GUIDE, SEEDANCE_SIZES, SEEDANCE_TASK_ID, SeedanceRequestRejected, SeedanceVideoClient,
    seedance_configured, seedance_cost_per_second, seedance_frame_size,
)
from silver_screen.seedance_clip_archive import read_seedance_clip, save_seedance_clip
from silver_screen.voice_config import VoiceStudioError
from silver_screen.voice_clone import LANGUAGES, render_cloned_line, voice_clone_ready


HTTP_RENDER_PREVIEW = os.getenv("SILVER_SCREEN_HTTP_RENDER_PREVIEW") == "1"
if HTTP_RENDER_PREVIEW:
    from silver_screen.render_preview import clear_render_preview, poll_modal_render, render_preview_html

AUTO_FRAME = "Auto"
WAN_5B_LABEL = "Wan 2.2 5B · 24 fps"
WAN_14B_LABEL = "Wan 2.2 14B · 16 fps"
WAN_14B_DEFAULT_STEPS = 28


def save_render_job(job: dict) -> None:
    st.session_state["direct_create_job"] = job
    render_id = job["prediction"].get("id") or ""
    if job["backend"] == SEEDANCE_LABEL and SEEDANCE_TASK_ID.fullmatch(render_id):
        st.query_params.pop("render_seconds", None)
        st.query_params["render"] = render_id
    elif job["backend"] == "ComfyUI" and MODAL_RENDER_ID.fullmatch(render_id):
        seconds = job.get("requested_seconds") if job["model"] != IMAGE_MODEL else None
        if seconds is None:
            st.query_params.pop("render_seconds", None)
            st.query_params["render"] = render_id
        else:
            st.query_params.update({"render": render_id, "render_seconds": str(seconds)})
    else:
        st.query_params.pop("render", None)
        st.query_params.pop("render_seconds", None)


def recover_modal_job(render_id: str, seconds: str = "", *, image: bool = False) -> dict:
    job = {
        "backend": "ComfyUI",
        "model": IMAGE_MODEL if image else CLIP_MODEL,
        "recovered": True,
        "prediction": {"id": render_id, "status": "processing"},
    }
    if re.fullmatch(r"[0-9]{1,2}", seconds) and 2 <= int(seconds) <= WAN_14B_EXTENDED_MAX_SECONDS:
        job["requested_seconds"] = int(seconds)
    return job


def recover_seedance_job(task_id: str) -> dict:
    return {
        "backend": SEEDANCE_LABEL, "model": CLIP_MODEL, "render_model": SEEDANCE_LABEL,
        "prediction": {"id": task_id, "status": "processing"},
        "recovered": True,
    }


def refresh_seedance_render(job: dict) -> None:
    task_id = job["prediction"]["id"]
    data = None
    if job.get("recovered") and not job.get("seedance_archive_checked"):
        try:
            data = read_seedance_clip(task_id)
        except VideoGenerationError as exc:
            job["history_warning"] = str(exc)
        job["seedance_archive_checked"] = True
    if data is not None:
        prediction = dict(job["prediction"], status="succeeded", archived=True)
    else:
        client = SeedanceVideoClient()
        try:
            prediction = client.get_prediction(task_id)
        except SeedanceRequestRejected as exc:
            job["prediction"] = dict(job["prediction"], status="failed", error=str(exc))
            return
        if prediction["status"] != "succeeded":
            job["prediction"] = prediction
            return
        try:
            with TemporaryDirectory(prefix="seedance-clip-") as directory:
                path = client.download_output(prediction, Path(directory) / "clip.mp4")
                data = path.read_bytes()
        except PredictionPending:
            raise
        except VideoGenerationError as exc:
            job["prediction"] = dict(prediction, status="failed", error=str(exc))
            return
    try:
        job["actual_seconds"] = verify_direct_clip(
            data, expected_seconds=job.get("requested_seconds"), expected_size=job.get("requested_size"),
            minimum_fps=16,
        )
    except (VideoGenerationError, OSError, SubprocessError) as exc:
        job["prediction"] = dict(prediction, status="failed", error=str(exc))
        return
    if not prediction.get("archived"):
        try:
            save_seedance_clip(task_id, data)
            prediction["archived"] = True
            job.pop("history_warning", None)
        except (VideoGenerationError, OSError):
            prediction["warning"] = "The clip is ready. Save a copy while the archive is unavailable."
    job.update(prediction=prediction, data=data)
    if "started" in job:
        job["elapsed_seconds"] = monotonic() - job["started"]


def open_recent_render(entry: RecentRender) -> dict:
    job = recover_modal_job(entry.render_id, str(entry.requested_seconds or ""), image=entry.image)
    job["read_saved_render"] = entry.saved
    job["history_saved"] = True
    save_render_job(job)
    return job


def load_recent_renders() -> None:
    try:
        st.session_state["recent_modal_renders"] = {
            entry.render_id: entry for entry in recent_modal_renders()
        }
        st.session_state.pop("recent_render_error", None)
    except VideoGenerationError as exc:
        st.session_state["recent_render_error"] = str(exc)


def needs_reference_review(job: dict) -> bool:
    if job.get("studio_rejected") or rejected(job.get("data", b"")):
        return True
    if job.get("reference_reviewed"):
        return False
    prediction = job["prediction"]
    hands = prediction.get("hand_review", {}).get("status")
    face = prediction.get("face_review", {}).get("status")
    body = prediction.get("body_review", {}).get("status")
    return (
        (hands == "possible_loss" and not job.get("hand_reviewed"))
        or face in {"possible_drift", "inconclusive", "unavailable"}
        or body in {"possible_distortion", "inconclusive", "unavailable"}
    )


def retain_film_shot(job: dict, film_shots: dict, data: bytes) -> None:
    number = job.get("shot_number")
    if not number or needs_reference_review(job):
        return
    existing_size = sum(len(clip) for key, clip in film_shots.items() if key != number)
    if existing_size + len(data) > FILM_LIMIT:
        job["film_warning"] = "This shot exceeds the film workspace. Download it separately."
        return
    film_shots[number] = data
    job.pop("film_warning", None)
    st.session_state.pop("action_film_export", None)


def refresh_render(job, film_shots, *, wait=False, manual=False):
    def save_prediction(update):
        if update.get("status") != "succeeded":
            job["prediction"] = update

    prediction = job["prediction"]
    data = None
    is_image = job["model"] == IMAGE_MODEL
    job.pop("check_error", None)
    try:
        if job.get("backend") == SEEDANCE_LABEL:
            refresh_seedance_render(job)
            if "data" in job:
                retain_film_shot(job, film_shots, job["data"])
            return
        client = (
            make_comfyui_client(kind="image" if is_image else "video")
            if job.get("backend") == "ComfyUI"
            else ReplicateVideoClient(model=job["model"])
        )
        if isinstance(client, ModalComfyUIClient) and HTTP_RENDER_PREVIEW and not wait:
            prediction, data = poll_modal_render(prediction["id"], refresh=manual)
        elif isinstance(client, ModalComfyUIClient) and job.get("read_saved_render"):
            prediction = client.get_saved_prediction(prediction["id"])
        elif wait:
            prediction = client.wait(prediction, on_update=save_prediction)
        elif prediction.get("status") not in TERMINAL_STATUSES:
            if isinstance(client, ModalComfyUIClient):
                prediction = client.get_prediction(prediction["id"], prefer_saved=True)
            else:
                prediction = client.get_prediction(prediction["id"])
        if prediction.get("status") != "succeeded":
            save_prediction(prediction)
            return
        if isinstance(client, ComfyUIClient):
            if data is None:
                data = client.read_output(prediction)
            if job.get("recovered"):
                is_image = data.startswith(b"\x89PNG\r\n\x1a\n")
                job["model"] = IMAGE_MODEL if is_image else CLIP_MODEL
            try:
                if is_image:
                    verify_direct_output(data, image=True, expected_size=job.get("requested_size"))
                else:
                    expected = job.get("requested_seconds") if prediction["id"].startswith("fc-") else None
                    job["actual_seconds"] = verify_direct_clip(
                        data, expected_seconds=expected, expected_size=job.get("requested_size"),
                    )
            except (VideoGenerationError, OSError, Image.DecompressionBombError) as exc:
                job["invalid_media"] = True
                save_prediction(dict(prediction, status="failed", error=str(exc)))
                return
        else:
            data = read_direct_output(prediction, image=is_image)
        job.update(prediction=prediction, data=data)
        if not is_image and isinstance(client, ModalComfyUIClient):
            job["studio_rejected"] = rejected(data, render_id=prediction["id"])
        if isinstance(client, ModalComfyUIClient) and prediction.get("archived") and not job.get("read_saved_render"):
            st.session_state.pop("recent_modal_renders", None)
        if "started" in job:
            job["elapsed_seconds"] = monotonic() - job["started"]
        retain_film_shot(job, film_shots, data)
    except (VideoGenerationError, OSError, SubprocessError, Image.DecompressionBombError) as exc:
        job["check_error"] = str(exc)


@st.fragment(run_every=5)
def show_render_progress(job, film_shots, *, inline_preview=False):
    status = st.empty()
    provider = "BytePlus" if job["backend"] == SEEDANCE_LABEL else "Modal"
    if "started" in job:
        minutes, seconds = divmod(int(monotonic() - job["started"]), 60)
        st.caption(f"Time since submission · {minutes}:{seconds:02d}")
    if st.button("Check render status", key="direct-check-job"):
        with st.spinner(f"Checking {provider}…"):
            refresh_render(job, film_shots, manual=True)
        job["last_manual_check"] = monotonic()
    else:
        refresh_render(job, film_shots)
    if job["prediction"].get("status") in TERMINAL_STATUSES:
        st.rerun()
    if error := job.get("check_error"):
        status.warning(error)
    elif not inline_preview:
        if progress := job["prediction"].get("progress"):
            complete, total = progress["complete"], progress["total"]
            status.info(f"Rendering segment {complete + 1} of {total}." if complete < total else "Joining the segments.")
        else:
            recovery = ("You can return to this job from Recent renders." if job.get("history_saved")
                        else "Keep this page’s link to reopen the same render.")
            status.info(f"Waiting for {provider}. {recovery}")
    if checked := job.get("last_manual_check"):
        seconds_ago = int(monotonic() - checked)
        st.caption(f"Last manual check · {seconds_ago}s ago")


st.set_page_config(page_title="Direct Create | Silver-Screen", page_icon="🎨")
st.title("Direct Create")
st.caption("Describe the subject, one clear action, and how the camera should frame it.")
if notice := st.session_state.pop("media_delete_notice", None):
    st.success(notice)

with st.expander("Create offline on iPhone"):
    st.write(
        "Use the Silver Screen Offline script in Draw Things to generate on your iPhone. "
        "Download a local model first, then enter your prompt in Draw Things."
    )
    script = Path(__file__).resolve().parents[1] / "deploy" / "iphone" / "silver-screen-offline.js"
    st.download_button(
        "Download Silver Screen Offline",
        script.read_bytes(),
        file_name=script.name,
        mime="application/javascript",
    )
    st.markdown(
        "Open the Draw Things script editor, import or paste the script, and run it after "
        "selecting a downloaded image or video model."
    )


job = st.session_state.get("direct_create_job")
render_id = st.query_params.get("render", "")
# Consume the link and the Cast Library message before creating any widgets.
# Subsequent reruns must respect manual edits, deselection and output changes.
requested_move = st.session_state.pop("open_chispa_dance", None)
if st.query_params.get("character") == "chispa":
    st.query_params.pop("character", None)
    if requested_move is None:
        requested_move = "Toprock"
if not isinstance(requested_move, str) or requested_move not in available_moves():
    requested_move = None

modal_ready = modal_configured()
if modal_ready and "recent_modal_renders" not in st.session_state:
    load_recent_renders()

if SEEDANCE_TASK_ID.fullmatch(render_id) and (not job or job["prediction"].get("id") != render_id):
    job = recover_seedance_job(render_id)
    st.session_state["direct_create_job"] = job
elif MODAL_RENDER_ID.fullmatch(render_id) and (not job or job["prediction"].get("id") != render_id):
    entry = st.session_state.get("recent_modal_renders", {}).get(render_id)
    if entry is not None:
        job = open_recent_render(entry)
    else:
        job = recover_modal_job(render_id, st.query_params.get("render_seconds", ""))
        st.session_state["direct_create_job"] = job
elif job and not render_id and MODAL_RENDER_ID.fullmatch(job["prediction"].get("id") or ""):
    save_render_job(job)

if modal_ready and "recent_modal_renders" in st.session_state and not st.session_state.get("initial_render_checked"):
    st.session_state["initial_render_checked"] = True
    if job is None and not requested_move:
        latest = max(
            (entry for entry in st.session_state["recent_modal_renders"].values() if entry.submitted_at is not None),
            key=lambda entry: (entry.submitted_at, entry.render_id), default=None,
        )
        if latest is not None:
            job = open_recent_render(latest)

film_shots = st.session_state.setdefault("action_film_shots", {})
if job and job.get("read_saved_render") and job["prediction"].get("status") not in TERMINAL_STATUSES:
    refresh_render(job, film_shots)

if job and HTTP_RENDER_PREVIEW:
    current_render_id = job["prediction"].get("id") or ""
    if job["backend"] == "ComfyUI" and MODAL_RENDER_ID.fullmatch(current_render_id):
        st.markdown(f"[Open current render](/renders/{current_render_id})")

active = bool(job and job["prediction"].get("status") not in TERMINAL_STATUSES and "data" not in job)
if requested_move and not active and not render_id:
    st.session_state.update({
        "direct_create_output": "Video clip",
        "direct-action-shot-list": False,
        "direct-chispa": True,
        "direct-chispa-move": requested_move,
    })
else:
    if requested_move:
        st.info("Your current render is still open. Use Chispa after checking this render.")
    if job and job["model"] == CLIP_MODEL and (job.get("requested_seconds") or job["backend"] == SEEDANCE_LABEL):
        st.session_state.setdefault("direct_create_output", "Video clip")
kind = st.radio("Output", ("Image", "Video clip"), horizontal=True, key="direct_create_output")
is_image = kind == "Image"
workflow_kind = "image" if is_image else "video"
backends = ("ComfyUI", "Replicate") if is_image else ("ComfyUI", "Replicate", SEEDANCE_LABEL)
default_backend = SEEDANCE_LABEL if SEEDANCE_LABEL in backends and job and job["backend"] == SEEDANCE_LABEL else (
    "ComfyUI" if comfyui_ready(workflow_kind) else "Replicate"
)
backend = st.radio("Generation backend", backends, index=backends.index(default_backend), horizontal=True)
use_seedance = backend == SEEDANCE_LABEL
use_comfyui = backend == "ComfyUI"
use_modal = use_comfyui and modal_ready
reference_ready = use_comfyui and comfyui_ready("reference")
video_controls = (
    not is_image and use_comfyui and video_controls_ready("video")
    and (not reference_ready or video_controls_ready("reference"))
)
library_root = cast_library_root()
library_photos = saved_cast_photos(library_root) if library_root and reference_ready else {}
shot = None
shot_number = 0
cast_photos = dict(library_photos)
cast_permission = False
intimacy_permission = False
custom_shots = st.session_state.setdefault("custom_film_shots", {})
if not is_image:
    with st.expander("Last Train Out · 60-second action short"):
        if st.checkbox("Use this shot list", key="direct-action-shot-list"):
            shot_number = st.selectbox(
                "Shot", range(1, len(SHOTS) + 1),
                format_func=lambda number: f"{number}. {SHOTS[number - 1].title}",
            )
            shot = SHOTS[shot_number - 1]
            st.caption("Render the shots you want, record dialogue, then export a cut below.")
            if reference_ready:
                st.caption("Wan uses one starting frame per shot. For a shot with both leads, use a photo showing both of you.")
                for label in ("Your photo", "Co-star photo", "Both of you in one photo"):
                    upload = st.file_uploader(
                        label, type=["png", "jpg", "jpeg", "webp"], key=f"action-cast-{label}",
                        help="Uses your saved photo if you leave this empty." if label in library_photos else None,
                    )
                    if upload is not None:
                        cast_photos[label] = upload
            elif use_seedance:
                st.caption("Set the lead with a ModelArk portrait asset below.")
            else:
                st.caption("Select ComfyUI with a reference workflow to cast from photos.")
    if any(label in cast_photos for label in ("Co-star photo", "Both of you in one photo")):
        cast_permission = st.checkbox("My co-star agreed to use their likeness in this film.")
        if shot and shot.intimate:
            intimacy_permission = st.checkbox("My co-star agreed to this intimate scene and who can see it.")

if backend == "Replicate":
    st.caption("Each generation submits a paid Replicate prediction.")

if modal_ready:
    with st.expander("Recent renders", expanded=not job):
        if st.button("Refresh recent renders", key="direct-refresh-saved-clips"):
            load_recent_renders()
        if history_error := st.session_state.get("recent_render_error"):
            st.warning(history_error)
        if renders := st.session_state.get("recent_modal_renders"):
            selected_id = st.selectbox(
                "Render", renders, index=None, placeholder="Choose a render",
                format_func=lambda value: (
                    f"{'Saved' if renders[value].saved else 'Submitted'} "
                    f"{'image' if renders[value].image else 'clip'} · "
                    f"{datetime.fromtimestamp(renders[value].timestamp, timezone.utc):%b %d, %H:%M} UTC · {value[-6:]}"
                ),
            )
            if st.button("Open render", disabled=selected_id is None):
                open_recent_render(renders[selected_id])
                st.rerun()
        else:
            st.caption("New images and clips appear here after submission.")

prepared_reference = None
prepared_end = None
prepared_edit = None
end_image = None
reference_label = "No photo"
frame_size = None
frame_format = AUTO_FRAME
reference = None
reference_error = None
preserve_framing = True
check_reference = False
chispa_move = None
chispa_frame = None
if not is_image and not shot and st.checkbox("Use Lucía “Chispa” Reyes", key="direct-chispa"):
    moves = available_moves()
    if moves:
        chispa_move = st.selectbox("Breaking move", list(moves), key="direct-chispa-move")
        chispa_frame = moves[chispa_move]
        routine = st.selectbox("Movement", list(ROUNDS[chispa_move]), key=f"phrase-{chispa_move}")
        expression = st.selectbox(
            "Finishing expression", list(EXPRESSIONS), index=list(EXPRESSIONS).index(FINISH[chispa_move]),
            key=f"expression-{chispa_move}",
            help="The opening photo stays the same. The motion prompt describes how her face changes.",
        )
        st.info("This mode uses a still photo. For a six-step or a power move, "
                "[open Dance Studio](/dance?view=test) to check a motion reference first.")
        st.caption(ROUNDS[chispa_move][routine] + " " + EXPRESSIONS[expression])
        st.caption("Choose the move and expression before editing the prompt. Generate uses provider credits.")
        cue = chispa_frame.with_name("break.wav")
        if cue.is_file():
            with st.expander("Red Laces · original breakbeat"):
                st.caption("Eight counts at 96 BPM. Hit the pose on seven. The beat is a separate audio file.")
                st.audio(cue.read_bytes(), format="audio/wav", loop=True)
                st.download_button("Save beat", cue.read_bytes(), "Chispa-Red-Laces.wav", "audio/wav")
        if not (reference_ready and video_controls):
            st.image(str(chispa_frame), caption=f"Chispa · {chispa_move}", width=250)
        if not (reference_ready or use_seedance):
            reference_error = "Choose ComfyUI with a starting-image workflow or Seedance 2.5 to use Chispa’s photo."
            st.info(reference_error)
    else:
        reference_error = "Chispa’s starting frames are missing. Restore the studio assets or deselect the character."
        st.error(reference_error)
if is_image and use_comfyui and comfyui_ready("image_edit"):
    source_image = st.file_uploader("Image to edit (optional)", type=["png", "jpg", "jpeg", "webp"], key="direct-edit-image")
    if source_image is not None:
        try:
            prepared_edit = prepare_edit_reference(source_image)
        except VideoGenerationError as exc:
            reference_error = str(exc)
            st.error(reference_error)
        else:
            st.image(prepared_edit, caption="Source image", width=320)
image_kind = "image_edit" if prepared_edit else "image"
image_controls = is_image and use_comfyui and image_size_ready(image_kind)
if use_modal and is_image:
    st.caption("FLUX.2 Klein" if prepared_edit or image_controls else "FLUX.1 Schnell")
if reference_ready and not is_image:
    if chispa_frame:
        reference = chispa_frame
    elif shot:
        choices = ["No photo", *(label for label, photo in cast_photos.items() if photo)]
        reference_label = st.selectbox(
            "Starting frame", choices,
            index=choices.index(shot.reference) if shot.reference in choices else 0,
            key=f"action-reference-{shot_number}",
        )
        reference = cast_photos.get(reference_label)
    else:
        reference = st.file_uploader(
            "Starting image (optional)", type=["png", "jpg", "jpeg", "webp"],
            help="Use a photo that already shows the framing you want. Auto follows the photo’s orientation.",
        )
        if library_photos:
            reference_label = st.selectbox("Or use a saved cast photo", ["No photo", *library_photos])
            if reference is None and reference_label != "No photo":
                reference = library_photos[reference_label]
            elif reference is not None:
                reference_label = "Uploaded photo"
wan_14b = False
if use_modal and not is_image:
    if video_controls:
        model_choices = (WAN_14B_LABEL, WAN_5B_LABEL) if reference is not None else (WAN_5B_LABEL, WAN_14B_LABEL)
        wan_14b = st.selectbox(
            "Render model", model_choices, key="wan-model-with-photo" if reference is not None else "wan-model-from-text",
            help="14B supports up to 20 seconds. Clips longer than five seconds render in consecutive segments and export as one MP4.",
        ) == WAN_14B_LABEL
    else:
        st.caption(WAN_5B_LABEL)
if video_controls:
    with st.expander("Starting frame and render size", expanded=reference is not None):
        sizes = WAN_14B_VIDEO_SIZES if wan_14b else VIDEO_SIZES
        frame_format = st.selectbox(
            "Frame size", (AUTO_FRAME, *sizes),
            help="Auto uses the format in your prompt or the starting photo’s proportions.",
        )
        frame_size = sizes.get(frame_format)
        if reference is not None:
            crop = st.checkbox("Crop the photo to fill the frame", disabled=frame_format == AUTO_FRAME)
            preserve_framing = frame_format == AUTO_FRAME or not crop
            if use_modal:
                check_reference = st.checkbox(
                    "Preserve face and body", value=True,
                    help="Ask the model to preserve appearance and check the finished clip against the starting photo. "
                         "The worker can try one more take when it detects a change.",
                )
            try:
                prepared_reference, frame_size = prepare_wan_reference(
                    reference, frame_size, wan_14b=wan_14b, preserve_framing=preserve_framing,
                )
            except VideoGenerationError as exc:
                reference_error = str(exc)
                st.error(reference_error)
            else:
                st.image(prepared_reference, caption=f"Starting frame · {frame_size[0]} × {frame_size[1]}", width=320)
                if wan_14b:
                    end_image = st.file_uploader(
                        "Ending image (optional)", type=["png", "jpg", "jpeg", "webp"], key="wan-ending-image" if not chispa_move else f"wan-ending-chispa-{chispa_move}",
                        help="Guide the final pose with a second photo of the same subject and scene.",
                    )
                    if end_image is not None:
                        try:
                            prepared_end, _ = prepare_wan_reference(
                                end_image, frame_size, wan_14b=True, preserve_framing=preserve_framing,
                            )
                        except VideoGenerationError as exc:
                            reference_error = f"Ending image. {exc}"
                            st.error(reference_error)
                        else:
                            st.image(prepared_end, caption="Ending frame", width=320)


seedance_duration = 6
seedance_ratio = "16:9"
seedance_resolution = "720p"
seedance_image = None
seedance_ready = seedance_configured()
if use_seedance:
    if not seedance_ready:
        st.info("Add ARK_API_KEY in Railway to enable Seedance 2.5.")
    options = st.columns(3)
    seedance_duration = options[0].number_input(
        "Clip length in seconds", 4, 30, shot.seconds if shot else (5 if chispa_move else 6),
    )
    seedance_ratio = options[1].selectbox("Aspect ratio", ("16:9", "9:16"), index=1 if chispa_move else 0)
    seedance_resolution = options[2].selectbox("Seedance resolution", list(SEEDANCE_SIZES))
    estimate = seedance_duration * seedance_cost_per_second(seedance_resolution)
    st.caption(f"Estimated ${estimate:.2f} USD per render. BytePlus bills for actual usage.")
    seedance_image = chispa_frame or st.file_uploader(
        "Starting image (optional)", type=["png", "jpg", "jpeg", "webp"],
        help="Upload a composition without real human faces. A portrait asset uses the image as a guide.",
    )

default_prompt = shot.prompt if shot else ""
prompt_key = f"action-shot-prompt-{shot_number}" if shot else f"direct_prompt_{kind}"
if chispa_move:
    default_prompt = motion_prompt(chispa_move, routine, expression)
    prompt_key = f"direct-chispa-prompt-{chispa_move}-{routine}-{expression}"

with st.form("direct_create", enter_to_submit=not chispa_move):
    prompt = st.text_area(
        "Prompt", value=default_prompt, height=180, key=prompt_key,
        placeholder="Describe what to change and what to keep." if prepared_edit else None if is_image else (
            "A runner takes three steady steps. The camera tracks alongside in a full-body shot. "
            "Keep the runner’s head, hands, and shoes visible."
        ),
    )
    duration = 8
    ratio = "16:9"
    audio = True
    render_options = {}
    image_format = AUTO_FRAME
    seed_text = ""
    if image_controls:
        image_format = st.selectbox(
            "Frame format", (AUTO_FRAME, *IMAGE_SIZES),
            help="Auto uses the format in your prompt. Otherwise an edit follows the source photo and a new image is square.",
        )
    if backend == "Replicate":
        ratios = ("1:1", "16:9", "9:16", "4:3", "3:4") if is_image else ("16:9", "9:16")
        ratio = st.selectbox("Aspect ratio", ratios)
    portrait_asset = ""
    if use_seedance:
        duration, ratio = int(seedance_duration), seedance_ratio
        if not chispa_move:
            portrait_asset = st.text_input(
                "ModelArk lead image asset ID (optional)", max_chars=100,
                help="Use a verified image asset for a real-person lead.",
            )
            st.markdown(f"[ModelArk portrait setup]({SEEDANCE_PORTRAIT_GUIDE})")
        seed_text = st.text_input("Seed (optional)", placeholder="Random each time")
    if not is_image and not use_seedance:
        if video_controls:
            maximum = WAN_14B_EXTENDED_MAX_SECONDS if wan_14b else 12
            default_duration = 5 if chispa_move else (3 if wan_14b else (5 if use_modal else 8))
            duration = st.number_input(
                "Clip length in seconds", min_value=2, max_value=maximum,
                value=min(shot.seconds if shot else default_duration, maximum),
                key=f"wan-chispa-length-{maximum}" if chispa_move else f"wan-clip-length-{shot_number}-{maximum}",
                help=("Clips over five seconds use consecutive GPU renders. A total length in the prompt overrides this value."
                      if wan_14b else "A total clip length stated in the prompt sets the render duration."),
            )
        else:
            durations = (8, 6, 4)
            duration = st.selectbox(
                "Clip length in seconds", durations, index=durations.index(shot.seconds) if shot else 0,
                key=f"direct-clip-length-{shot_number}",
            )
        if not use_comfyui:
            audio = st.checkbox("Generate audio", value=True)
        if video_controls:
            with st.expander("Advanced render settings"):
                default_steps = WAN_14B_DEFAULT_STEPS if wan_14b else (24 if use_modal else 20)
                steps = st.slider(
                    "Sampling steps", 12, WAN_14B_STEPS if wan_14b else 32, default_steps,
                    help=("28 balances detail and render time. Choose 40 for more sampling."
                          if wan_14b else "More steps increase render time. Compare shots using the same seed."),
                )
                seed_text = st.text_input(
                    "Seed (optional)", value="341707" if chispa_move else "", placeholder="Random each time",
                    help="Keeping a fixed seed prevents automatic Wan retakes." if chispa_move and use_modal else None,
                )
                negative = st.text_area("Things to avoid (optional)")
                default_size = WAN_14B_LANDSCAPE_HD if wan_14b else WAN_LANDSCAPE_HD
                render_options = {"video_size": frame_size or default_size, "steps": steps, "negative_prompt": negative}
    if use_seedance:
        audio = st.checkbox("Generate audio", value=True)
    generate = st.form_submit_button("Generate", type="primary", disabled=(
        active or reference_error is not None or (use_seedance and not seedance_ready)
    ))

if generate and not active and not requested_move and reference_error is None:
    model = IMAGE_MODEL if is_image else CLIP_MODEL
    started = monotonic()
    requested_size = None
    render_prompt = prompt
    try:
        if not prompt.strip():
            raise VideoGenerationError("Enter a prompt before generating.")
        if reference_label in ("Co-star photo", "Both of you in one photo"):
            if not cast_permission:
                raise VideoGenerationError("Confirm your co-star agreed to this use of their likeness.")
            if shot and shot.intimate and not intimacy_permission:
                raise VideoGenerationError("Confirm your co-star agreed to this intimate scene and who can see it.")
        with st.spinner(f"Submitting to {backend}…"):
            if use_seedance:
                seed = secrets.randbelow(2**31)
                if seed_text.strip():
                    try:
                        seed = int(seed_text)
                        if not 0 <= seed < 2**31:
                            raise ValueError
                    except ValueError as exc:
                        raise VideoGenerationError("Use a whole-number seed from 0 to 2147483647.") from exc
                image = image_to_data_url(seedance_image, max_bytes=1_500_000)
                if seedance_image is not None and not image:
                    raise VideoGenerationError("The starting image could not be prepared.")
                requested_size = seedance_frame_size(seedance_resolution, ratio)
                prediction = SeedanceVideoClient().create_prediction(
                    prompt, seed=seed, duration=duration, image=image, generate_audio=audio, ratio=ratio,
                    resolution=seedance_resolution, portrait_asset=portrait_asset,
                )
            elif use_comfyui:
                seed = secrets.randbelow(2**31)
                if seed_text.strip():
                    try:
                        seed = int(seed_text.strip())
                        if not 0 <= seed < 2**53:
                            raise ValueError
                    except ValueError as exc:
                        raise VideoGenerationError("Use a whole-number seed from 0 to 9007199254740991.") from exc
                    if use_modal:
                        render_options["allow_retake"] = False
                if image_controls:
                    requested_format = direct_prompt_aspect(prompt) if image_format == AUTO_FRAME else image_format
                    if requested_format:
                        requested_size = IMAGE_SIZES[requested_format]
                        render_options["image_size"] = requested_size
                if video_controls:
                    if use_modal:
                        requested_size = render_options["video_size"]
                    requested_duration = direct_prompt_seconds(prompt)
                    if requested_duration is not None:
                        if not 2 <= requested_duration <= maximum:
                            raise VideoGenerationError(f"This model supports clips from 2 to {maximum} seconds. Your prompt asks for {requested_duration}.")
                        duration = requested_duration
                    if frame_format == AUTO_FRAME and (requested_format := direct_prompt_aspect(prompt)):
                        requested_size = wan_aspect_size(requested_format, wan_14b=wan_14b)
                        render_options["video_size"] = requested_size
                        if reference is not None:
                            prepared_reference, _ = prepare_wan_reference(
                                reference, requested_size, wan_14b=wan_14b, preserve_framing=True,
                            )
                        if end_image is not None:
                            prepared_end, _ = prepare_wan_reference(
                                end_image, requested_size, wan_14b=True, preserve_framing=True,
                            )
                if prepared_edit is not None or prepared_reference is not None:
                    photo = prepared_edit if prepared_edit is not None else prepared_reference
                    image = "data:image/jpeg;base64," + base64.b64encode(photo).decode("ascii")
                else:
                    image = image_to_data_url(reference, max_bytes=1_500_000)
                if reference is not None and not image:
                    raise VideoGenerationError("The starting image could not be prepared.")
                if use_modal:
                    render_options["save_image" if is_image else "save_clip"] = True
                    if not is_image:
                        render_options.update(check_face=check_reference, check_body=check_reference, record_stats=True)
                        if check_reference and image:
                            render_prompt = preserve_reference_appearance(prompt)
                if wan_14b:
                    render_options["wan_14b"] = True
                if prepared_end is not None:
                    render_options["end_image"] = "data:image/jpeg;base64," + base64.b64encode(prepared_end).decode("ascii")
                prediction = make_comfyui_client(kind=image_kind if is_image else workflow_kind).create_prediction(
                    render_prompt, seed=seed, duration=duration, image=image, **render_options,
                )
            else:
                prediction = submit_direct_generation(
                    ReplicateVideoClient(model=model), prompt, aspect_ratio=ratio,
                    duration=duration, generate_audio=audio,
                )
        job = {
            "backend": backend, "model": model, "prediction": prediction,
            "started": started, "requested_seconds": duration,
            "submitted_prompt": render_prompt,
        }
        if requested_size is not None:
            job["requested_size"] = requested_size
        if negative_prompt := render_options.get("negative_prompt"):
            job["submitted_negative_prompt"] = negative_prompt
        if shot:
            job["filename"] = f"last-train-out-{shot_number:02d}.mp4"
            job["shot_number"] = shot_number
        if use_comfyui or use_seedance:
            job["seed"] = seed
        if use_seedance:
            job["render_model"] = SEEDANCE_LABEL
        if use_modal and not is_image:
            job["render_model"] = WAN_14B_LABEL if wan_14b else WAN_5B_LABEL
        save_render_job(job)
        if use_comfyui and str(prediction.get("id", "")).startswith("fc-"):
            if use_modal:
                try:
                    remember_modal_render(prediction["id"], None if is_image else duration)
                    job["history_saved"] = True
                    st.session_state.pop("recent_modal_renders", None)
                except VideoGenerationError as exc:
                    job["history_warning"] = str(exc)
            st.rerun()
        if use_seedance:
            st.rerun()
    except (VideoGenerationError, OSError) as exc:
        st.error(str(exc))
        generate = False

if job:
    prediction = job["prediction"]
    prediction_id = prediction.get("id")
    job_backend = job.get("backend", "Replicate")
    modal_job = job_backend == "ComfyUI" and str(prediction_id).startswith("fc-")
    valid_render_id = modal_job and MODAL_RENDER_ID.fullmatch(prediction_id) is not None
    http_preview = valid_render_id and HTTP_RENDER_PREVIEW and not job.get("invalid_media")
    if http_preview:
        st.iframe(render_preview_html(prediction_id), height="content", alt="Current render")
    if prediction_id:
        st.caption(f"{job_backend} prediction {prediction_id}")
    if job_backend == SEEDANCE_LABEL and st.button("Close this render", key="close-seedance-render"):
        st.session_state.pop("direct_create_job", None)
        st.query_params.pop("render", None)
        st.rerun()
    if submitted_prompt := job.get("submitted_prompt"):
        with st.expander("Prompt used"):
            st.code(submitted_prompt, language=None)
            if submitted_negative := job.get("submitted_negative_prompt"):
                st.caption("Things to avoid")
                st.code(submitted_negative, language=None)
            if output_size := job.get("requested_size"):
                st.caption(f"Frame size · {output_size[0]} × {output_size[1]}")
            if job["model"] == CLIP_MODEL and job.get("requested_seconds"):
                st.caption(f"Clip length · {job['requested_seconds']} seconds")
    if warning := job.get("history_warning"):
        st.warning(warning)

    auto_check = active and (modal_job or job_backend == SEEDANCE_LABEL)
    if auto_check:
        show_render_progress(job, film_shots, inline_preview=http_preview)
    elif "data" not in job and prediction.get("status") not in {"failed", "canceled"}:
        check = not generate and st.button("Check render status", key="direct-check-job")
        if check or generate:
            with st.spinner("Checking the render…" if check else "Rendering on the selected backend…"):
                refresh_render(job, film_shots, wait=generate)
            if check and active and job["prediction"].get("status") in TERMINAL_STATUSES:
                st.rerun()
    if not http_preview and job["prediction"].get("status") in {"failed", "canceled"}:
        st.error(job["prediction"].get("error") or f"{job_backend} did not complete the prediction.")
    elif not auto_check and (error := job.get("check_error")):
        st.error(error)
    elif not auto_check and "data" not in job and job["prediction"].get("status") not in TERMINAL_STATUSES:
        st.info("Render submitted. Use Check render status to update this job.")
    if "data" in job:
        if warning := job["prediction"].get("warning"):
            st.warning(warning)
        if warning := job.get("film_warning"):
            st.warning(warning)
        if job["model"] == IMAGE_MODEL:
            if not http_preview:
                st.image(job["data"])
                st.download_button("Download image", job["data"], "silver-screen.png", "image/png")
            if job["prediction"].get("archived"):
                st.caption("Saved in your studio")
        else:
            filename = job.get("filename", "silver-screen.mp4")
            blocked = job.get("studio_rejected") or rejected(job["data"])
            if blocked:
                st.warning("Rejected in Dance Studio. You can keep the original for inspection. "
                           "Replace the take before using it in a film.")
            if not http_preview:
                if not blocked:
                    st.info("Render complete. Review the picture and movement before using it.")
                st.video(job["data"], format="video/mp4")
            if review := job["prediction"].get("hand_review"):
                if message := hand_review_message(review):
                    (st.warning if review.get("status") == "possible_loss" else st.caption)(message)
            if review := job["prediction"].get("face_review"):
                if not http_preview and (message := face_review_message(review)):
                    (st.warning if review.get("status") != "matched" else st.caption)(message)
            if review := job["prediction"].get("body_review"):
                if not http_preview and (message := body_review_message(review)):
                    (st.warning if review.get("status") != "tracked" else st.caption)(message)
            if not blocked and needs_reference_review(job) and st.button("Use this take", key=f"reference-review-{prediction_id}"):
                job["reference_reviewed"] = True
                retain_film_shot(job, film_shots, job.get("finished_data", job["data"]))
                st.rerun()
            if seconds := job.get("requested_seconds") or job.get("actual_seconds"):
                elapsed = job.get("elapsed_seconds")
                timing = f" · ready in {elapsed:.1f} seconds" if elapsed is not None else ""
                st.caption(f"{seconds:g}-second clip{timing}")
            seed = (job["prediction"].get("face_review") or job["prediction"].get("hand_review") or {}).get("selected_seed", job.get("seed"))
            if seed is not None:
                st.caption(f"Seed {seed}")
            if render_model := job.get("render_model"):
                st.caption(render_model)
            stats = job["prediction"].get("render_stats")
            if isinstance(stats, dict) and stats:
                # An archived dance job may carry just model and worker time.
                # Only label a picture size and cadence that were measured.
                with st.expander("Render benchmark"):
                    timing = job["prediction"].get("timing") or stats
                    if isinstance(stats.get("model"), str):
                        st.text(stats["model"][:80])
                    if all(type(timing.get(k)) in (int, float) for k in ("width", "height", "fps")):
                        st.write(f'{timing["width"]} × {timing["height"]} · {timing["fps"]:g} fps')
                    if stats.get("native_format") in ("unverified", "mismatch"):
                        st.warning("Native format needs inspection before use.")
                    if type(stats.get("segments")) is int:
                        st.caption(f'{stats["segments"]} render segment(s)')
                    if type(stats.get("gpu_worker_seconds")) in (int, float):
                        st.write(f'{stats["gpu_worker_seconds"]:.1f}s GPU worker time')
                    if isinstance(stats.get("gpus"),list):
                        st.text(", ".join(g for g in stats["gpus"] if isinstance(g,str))[:120])
                    st.caption(f"{len(job['data']) / 1024**2:.2f} MiB MP4")
            if job_backend == SEEDANCE_LABEL and (metrics := job["prediction"].get("metrics")):
                if "providerSeconds" in metrics:
                    st.caption(f"BytePlus task time · {metrics['providerSeconds']}s")
                if "estimatedCostUsd" in metrics:
                    st.caption(f"Estimated usage from BytePlus tokens · ${metrics['estimatedCostUsd']:.2f} USD")
            if job["prediction"].get("archived"):
                st.caption("Saved in your studio")
            if not http_preview:
                st.download_button("Download original clip", job["data"], filename, "video/mp4")

            with st.expander("Record dialogue and export this clip"):
                samples = saved_clone_samples(library_root) if library_root and voice_clone_ready() else {}
                st.caption("Set when each line should start in this clip.")
                with st.form(f"finish-clip-{prediction_id}"):
                    recordings = []
                    cloned_lines = []
                    for label, start in (("Your voice", 0.0), ("Co-star voice", 1.0)):
                        line = ""
                        language = "English"
                        if label in samples:
                            line = st.text_area(
                                f"Type a new line for {label.lower()}", max_chars=300,
                                help="A typed line uses this voice clone in place of a recording for this speaker.",
                            ).strip()
                            language = st.selectbox(f"Language for {label.lower()}", list(LANGUAGES))
                        recorded = st.audio_input(f"Record {label.lower()}")
                        uploaded = st.file_uploader(
                            f"Or upload {label.lower()}", type=["wav", "m4a", "mp3", "aac", "ogg", "webm"],
                        )
                        offset = st.number_input(f"{label} start (seconds)", min_value=0.0, value=start, step=0.1)
                        take = recorded if recorded is not None else uploaded
                        takes = saved_voice_takes(library_root, label) if library_root else {}
                        saved = st.selectbox(f"Saved take for {label.lower()}", list(takes), index=None) if takes else None
                        if line:
                            cloned_lines.append((label, language, line, offset))
                        elif saved is not None:
                            recordings.append((takes[saved], offset))
                        elif take is not None:
                            recordings.append((take.getvalue(), offset))
                    voice_permission = "Co-star voice" not in samples or st.checkbox(
                        "My co-star approved using their cloned voice for these lines."
                    )
                    preserve_audio = st.checkbox("Keep background audio under dialogue", value=True)
                    smooth_clip = st.checkbox(
                        "Export at 48 fps", help="Repeats source frames as needed to preserve hands and other fine detail.",
                    )
                    finish = st.form_submit_button("Preview edited clip", disabled=blocked)
                if finish:
                    try:
                        if not voice_permission and any(line[0] == "Co-star voice" for line in cloned_lines):
                            raise VideoGenerationError("Confirm your co-star approved this use of their cloned voice.")
                        with st.spinner("Mixing audio and preparing the edit…"):
                            tracks = [(take.read_bytes() if isinstance(take, Path) else take, offset)
                                      for take, offset in recordings]
                            for label, language, line, offset in cloned_lines:
                                tracks.append((render_cloned_line(label, language, line), offset))
                            job["finished_data"] = finish_direct_clip(
                                job["data"], tracks, smooth=smooth_clip, preserve_audio=preserve_audio,
                            )
                        retain_film_shot(job, film_shots, job["finished_data"])
                    except (VideoGenerationError, VoiceStudioError, OSError, SubprocessError) as exc:
                        st.error(str(exc))
                if not blocked and "finished_data" in job:
                    st.video(job["finished_data"], format="video/mp4")
                    st.download_button(
                        "Download edited clip", job["finished_data"], f"{Path(filename).stem}-edited.mp4", "video/mp4",
                    )
            if st.button("Add clip to custom film", disabled=needs_reference_review(job)):
                clip = job.get("finished_data", job["data"])
                clip_id = f"{job_backend}:{prediction_id}"
                previous = custom_shots.get(clip_id)
                used = sum(len(item["data"]) for key, item in custom_shots.items() if key != clip_id)
                if used + len(clip) > FILM_LIMIT:
                    st.error("The film workspace is full. Remove a clip before adding another.")
                else:
                    name = previous["name"] if previous else f"Clip {len(custom_shots) + 1} · {prediction_id}"
                    seconds = job.get("requested_seconds") or int(round(job.get("actual_seconds") or 4))
                    custom_shots[clip_id] = {"name": name, "data": clip, "seconds": max(1, seconds)}
                    current_order = st.session_state.get("custom_film_clip_order")
                    if previous is None and current_order is not None:
                        st.session_state["custom_film_clip_order"] = [*current_order, clip_id]
                    st.session_state.pop("custom_film_export", None)
                    st.success("Clip added to your custom film.")

        if valid_render_id:
            image_result = job["model"] == IMAGE_MODEL
            media_label = "image" if image_result else "clip"
            with st.popover(f"Delete {media_label}"):
                st.write(f"Remove this {media_label} from Silver Screen?")
                if st.button(f"Delete this {media_label}", key=f"delete-render-{prediction_id}"):
                    try:
                        delete_modal_render(prediction_id, image=image_result)
                    except VideoGenerationError as exc:
                        st.error(str(exc))
                    else:
                        if HTTP_RENDER_PREVIEW:
                            clear_render_preview()
                        st.session_state.pop("direct_create_job", None)
                        st.session_state.pop("recent_modal_renders", None)
                        st.query_params.pop("render", None)
                        st.query_params.pop("render_seconds", None)
                        st.session_state["media_delete_notice"] = f"{media_label.capitalize()} deleted."
                        st.rerun()

with st.expander("Recover a Modal render"):
    with st.form("recover-modal-render"):
        previous_id = st.text_input("ComfyUI prediction ID", placeholder="fc-…").strip()
        recover = st.form_submit_button("Find render", disabled=active)
    if recover:
        if not MODAL_RENDER_ID.fullmatch(previous_id):
            st.error("Enter the full ComfyUI prediction ID shown after submitting the render.")
        else:
            save_render_job(recover_modal_job(previous_id))
            st.rerun()

if use_seedance or (job and job["backend"] == SEEDANCE_LABEL):
    with st.expander("Recover a Seedance render"):
        with st.form("recover-seedance-render"):
            task_id = st.text_input("BytePlus task ID", placeholder="cgt-…").strip()
            recover_seedance = st.form_submit_button("Find Seedance render", disabled=active)
        if recover_seedance:
            if not SEEDANCE_TASK_ID.fullmatch(task_id):
                st.error("Enter the full BytePlus task ID beginning with cgt-.")
            else:
                save_render_job(recover_seedance_job(task_id))
                st.rerun()


if not is_image and (shot or film_shots):
    with st.expander("Export Last Train Out", expanded=bool(film_shots)):
        st.caption("Choose the shots to include. Silver Screen cuts them in story order and trims the final shot to fit.")
        with st.form("action-film-export"):
            selected = st.multiselect(
                "Shots to include", sorted(film_shots), default=sorted(film_shots),
                format_func=lambda number: f"{number}. {SHOTS[number - 1].title}",
            )
            runtime = st.number_input("Film runtime (seconds)", min_value=1, max_value=12 * len(SHOTS), value=60)
            canvas = st.selectbox("Export frame size", list(FILM_CANVASES))
            smooth_film = st.checkbox("Export at 48 fps", value=False, key="smooth-action-film", help="Keeps the original motion and repeats source frames as needed.")
            export = st.form_submit_button("Export film", disabled=not film_shots)
        if any(rejected(clip) for clip in (film_shots[number] for number in selected)):
            st.session_state.pop("action_film_export", None)
            st.warning("Deselect the rejected original or choose a replacement before exporting.")
            export = False
        if export:
            try:
                with st.spinner("Assembling your film…"):
                    cut = assemble_direct_film([film_shots[number] for number in sorted(selected)], runtime,
                                               smooth=smooth_film, canvas=FILM_CANVASES[canvas])
                st.session_state["action_film_export"] = cut
            except (VideoGenerationError, OSError, SubprocessError) as exc:
                st.error(str(exc))
        if cut := st.session_state.get("action_film_export"):
            st.video(cut, format="video/mp4")
            st.download_button("Download film", cut, "last-train-out.mp4", "video/mp4")

if not is_image and custom_shots:
    with st.expander("Export your custom film", expanded=True):
        st.caption("Clips play in the order selected below. Deselect and reselect a clip to move it to the end.")
        default_order = list(custom_shots) if "custom_film_clip_order" not in st.session_state else None
        selected = st.multiselect("Clips in playback order", list(custom_shots), default=default_order,
                                  format_func=lambda key: custom_shots[key]["name"], key="custom_film_clip_order")
        seconds = sum(custom_shots[key]["seconds"] for key in selected)
        with st.form("custom-film-export"):
            runtime = st.number_input("Custom film runtime (seconds)", min_value=1, value=max(1, seconds))
            canvas = st.selectbox("Custom film frame size", list(FILM_CANVASES))
            smooth_film = st.checkbox("Export custom film at 48 fps", help="Keeps the original motion and repeats source frames as needed.")
            export = st.form_submit_button("Export custom film", disabled=not selected)
        if any(rejected(clip) for clip in (custom_shots[number]["data"] for number in selected)):
            st.session_state.pop("custom_film_export", None)
            st.warning("Deselect the rejected original or choose a replacement before exporting.")
            export = False
        if export:
            try:
                with st.spinner("Assembling your custom film…"):
                    cut = assemble_direct_film([custom_shots[key]["data"] for key in selected], runtime,
                                               smooth=smooth_film, canvas=FILM_CANVASES[canvas])
                st.session_state["custom_film_export"] = cut
            except (VideoGenerationError, OSError, SubprocessError) as exc:
                st.error(str(exc))
        if cut := st.session_state.get("custom_film_export"):
            st.video(cut, format="video/mp4")
            st.download_button("Download custom film", cut, "silver-screen-film.mp4", "video/mp4")
        if len(selected) < len(custom_shots) and st.button("Remove unselected clips from the custom film"):
            for key in set(custom_shots) - set(selected):
                del custom_shots[key]
            st.session_state.pop("custom_film_export", None)
            st.rerun()
