"""Safe projections of local production state for the private studio home."""
from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

from .modal_clip_archive import MODAL_RENDER_ID
from .runtime import RUN_ID_PATTERN


def session_clips(state):
    """Expose only valid archive IDs, never provider payloads or local paths."""
    seen = set()
    work = state.get("dance_work", {})
    trials = state.get("model_trial", {})
    direct = state.get("direct_create_job") or {}
    candidates = [("Direct Create", (direct.get("prediction") or {}).get("id"))]
    candidates.extend((f"Dance take {n+1}", job) for n, job in work.get("jobs", {}).items() if type(n) is int)
    candidates.extend(("Model trial", job) for job in trials.get("jobs", {}).values())
    candidates.extend(("Earlier job", job) for job in state.get("desk_history", []))
    for label, job in candidates:
        if isinstance(job, str) and MODAL_RENDER_ID.fullmatch(job) and job not in seen:
            seen.add(job)
            yield label, job


def project_rows(records):
    """Return public labels within the owner session. Never include a full manifest."""
    for item in records:
        run = item.get("runId")
        if not isinstance(run, str) or not RUN_ID_PATTERN.fullmatch(run):
            continue
        status = item.get("status")
        if status not in ("complete","partial","blocked","running","failed"):
            status = "unknown"
        brief = item.get("brief")
        title = brief.get("title") if isinstance(brief, dict) else None
        yield dict(id=run, title=title[:90] if isinstance(title, str) and title.strip() else run,
                   status=status, updated=str(item.get("updatedAt") or item.get("startedAt") or "")[:10])


def readiness():
    """Local file and configuration checks. Never contact a rendering endpoint."""
    from . import chispa, dance_captions, dance_models
    from .hand_review import MODEL_DIR
    from .modal_renderer import modal_configured, screenplay_writer_configured

    def verified(weights):
        for name, digest in weights.items():
            candidates = [directory / Path(name).name for directory in
                          (MODEL_DIR, Path.home()/".cache"/"silver-screen"/"dance")]
            try:
                if not any(p.is_file() and p.stat().st_size <= 42_000_000
                           and hashlib.sha256(p.read_bytes()).hexdigest() == digest for p in candidates):
                    return False
            except OSError:
                return False
        return True

    poses = chispa.available_moves()
    captions = dance_captions.capabilities()
    return [
        ("Chispa · standing and floor photos", all(move in poses for move in ("Call-out", "Footwork")), "Available"),
        ("FFmpeg and FFprobe", all(shutil.which(k) for k in ("ffmpeg","ffprobe")), "Installed"),
        ("Pose and hand models", verified(dance_models.MODELS), "Verified files"),
        ("Face comparison models", verified(dance_models.FACE_MODELS), "Verified files"),
        ("Local speech recognition", captions["whisper"], "Installed"),
        ("Caption burn-in", captions["burn_in"], "Installed"),
        ("Dance worker", modal_configured() or bool(os.getenv("SILVER_SCREEN_COMFYUI_URL")), "Configured"),
        ("Script writer", screenplay_writer_configured(), "Configured"),
    ]
