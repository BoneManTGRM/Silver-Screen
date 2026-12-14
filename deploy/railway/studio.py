"""Railway entry point for Streamlit and the private render viewer."""

import os

import streamlit as st

from pathlib import Path

from silver_screen import chispa
from silver_screen.private_cast import unlock
from silver_screen.render_preview import render_preview_routes
from silver_screen.studio_access import StudioAccess, take_key


# Keep the owner-only temporary directory alive for this server's lifetime.
_private_cast = unlock()
if _private_cast is not None:
    chispa.ASSETS = Path(_private_cast.name)
    if len(chispa.available_moves()) != len(chispa.MOVES):
        raise RuntimeError("Incomplete private cast.")
    print("Private cast authenticated. Four dance frames, portrait and beat ready.", flush=True)

    # Local readiness only. No images, scores or model features leave the process.
    try:
        from silver_screen.dance_studio import photo_ready
        pair_ready = all([photo_ready(chispa.available_moves()[name].read_bytes())
                          for name in ("Call-out", "Footwork")])
    except Exception:
        # An unavailable face model must not block unrelated studio features.
        pair_ready = False
    print("Dance photo preflight " + ("ready." if pair_ready else "unavailable."), flush=True)

os.environ["SILVER_SCREEN_HTTP_RENDER_PREVIEW"] = "1"
# This entry point always uses st.navigation. Streamlit otherwise discovers
# legacy filenames before the first session and shows a spurious "page not
# found" dialog on a cold direct link to /dance.
try:
    from streamlit.runtime.pages_manager import PagesManager
except ImportError:
    pass
else:
    if hasattr(PagesManager, "uses_pages_directory"):
        PagesManager.uses_pages_directory = False

app = StudioAccess(st.App("streamlit_app.py", routes=render_preview_routes), take_key())
