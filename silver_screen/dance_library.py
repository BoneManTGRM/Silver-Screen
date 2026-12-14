"""Read saved studio takes without scheduling a worker or creating a share link.

Only explicit archive actions access Modal. Keep at most one original in the
owner's Streamlit session, never in a process-wide cache. The archive includes
Direct Create clips, so only a known worker sidecar identifies a dance run.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import streamlit as st

from . import modal_clip_archive as archive
from .dance_quarantine import rejected
from .dance_trials import MODELS
from .modal_renderer import modal_configured

_INDEX = "dance_library_index"
_PREVIEW = "dance_library_preview"


@dataclass(frozen=True)
class _Take:
    render_id: str
    original: bytes
    picture: str
    worker: str
    rejected: bool = False
    native_format: str = ""


def selected_take_id() -> str | None:
    """Identify the open preview so a rerun can keep its inspection in sync."""
    take = st.session_state.get(_PREVIEW)
    return take.render_id if take else None


def _volume():
    import modal
    return modal.Volume.from_name(archive.CLIPS_VOLUME)


def _worker(volume, render_id: str) -> tuple[str, str, str]:
    # Older archives can lack sidecars. Never render arbitrary provider text,
    # prompts, paths, or the unfiltered contents of the sidecar.
    try:
        stats = archive.read_saved_reviews(volume, render_id).get("render_stats", {})
    except Exception:
        return "", "", ""
    model = stats.get("model")
    if model not in MODELS:
        return "", "", ""
    parts = [model]
    seed = stats.get("seed")
    if type(seed) is int and 0 <= seed < 2**64:
        parts.append(f"Seed {seed}")
    seconds = stats.get("gpu_worker_seconds")
    if type(seconds) in (int, float) and 0 < seconds < 86400:
        parts.append(f"{seconds:.1f} s on worker")
    memory = stats.get("observed_peak_mib")
    if type(memory) is int and 0 < memory < 2**24:
        parts.append(f"{memory:,} MiB sampled peak")
    native = stats.get("native_format")
    expected, fps = stats.get("target_frames"), stats.get("target_fps")
    if type(expected) is int and 0 < expected <= 14400 and type(fps) is int and 0 < fps <= 120:
        parts.append(f"Target {expected} frames at {fps} fps")
    return model, " · ".join(parts), native if native in ("matched", "mismatch", "unverified") else ""


def _recent() -> dict[str, str]:
    volume = _volume()
    # Bound the number of sidecar requests. A saved video without a model
    # label remains recoverable. No video bytes are fetched during listing.
    clips = [item for item in archive.latest_renders(volume, limit=100) if not item.image][:20]
    dance, others = {}, {}
    for entry in clips:
        model = _worker(volume, entry.render_id)[0] if entry.saved else ""
        stamp = datetime.fromtimestamp(entry.timestamp, timezone.utc).strftime("%d %b %Y %H:%M")
        label = model or ("Video" if entry.saved else "Submitted")
        group = dance if model else others
        group[entry.render_id] = f"{label} · {stamp} UTC · {entry.render_id[-6:]}"
    return dance | others


def _picture(data: bytes) -> str:
    """Measure the stored file, independent of any requested render preset."""
    from .dance_temporal import _input, _probe

    with TemporaryDirectory(prefix="take-") as folder:
        path = Path(folder, "original.mp4")
        path.write_bytes(data)
        video = _probe(path)
        audio = subprocess.run(
            ["ffprobe", "-v", "error", *_input(path), "-select_streams", "a:0",
             "-show_entries", "stream=channels", "-of", "csv=p=0"],
            capture_output=True, check=True, timeout=15,
        ).stdout.strip()
    sound = {b"": "Silent", b"1": "Mono", b"2": "Stereo"}.get(audio, "Audio")
    return (f"{video.width} × {video.height} · {video.fps:g} fps · "
            f"{video.frames} frames · {video.frames / video.fps:.3f} s · {sound}")


def _open(render_id: str) -> _Take | None:
    if not archive.MODAL_RENDER_ID.fullmatch(render_id):
        raise ValueError("Invalid render ID.")
    volume = _volume()
    if archive.media_was_deleted(volume, render_id):
        return None
    try:
        data = archive.read_saved_clip(volume, render_id)
    except FileNotFoundError:
        return None
    if data[4:8] != b"ftyp":
        return None
    flagged = rejected(data, render_id=render_id, volume=volume)
    try:
        picture = _picture(data)
    except (OSError, ValueError, KeyError, ImportError, subprocess.SubprocessError):
        # Failed timing verification should disable inspection, but preserve
        # recovery of the original (for instance, older variable-rate files).
        picture = ""
    _, worker, native = _worker(volume, render_id)
    return _Take(render_id, data, picture, worker, flagged, native)


def _clear():
    st.session_state.pop(_PREVIEW, None)


def render_library() -> bytes | None:
    """Return original MP4 bytes only on an explicit inspection request."""
    st.subheader("Saved takes")
    st.caption("Open a private copy, download the original or inspect its frames. "
               "These actions never start a render.")
    if not modal_configured():
        _clear()
        st.session_state.pop(_INDEX, None)
        st.info("The private archive is unavailable here. Use Inspect and repair with a local MP4.")
        return None
    # A player link preselects only a valid private ID. Never contact Modal
    # just because someone opened the link or the phone restored a tab.
    linked = st.query_params.get("take", "") if st.query_params.get("view") == "saved" else ""
    if not archive.MODAL_RENDER_ID.fullmatch(linked):
        linked = ""
    mode = st.radio("Find a take", ["Recent clips", "Render ID"], index=1 if linked else 0,
                    horizontal=True, key="dance_library_mode"+linked, on_change=_clear)
    if mode == "Recent clips":
        refresh = "Refresh recent clips" if _INDEX in st.session_state else "Load recent clips"
        if st.button(refresh, key="dance_library_refresh"):
            _clear()
            st.session_state.pop(_INDEX, None)
            st.session_state.pop("dance_library_choice", None)
            try:
                with st.spinner("Looking up saved videos…"):
                    st.session_state[_INDEX] = _recent()
            except Exception:
                st.warning("Couldn’t list the archive. Try again or look up a render ID.")
        if _INDEX not in st.session_state:
            _clear()
            return None
        options = st.session_state[_INDEX]
        if not options:
            _clear()
            st.info("No recent videos found. Older clips can be opened by render ID.")
            return None
        st.caption("Up to 20 recent videos and submissions. Identified dance jobs appear first.")
        render_id = st.selectbox("Choose a clip", list(options), format_func=options.__getitem__,
                                 key="dance_library_choice", on_change=_clear)
    else:
        render_id = st.text_input("Private render ID", value=linked, placeholder="fc-…", max_chars=64,
                                  key="dance_library_id"+linked, on_change=_clear).strip()
        if not archive.MODAL_RENDER_ID.fullmatch(render_id):
            _clear()
            if render_id:
                st.warning("Enter the full fc- render ID without a link.")
            return None

    if selected_take_id() != render_id:
        _clear()
    player = os.getenv("SILVER_SCREEN_HTTP_RENDER_PREVIEW") == "1"
    if st.button("Open saved clip", type="primary", key="dance_library_open"):
        _clear()
        try:
            with st.spinner("Reading the original MP4…"):
                take = _open(render_id)
        except Exception:
            st.warning("Couldn’t read the archive. Check this ID again before starting another job.")
        else:
            if take is None:
                st.info("No saved MP4 found. The job might still be running, have failed or have been removed.")
            else:
                st.session_state[_PREVIEW] = take
    take = st.session_state.get(_PREVIEW)
    if take is None:
        if player:
            st.markdown(f"[Check this job in the private player](/renders/{render_id})")
        return None
    flagged = take.rejected or rejected(take.original)
    if flagged:
        st.error("Rejected for production. Keep this original for comparison or repair.")
    if take.native_format == "mismatch":
        st.warning("Native format mismatch. The rendered frames, timing or dimensions differ from the target.")
    elif take.native_format == "unverified":
        st.warning("The worker could not verify the native format. Check the original before use.")
    st.video(take.original, width=360)
    if take.picture:
        st.write(take.picture)
    else:
        st.warning("Frame timing could not be verified. Inspection is unavailable. You can still save the original.")
    if take.worker:
        st.caption(take.worker)
    if take.picture and not flagged:
        st.caption("Measured from the saved file. Review the footage before use. Earlier enhancement is unverified.")
    if player:
        st.markdown(f"[Open private player](/renders/{take.render_id})")
    st.download_button("Download original MP4", take.original, f"take-{render_id[-6:]}.mp4",
                       "video/mp4", key="dance_library_save", on_click="ignore")
    if st.button("Inspect this take", disabled=not take.picture, key="dance_library_inspect"):
        return take.original
    st.button("Close preview", key="dance_library_close", on_click=_clear)
    return None
