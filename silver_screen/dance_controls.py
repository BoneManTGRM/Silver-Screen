"""Selection and preparation for whole routines or separate performance takes."""
import math
from hashlib import sha256

import streamlit as st

from . import dance_session as session, dance_studio as studio


def _suggest(video, source, control, latest):
    from .dance_scout import scout

    if st.button("Find floorwork", key="find"+source):
        try:
            with st.spinner("Looking for moving shoes and low support at six samples per second…"):
                st.session_state["dance_picks"] = source, scout(video)
        except ValueError:
            st.warning("Automatic search couldn’t read this clip. Select a start manually.")
    key, picks = st.session_state.get("dance_picks", (None, []))
    if key != source:
        return
    if not picks:
        st.info("No clear moving floorwork found. Try a steady wide shot with hands and shoes visible.")
        return
    st.caption("Ranked by visible legs and movement near the floor. Select one for full inspection.")
    for i, pick in enumerate(picks):
        start = min(latest, round(pick["start"], 2))
        label = f'{start:.2f}–{start+3:.2f} s   ·   legs visible {pick["leg_coverage"]:.0%}'
        if st.button(label, key=f"pick{i}"+source):
            st.session_state[control] = start


def window(video, seconds, *, six=False, scope="routine"):
    """Never change the source for an existing approval in place."""
    source = sha256(video).hexdigest()
    if st.session_state.get("dance_source", (None,))[0] != source:
        try:
            duration = studio.reference_duration(video)
        except ValueError as error:
            st.error(str(error))
            st.stop()
        st.session_state["dance_source"] = (source, duration)
        st.session_state.pop("dance_window", None)
    duration = st.session_state["dance_source"][1]
    if duration + 1e-8 < seconds:
        st.error(f"Use at least {seconds:g} seconds. This recording has {duration:.2f} seconds.")
        st.stop()
    latest = math.floor((duration-seconds+1e-8)*100)/100
    control = "offset"+source+scope
    start = 0.
    if latest > 0:
        st.video(video, width=360)
        if six:
            _suggest(video, source, control, latest)
        start = st.slider("Start of six-step in seconds" if six else "Start in recording (seconds)",
                          0., latest, step=.01, key=control)
    frames = round(seconds*studio.FPS)
    st.caption(f"Selected {start:.2f}–{start+seconds:.2f} s · {frames} frames at 24 fps. "
               "The reference is silent. Only an approved render sends the selected motion and photo to the worker.")
    key = (source, start, frames, scope)
    if st.session_state.get("dance_window", (None,))[0] != key:
        label = "Check these three seconds" if six else "Prepare and inspect selection"
        if not st.button(label, type="primary", key="prepare"+control):
            st.stop()
        try:
            with st.spinner("Preparing the selected frames…"):
                clip = studio.prepare_reference(video, start, start+seconds)
        except ValueError as error:
            st.error(str(error))
            st.stop()
        st.session_state["dance_window"] = (key, clip)
    return st.session_state["dance_window"][1]


def confirm_switch(previous, token):
    """Never silently drop pending IDs or replace checked work on a settings edit."""
    pending = list(previous.get("jobs", {}).values())
    if not pending and not any(previous.get(k) for k in ("sources", "accepted", "candidates", "clips")):
        return
    st.warning("Changing inputs clears the current selections and reviews. "
               "Return to the previous inputs to keep working on them.")
    if pending:
        st.write("These jobs will keep running. Save the IDs to reconnect without rendering again.")
        for job in pending:
            st.code(job, language=None)
    if not st.button("Switch inputs and clear this workspace", key="reset_" + token):
        st.stop()
    saved = st.session_state.get("desk_history", [])
    st.session_state["desk_history"] = list(dict.fromkeys(
        j for j in pending + saved if isinstance(j, str) and session.MODAL_RENDER_ID.fullmatch(j)
    ))[:20]


def work(uid, audio):
    previous = st.session_state.get("dance_work", {})
    if previous.get("id") != uid:
        confirm_switch(previous, uid)
        st.session_state["dance_work"] = session.new_work(uid, audio)
    return st.session_state["dance_work"]


def select_take(sheet):
    labels = [f'{i+1}  ·  {s["start"]:g}–{s["end"]:g} s  ·  {", ".join(dict.fromkeys(s["moves"]))}'
              for i, s in enumerate(sheet["takes"])]
    return st.selectbox("Take to render or replace", range(len(labels)), format_func=labels.__getitem__)


def separate_reference(sheet, state, index):
    """Keep selected windows in this session when changing take or replacing one."""
    part = session.isolate_take(sheet, index)
    duration = part["duration"]
    prior = state["sources"].get(index)
    st.write(f'{duration:g} seconds · {", ".join(dict.fromkeys(part["takes"][0]["moves"]))}')
    for shot in part["shots"]:
        st.caption(shot["direction"])
    pending = index in state["jobs"]
    if prior and pending:
        st.caption("The reference is locked to the pending job. Check that job before replacing the motion.")
    if not prior or (not pending and st.toggle("Choose a different reference", key=f"replace_ref_{index}_{prior[2]}")):
        raw = st.file_uploader("Recording for this take", type=["mp4","mov"],
                               max_upload_size=120, key=f"take_ref_{index}")
        if not raw:
            st.stop()
        if prior:
            st.caption("Checking a new selection replaces this take only. Other accepted takes stay in place.")
        six = part["takes"][0]["moves"] == ["Six-step"] and duration == 3
        video = window(raw.getvalue(), duration, scope=f"take{index}", six=six)
        if not prior or sha256(video).hexdigest() != prior[2]:
            with st.spinner("Checking every frame of this take…"):
                driver = studio.inspect_driver(video, part)
            driver[0]["prepared_window"] = True
            session.bind_source(state, index, video, driver)
            st.rerun()
    video, driver, digest = state["sources"][index]
    return part, video, driver, f'{state["id"]}_{index}_{digest}'
