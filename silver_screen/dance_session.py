"""Private session orchestration. No remote calls when opening a project."""
from __future__ import annotations

import math
from hashlib import sha256
from html import escape
from typing import Any

from .modal_clip_archive import MODAL_RENDER_ID


def isolate_take(sheet: dict, index: int) -> dict:
    """Rebase only motion and verification times for an independent driver.

    The planned prompt contains take-local accents and the acting arc of the
    whole round. Keep it intact. Final assembly uses the original sheet.
    """
    take = sheet["takes"][index]
    start, end = take["start"], take["end"]
    fps = sheet["fps"]
    duration = round((end-start)*fps) / fps
    shots = [dict(s, start=round((s["start"]-start)*fps)/fps, end=round((s["end"]-start)*fps)/fps)
             for s in sheet["shots"] if start <= s["start"] < end]
    if not shots or shots[0]["start"] != 0 or shots[-1]["end"] != duration:
        raise ValueError("Incomplete take.")
    music = {k: [round(t-start, 6) for t in sheet["music"].get(k, []) if start <= t < end]
             for k in ("beats", "downbeats", "accents")}
    music["bpm"] = sheet["music"]["bpm"]
    music["confidence"] = sheet["music"].get("confidence", 0)
    active = sum(s["end"]-s["start"] for s in shots if s["active"])
    return dict(takes=[dict(take, start=0., end=duration)], shots=shots, music=music, fps=fps,
                duration=duration, size=sheet["size"], require_identity=sheet["require_identity"],
                closing_face=sheet["closing_face"] and index == len(sheet["takes"])-1,
                # A planned, motionless final hold is not a failed reference.
                minimum_activity=.85 * active/duration, routine_offset=start)


def new_work(uid: str, audio: bytes) -> dict[str, Any]:
    return dict(id=uid, jobs={}, candidates={}, accepted={}, qc={}, audio=audio, attempt=0, sources={})


def bind_source(work, index, video, driver):
    """Replace one source only. Never lose a pending job or reuse its approval."""
    digest = sha256(video).hexdigest()
    if driver[0].get("digest") != digest:
        raise ValueError("Inspection belongs to a different clip.")
    old = work["sources"].get(index)
    if old and old[2] == digest:
        return
    if index in work["jobs"]:
        raise ValueError("Check or detach the running job before changing its reference.")
    work["sources"][index] = video, driver, digest
    for name in ("accepted", "candidates"):
        work[name].pop(index, None)
    work.pop("master", None)
    work["attempt"] += 1


def receipt(job, duration):
    """After spawn, a missing archive receipt must never trigger a retry."""
    if not isinstance(job, str) or not MODAL_RENDER_ID.fullmatch(job):
        return None
    from .modal_renderer import remember_modal_render
    seconds = math.ceil(duration)
    if not 2 <= seconds <= 20:
        return False  # No matching duration in the legacy receipt format.
    try:
        remember_modal_render(job, seconds)
    except Exception:
        return False
    return True


def timeline(sheet, state=None):
    """Accessible visual cue sheet. No image bytes, personal data or scripts."""
    state = state or {}
    accepted, jobs = state.get("accepted", {}), state.get("jobs", {})
    sources = state.get("sources", {})
    bands, rows = [], []
    for i, take in enumerate(sheet["takes"]):
        duration = take["end"]-take["start"]
        status = ("Pending" if i in jobs else "Accepted" if i in accepted else
                  "For review" if i in state.get("candidates", {}) else
                  ("Checked" if sources[i][1][0]["passed"] else "Flagged") if i in sources
                  else "Planned")
        color = {"Accepted":"#69c7aa","Pending":"#f4c96d","Flagged":"#ed9584",
                 "For review":"#95bbff","Checked":"#93d4e5"}.get(status, ("#edbb73","#f8d5a1")[i%2])
        name = " → ".join(dict.fromkeys(take["moves"]))
        bands.append(f'<i style="flex:{duration};background:{color};height:7px"></i>')
        rows.append(f'<div class="ss-take"><span>{i+1:02d}</span><b>{escape(name)}</b>'
                    f'<span>{take["start"]:g}–{take["end"]:g} s</span>'
                    f'<small style="color:{color}">{status}</small></div>')
    width, height = sheet["size"]
    return f"""<section class="ss-board" aria-label="Take plan">
      <style>.ss-board{{background:#142132;color:#f6f5ef;border-radius:16px;padding:18px;margin:4px 0}}
      .ss-take{{font:14px/1.4 system-ui;display:grid;grid-template-columns:1.5em 1fr auto 5.8em;
        gap:6px;align-items:center;padding:10px 0;border-bottom:1px solid #304055}}
      .ss-take:last-child{{border:0;padding-bottom:2px}}.ss-take span{{color:#c1ccda;font-variant-numeric:tabular-nums}}
      .ss-take small{{text-align:right}}.ss-board header{{font:600 13px/1.5 system-ui;color:#f4d8a2}}
      @media(max-width:460px){{.ss-board{{padding:14px}}.ss-take{{font-size:13px;grid-template-columns:1.3em 1fr auto}}
      .ss-take small{{grid-column:2 / span 2;text-align:left}}}}</style>
      <header>{width} × {height} &nbsp;·&nbsp; {sheet['fps']} fps target &nbsp;·&nbsp; {sheet['duration']:g} seconds</header>
      <div aria-hidden="true" style="display:flex;overflow:hidden;border-radius:5px;gap:3px;margin:13px 0 4px">{''.join(bands)}</div>
      {''.join(rows)}</section>"""
