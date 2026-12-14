"""On-demand private comparisons of actual decoded frames. No global media cache."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .dance_review import review_summary
from .dance_temporal import _input, _probe


def comparisons(report):
    """Show the longest affected interval per check, with the face first."""
    summary = review_summary(report)
    longest = {}
    for event in summary["issues"]:
        if "first_frame" not in event:
            continue
        a = event["first_frame"]
        b = event.get("end_frame", a+1)
        if not 0 <= a < b <= summary["frames"]:
            continue
        code = event["code"]
        if code in longest and longest[code]["length"] >= b-a:
            continue
        longest[code] = dict(code=code, first=a, last=b-1, length=b-a, focus=(a+b-1)//2)
    return sorted(longest.values(), key=lambda item: (
        item["code"] != "identity_drift", -item["length"], item["first"], item["code"]))


def picture(clip, frame):
    """Match inspection's zero-based presentation order, including B-frames."""
    with TemporaryDirectory(prefix="studio-frame-") as folder:
        path = Path(folder, "original.mp4")
        path.write_bytes(clip)
        info = _probe(path)
        if type(frame) is not int or not 0 <= frame < info.frames:
            raise ValueError("Frame outside recording.")
        # Count output pictures from frame zero, never seek to a preceding keyframe.
        edge = min(720, max(info.width, info.height))
        filters = (f"select='eq(n,{frame})',scale={edge}:{edge}:force_original_aspect_ratio=decrease,"
                   "setsar=1")
        image = subprocess.run([
            "ffmpeg", "-v", "error", "-nostdin", "-xerror", "-threads", "2", *_input(path),
            "-map", "0:v:0", "-an", "-sn", "-dn", "-filter_threads", "1", "-vf", filters,
            "-map_metadata", "-1", "-frames:v", "1", "-fps_mode", "passthrough",
            "-threads", "1", "-c:v", "png", "-f", "image2pipe", "pipe:1"
        ], timeout=60, check=True, capture_output=True).stdout
        if not image.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("Frame unavailable.")
        return image


def render_comparison(clip, report, anchor, *, key, reference=None, offset=0):
    """Display the submitted picture, private identity and optional matched motion."""
    import streamlit as st

    spans = comparisons(report)
    if not spans or report["frames"] < 2:
        return
    scope = sha256(key.encode()).hexdigest()
    with st.expander("Compare flagged frames"):
        st.caption("Choose a check to jump to its longest flagged interval. "
                   "Frame numbers match the player, starting at 1.")
        select = st.selectbox("Check to review", range(len(spans)), key="reason_"+scope,
            format_func=lambda i: f'{spans[i]["code"].replace("_"," ").capitalize()} · '
                                  f'{spans[i]["first"]+1}–{spans[i]["last"]+1}')
        focus = spans[select]
        frame = st.slider("Frame in player", 1, report["frames"], value=focus["focus"]+1,
                          key=f"frame_{scope}_{select}")-1
        elapsed = frame/report["fps"]
        entry = (scope, frame)
        if st.button("Show this frame", key="show_"+scope):
            st.session_state.pop("dance_comparison", None)
            try:
                with st.spinner("Decoding the original picture…"):
                    sample = picture(clip, frame)
                    motion = None
                    if reference is not None:
                        video, evidence = reference
                        position = round((offset+elapsed)*evidence["fps"])
                        if 0 <= position < evidence["frames"]:
                            motion = picture(video, position)
                st.session_state["dance_comparison"] = (entry, sample, motion)
            except (ValueError, OSError, subprocess.SubprocessError):
                st.warning("Couldn’t decode this comparison. Review the original in the player.")
        cached = st.session_state.get("dance_comparison")
        if not cached or cached[0] != entry:
            return
        pictures = [(cached[1], f"Frame {frame+1} · {elapsed:.3f} s")]
        if cached[2]:
            pictures.append((cached[2], f"Motion reference · {offset+elapsed:.3f} s"))
        if anchor:
            pictures.append((anchor, "Selected identity photo"))
        for cell, (data, caption) in zip(st.columns(len(pictures)), pictures):
            cell.image(data, caption=caption, width="stretch")
