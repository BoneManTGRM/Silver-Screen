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


def selected_take_id() -> str | None:
    """Identify the open preview so a rerun can keep its inspection in sync."""
    take = st.session_state.get(_PREVIEW)
    return take.render_id if take else None


def _volume():
    import modal
    return modal.Volume.from_name(archive.CLIPS_VOLUME)


def _worker(volume, render_id: str) -> tuple[str, str]:
    # Older archives can lack sidecars. Never render arbitrary provider text,
    # prompts, paths, or the unfiltered contents of the sidecar.
    try:
        stats = archive.read_saved_reviews(volume, render_id).get("render_stats", {})
    except Exception:
        return "", ""
    model = stats.get("model")
    if model not in MODELS:
        return "", ""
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
    return model, " · ".join(parts)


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
    return _Take(render_id, data, _picture(data), _worker(volume, render_id)[1])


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
    mode = st.radio("Find a take", ["Recent clips", "Render ID"], horizontal=True,
                    key="dance_library_mode", on_change=_clear)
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
            return None
        options = st.session_state[_INDEX]
        if not options:
            st.info("No recent videos found. Older clips can be opened by render ID.")
            return None
        st.caption("Up to 20 recent videos and submissions. Identified dance jobs appear first.")
        render_id = st.selectbox("Choose a clip", list(options), format_func=options.__getitem__,
                                 key="dance_library_choice", on_change=_clear)
    else:
        render_id = st.text_input("Private render ID", placeholder="fc-…", max_chars=64,
                                  key="dance_library_id", on_change=_clear).strip()
        if not archive.MODAL_RENDER_ID.fullmatch(render_id):
            _clear()
            if render_id:
                st.warning("Enter the full fc- render ID without a link.")
            return None

    if selected_take_id() != render_id:
        _clear()
    if st.button("Open saved clip", type="primary", key="dance_library_open"):
        _clear()
        try:
            with st.spinner("Reading the original MP4…"):
                take = _open(render_id)
        except Exception:
            st.warning("Couldn’t read or verify this MP4. Check the archive and try again.")
            return None
        if take is None:
            st.info("No saved MP4 is available for this ID. If it’s still rendering, check back later.")
            return None
        st.session_state[_PREVIEW] = take
    take = st.session_state.get(_PREVIEW)
    if take is None:
        return None
    st.video(take.original, width=360)
    st.write(take.picture)
    if take.worker:
        st.caption(take.worker)
    st.caption("Measured from the saved file. Visual quality and any earlier enhancement remain unverified.")
    if os.getenv("SILVER_SCREEN_HTTP_RENDER_PREVIEW") == "1":
        st.markdown(f"[Open private player](/renders/{take.render_id})")
    st.download_button("Download original MP4", take.original, f"take-{render_id[-6:]}.mp4",
                       "video/mp4", key="dance_library_save", on_click="ignore")
    if st.button("Inspect this take", key="dance_library_inspect"):
        return take.original
    st.button("Close preview", key="dance_library_close", on_click=_clear)
    return None
