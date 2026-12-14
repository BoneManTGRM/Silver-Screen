"""Authenticated via the existing studio gateway. Keep uploads session-local."""
import json
import os
from hashlib import sha256

import streamlit as st

from silver_screen import chispa, dance_studio as studio, dance_tools as tools
from silver_screen.dance_identity import pair_signature, photo_for_take, validated_photo
from silver_screen.dance_stage import CAMERAS, ENVIRONMENTS
from silver_screen.dance_motion import MOVES
from silver_screen.dance_performance import COMBINATIONS, EXPRESSIONS


def show_report(report):
    st.caption(f'{report["frames"]} frames inspected · {report["active_fraction"]:.0%} estimated activity')
    for cue in report.get("footwork", []):
        st.caption(f'{cue["move"]} · {cue["supported_frames"]} of {cue["frames"]} frames '
                   'show a hand near shoe level with low hips.')
        if cue["visible_leg_fraction"] < .7:
            st.warning("Couldn’t track both legs reliably. Keep hips, knees and shoes visible.")
        elif not cue["confirmed"]:
            st.warning("Couldn’t verify moving feet with hand support. Check that the floor, "
                       "hands and shoes stay visible during the move.")
        if "leg_coverage" in cue:
            st.caption(f'Legs compared in {cue["leg_coverage"]:.0%} of frames. '
                       'Verify the step order and weight shifts at both speeds.')
    identity_review = report.get("identity_review")
    if identity_review and (identity_review.get("compared_frames") or
                            any(i["code"].startswith(("identity", "closing_face")) for i in report["issues"])):
        st.caption(f'Face match in {identity_review["matched_frames"]} of '
                   f'{identity_review["compared_frames"]} comparable frames. '
                   'Check the face, braids and outfit at both speeds.')
    coverage = report.get("anatomy_coverage")
    if coverage:
        st.caption(f'Both hands tracked in {coverage["both_hands_frames"]} frames · '
                   f'All reference segments compared in {coverage["all_reference_segments_frames"]} frames')
    if report["passed"]:
        st.success("Automated checks passed. Confirm identity, technique and timing by eye.")
    else:
        codes = sorted({i["code"] for i in report["issues"]})
        st.error("Rejected · " + ", ".join(codes))
    with st.expander("Frame ranges and measurements"):
        st.json(report)


def review(data, key, slot):
    cache = 'dance_slow_' + slot
    st.video(data, width=360)
    if st.button("Prepare ¼-speed review", key="slow"+key):
        st.session_state[cache] = (key, studio.slow_motion(data))
    if st.session_state.get(cache, (None,))[0] == key:
        st.video(st.session_state[cache][1], width=360)
        return st.checkbox("I reviewed both speeds, including contacts, face and transitions.",
                           key="review"+key)
    return False


PRIVATE_PAIR = "Standing + floor · private photos"
UPLOAD_PAIR = "Standing + floor · session uploads"


def show_photo(data, caption):
    from io import BytesIO
    from PIL import Image, ImageOps

    with Image.open(BytesIO(data)) as source:
        thumb = ImageOps.exif_transpose(source).convert("RGB")
        thumb.thumbnail((260, 460))
        thumb.info.clear()
        st.image(thumb, width=125, caption=caption)


def photo_upload(label):
    still = st.file_uploader(label, type=["jpg", "jpeg", "png"], max_upload_size=20)
    if not still:
        return None
    try:
        return validated_photo(still.getvalue())
    except ValueError as exc:
        st.warning(str(exc))
        return None


def identity(mode):
    character = st.selectbox("Character", ["Lucía “Chispa” Reyes", "Authorized adult performer"])
    if not character.startswith("Lucía"):
        return False, photo_upload("Authorized full-body identity image"), None, None
    anchors = chispa.available_moves()

    def private_photo(key):
        path = anchors.get(key)
        try:
            return path.read_bytes() if path else None
        except OSError:
            return None

    options = [*chispa.MOVES, "Session upload"]
    if mode == "Create routine":
        options = [PRIVATE_PAIR, UPLOAD_PAIR, *options]
    elif mode == "Six-step test":
        options = ["Footwork", "Session upload"]
    pose = st.selectbox("Private identity anchor", options)
    if pose in (PRIVATE_PAIR, UPLOAD_PAIR):
        private = pose == PRIVATE_PAIR
        if private:
            standing, floor = private_photo("Call-out"), private_photo("Footwork")
        else:
            standing = photo_upload("Standing photo · hand by ear")
            floor = photo_upload("Floor photo · red sneaker extended")
        if not standing or not floor:
            st.caption("Both photos are required for paired rendering. You can still score the routine.")
            return True, None, None, None
        first, second = st.columns(2)
        with first:
            show_photo(standing, "Standing moves")
        with second:
            show_photo(floor, "Floorwork and freezes")
        st.caption("Each take uses one photo of Chispa. The dance video supplies movement only. "
                   "Select session uploads to use your own two originals.")
        return True, standing, "Call-out" if private else None, floor
    if pose == "Session upload":
        anchor = photo_upload("Chispa full-body still for this session")
        server_pose = None
    else:
        anchor = private_photo(pose)
        server_pose = pose if anchor else None
        if not anchor:
            st.caption("Chispa is locked on this server. Music and planning are available.")
    if anchor:
        show_photo(anchor, "Identity reference")
    return True, anchor, server_pose, None


LOCATIONS = {
    "Cinema": "Polished wood floor, amber spotlight on the back wall, vintage projector and a dim audience",
    "Rooftop": "Rooftop dance deck at blue hour, distant city lights, level sprung floor and perimeter railing",
    "Warehouse": "Converted warehouse, smooth oak battle floor, skylights and a dim cypher crowd",
}
WARDROBE = [
    "Signature tracksuit · jacket zipped",
    "Signature tracksuit · jacket open over white tee",
    "Signature tracksuit · sleeves pushed to the elbows",
    "Match the selected photo exactly",
]


def settings(default, anchor, mode, server_pose, floor):
    wardrobe = st.selectbox("Clothing", [WARDROBE[-1], *WARDROBE[:-1]] if default else [
        "Match the selected photo exactly", "Track jacket and joggers", "T-shirt and loose dance trousers"])
    st.caption("Use a matching still for reliable wardrobe continuity. Clothing changes are model directions.")
    style = st.selectbox("Dance style", ["Breaking · battle", "Breaking · funk", "Breaking · power",
                                         "Breaking · footwork"])
    preset = st.selectbox("Choreography", ["Chispa · first round", "Custom sequence", *COMBINATIONS])
    moves = COMBINATIONS.get(preset)
    if preset == "Custom sequence":
        moves = st.multiselect("Individual moves in order", list(MOVES), default=["Toprock", "Six-step"])
    if mode == "Freestyle":
        duration = st.select_slider("Duration in seconds", [5, 10, 15], value=15)
    else:
        duration = st.slider("Duration in seconds", 8, 30, 15)
    if mode == "Freestyle" and duration == 5 and moves is None:
        moves = ["Toprock", "Six-step"]
        st.caption("Five-second round · opening challenge into six-step.")
    with st.expander("Performance and camera", expanded=True):
        difficulty = st.select_slider("Difficulty", ["Foundation", "Advanced", "Pro"], value="Pro")
        energy = st.slider("Energy", 10, 100, 90) / 100
        expression = st.selectbox("Facial expression", list(EXPRESSIONS))
        camera = st.selectbox("Camera movement", CAMERAS)
        environment = st.selectbox("Environment", ENVIRONMENTS)
        location = st.text_input("Location", LOCATIONS[environment], max_chars=180, key="set-"+environment)
        quality = st.selectbox("Rendering quality", list(studio.QUALITY), index=0 if mode in ("Freestyle", "Compare") else 2,
                               format_func=lambda q: f"{q} · %d × %d" % studio.QUALITY[q])
        st.caption({"Freestyle": "Wan-Dancer · 30 fps target",
                    "Compare": "Native rates · 24, 30 and 16 fps"}.get(mode, "Wan-Animate-2 · 24 fps target"))
    music = st.radio("Music", ["Original funk breakbeat", "Upload soundtrack"])
    custom = music.startswith("Upload")
    song = st.file_uploader("Soundtrack", type=["mp3", "wav", "m4a", "flac"]) if custom else None
    auto = custom and st.checkbox("Detect BPM", True)
    bpm = None if auto else st.number_input("BPM", 60, 200, 120)
    args = (duration, bpm, moves, expression, energy, style, difficulty, camera, location, quality, default, wardrobe, environment,
            30 if mode == "Freestyle" else studio.FPS)
    signature = sha256(repr((mode, args, pair_signature(anchor, floor))).encode()
                       + (song.getvalue() if song else b"")).hexdigest()
    if st.session_state.get("dance_score", (None,))[0] != signature:
        st.session_state.pop("pose_storyboard", None)
    if moves is not None and (not moves or duration < .45*len(moves)):
        st.info("Choose moves and allow at least 0.45 seconds per move.")
        st.stop()
    if st.button("Score the routine", type="primary", disabled=custom and not song):
        audio = song.getvalue() if song else studio.music.original_breakbeat(duration, bpm)
        sheet = studio.plan(audio, *args)
        st.session_state["dance_score"] = (signature, sheet, audio)
    if st.session_state.get("dance_score", (None,))[0] != signature:
        st.caption("Scoring is local. Save any render IDs before changing the routine.")
        st.stop()
    _, sheet, audio = st.session_state["dance_score"]
    st.subheader(f'{sheet["music"]["bpm"]} BPM · {len(sheet["takes"])} takes')
    st.audio(audio, format=song.type if song else "audio/wav")
    if not custom:
        st.download_button("Save original stereo beat", audio, "break.wav", "audio/wav")
    if mode == "Create routine" and server_pose:
        tools.preview_chispa(signature, sheet, audio, server_pose, anchor, floor)
    tools.preview_stage(sheet, audio)
    for s in sheet["shots"]:
        with st.expander(f'{s["start"]:g}–{s["end"]:g} s   ·   {s["move"]}'):
            st.write(s["direction"])
            st.caption("Beat offsets in seconds · " + ", ".join(map(str, s["beats"])))
    st.download_button("Save timing and facial curves", json.dumps(sheet), "performance.json", "application/json")
    return signature, sheet, audio, anchor


def six_step_test(default, anchor):
    """One isolated floorwork take. No GPU calls during scoring or inspection."""
    st.write("Choose 3 seconds from a clip you have permission to use. Start low and complete one "
             "six-step with both shoes and supporting hands in view. Keep the camera still.")
    st.caption("Wan-Animate-2 · 720 × 1280 · 24 fps · 120 BPM. Inspection runs before "
               "any render. Rendering requires separate approval and may still fail.")
    signature = "six-step-" + str(default) + pair_signature(anchor, None)
    if st.session_state.get("dance_score", (None,))[0] != signature:
        audio = studio.music.original_breakbeat(3, 120)
        sheet = studio.plan(audio, 3, 120, ["Six-step"], "Mischievous smile", .9,
                            "Breaking · footwork", "Pro", CAMERAS[0], LOCATIONS["Cinema"],
                            "Master", default, WARDROBE[-1])
        st.session_state["dance_score"] = (signature, sheet, audio)
    _, sheet, audio = st.session_state["dance_score"]
    st.audio(audio, format="audio/wav")
    st.download_button("Save practice beat", audio, "six-step.wav", "audio/wav")
    return signature, sheet, audio, anchor


def test_window(video):
    """Select from a longer phone recording and inspect only the exact motion input."""
    source = sha256(video).hexdigest()
    if st.session_state.get("dance_source", (None,))[0] != source:
        try:
            duration = studio.reference_duration(video)
        except ValueError:
            st.error("Use an MP4 or MOV from 3 seconds to 2 minutes, recorded at a constant "
                     "frame rate of 24 fps or higher.")
            st.stop()
        st.session_state["dance_source"] = (source, duration)
        st.session_state.pop("dance_window", None)
    duration = st.session_state["dance_source"][1]
    start = 0.
    if duration > 3.01:
        st.video(video, width=360)
        start = st.slider("Start of six-step in seconds", 0., int((duration-3)*100)/100, 0.,
                          step=.01, key="offset"+source)
    st.caption(f"Selected {start:.2f}–{start+3:.2f} s · 72 frames at 24 fps. "
               "If you approve a render, the worker receives this silent clip and your selected photo.")
    key = (source, start)
    if st.session_state.get("dance_window", (None,))[0] != key:
        if not st.button("Check these three seconds", type="primary"):
            st.stop()
        try:
            clip = studio.prepare_reference(video, start, start+3)
        except ValueError:
            st.error("Couldn’t read three full seconds. Try an earlier start or a longer clip.")
            st.stop()
        st.session_state["dance_window"] = (key, clip)
    return st.session_state["dance_window"][1]


def takes(state, sheet, anchor, video, approved_driver, auto, floor=None):
    labels = [f'{i+1}  ·  {s["start"]:g}–{s["end"]:g} s  ·  {", ".join(dict.fromkeys(s["moves"]))}'
              for i, s in enumerate(sheet["takes"])]
    index = st.selectbox("Take to render or replace", range(len(labels)), format_func=labels.__getitem__)
    take = sheet["takes"][index]
    selected = photo_for_take(take, anchor, floor) if floor else anchor
    show_photo(selected, "Photo used for this take and its identity check")
    key = state["id"] + str(index)
    jobs = state["jobs"]
    if index not in jobs:
        ready = studio.modal_configured() or os.getenv("SILVER_SCREEN_COMFYUI_URL")
        if ready:
            usable = tools.photo_ready(sheet, selected)
            tools.cost_notice("Wan-Animate-2")
            pay = st.checkbox("I approve rendering charges and sending both references to my configured worker.",
                              key="pay"+key+str(state["attempt"]))
            if st.button("Render this take", disabled=not (pay and approved_driver and usable)):
                jobs[index] = studio.submit(sheet, index, selected, video, state["driver"],
                                            approved=pay, reviewed=approved_driver)
                state["attempt"] += 1
                st.rerun()
        else:
            st.info("Motion renderer offline. You can inspect a matching external take.")
        recovery = st.text_input("Resume an existing render ID", key="resume"+key, max_chars=100)
        if recovery and st.button("Connect render"):
            jobs[index] = recovery.strip()
            st.rerun()
    else:
        st.code(jobs[index])
        if st.button("Check render"):
            data = studio.fetch(jobs[index])
            if data:
                state["candidates"][index] = data
                del jobs[index]
                st.rerun()
            else:
                st.info("Still rendering. Keep the ID to resume after reconnecting.")
        if st.button("Detach ID without cancelling"):
            del jobs[index]
            st.rerun()
    upload = st.file_uploader("Import or replace this take at native size and 24 fps", type=["mp4"], key=key)
    if upload and st.button("Load take"):
        state["candidates"][index] = upload.getvalue()
    data = state["candidates"].get(index)
    if data:
        if index in state["accepted"] and state["accepted"][index][0] != data:
            del state["accepted"][index]
            state.pop("master", None)
        token = key + sha256(data).hexdigest()
        if token not in state["qc"] and (auto or st.button("Inspect take")):
            state["qc"][token] = studio.check_take(data, sheet, index, selected, state["driver"])
        if token in state["qc"]:
            report = state["qc"][token]
            show_report(report)
            seen = review(data, token, "candidate")
            if st.button("Accept this take", disabled=not (seen and report["passed"] and approved_driver)):
                state["accepted"][index] = data, report
                state.pop("master", None)
    st.write("Accepted takes · " + (", ".join(str(i+1) for i in sorted(state["accepted"])) or "None"))
    if len(state["accepted"]) == len(labels):
        hd = st.checkbox("Deliver at 1080 × 1920 with spatial upscale", True)
        if state.get("master_hd") != hd:
            state.pop("master", None)
            state["master_hd"] = hd
        if st.button("Assemble, mix and inspect every frame", disabled=not approved_driver):
            state["master"] = studio.assemble(sheet, state["accepted"], state["audio"], anchor, hd, floor=floor)
        if "master" in state:
            movie, metadata, qc = state["master"]
            st.json(metadata)
            show_report(qc)
            if review(movie, key+"master"+sha256(movie).hexdigest(), "master") and qc["passed"]:
                st.download_button("Save reviewed performance", movie, "performance.mp4", "video/mp4")


def inspect_existing(anchor):
    st.write("Check an existing constant-frame-rate clip. A replacement must match the original "
             "frame rate, dimensions and selected frame count. The original audio stays in place.")
    source = st.file_uploader("Existing performance", type=["mp4", "mov"], max_upload_size=120)
    if not source:
        return
    original = source.getvalue()
    uid = sha256(original + (anchor or b"")).hexdigest()
    if st.button("Inspect original footage"):
        report, _ = studio.inspect(original, None, anchor=anchor, minimum=.85)
        st.session_state["dance_edit"] = (uid, original, report)
    if st.session_state.get("dance_edit", (None,))[0] != uid:
        return
    _, movie, report = st.session_state["dance_edit"]
    show_report(report)
    key = sha256(movie).hexdigest()
    watched = review(movie, key, "edit")
    if report["passed"]:
        if watched and movie != original:
            st.download_button("Save reviewed edit", movie, "reviewed-edit.mp4", "video/mp4")
        return
    spans = report["repairs"]
    if not spans:
        return
    span = st.selectbox("Flagged interval", spans, key="span"+key,
                        format_func=lambda r: f'{r["start"]:.3f}–{r["end"]:.3f} s')
    first, last = st.slider("Replacement frames, inclusive", 0, report["frames"]-1,
                            (span["first_frame"], span["end_frame"]-1), key=key+str(span["first_frame"]))
    st.caption(f'{last-first+1} frames · {report["width"]} × {report["height"]} · {report["fps"]:g} fps')
    patch = st.file_uploader("Replacement footage", type=["mp4","mov"], key="patch"+key)
    if patch and st.button("Replace interval and inspect again"):
        candidate, updated = studio.repair(movie, patch.getvalue(), first, last+1, report["fps"], anchor)
        if candidate:
            st.session_state["dance_edit"] = (uid, candidate, updated)
            st.rerun()
        else:
            st.warning("The edit did not reduce defects without introducing new ones. Previous footage kept.")


def main():
    st.html("""
    <header style="background:#111a29;color:#fff6e1;padding:21px 24px;border-radius:14px;
                   border-left:6px solid #f3b458;margin-bottom:4px">
      <div style="letter-spacing:2px;font-size:11px;font-weight:700;color:#f3b458">SILVER SCREEN   /   BREAKING</div>
      <h1 style="color:inherit;font-size:2rem;letter-spacing:-1px;padding:6px 0">Dance Studio</h1>
      <div style="font-size:14px">Portrait 9:16 &nbsp; · &nbsp; Native motion &nbsp; · &nbsp; Frame review</div>
    </header>""")
    mode = st.radio("Workflow", ["Create routine", "Six-step test", "Freestyle", "Compare",
                                 "Inspect and repair", "Captions"],
                    horizontal=True)
    st.caption({"Create routine": "Transfer an authorized performance with Wan-Animate-2.",
                "Six-step test": "Check one floorwork move before attempting a full routine.",
                "Freestyle": "Experimental · Wan-Dancer uses a still and music. It can miss specific steps.",
                "Compare": "Measure three native renders against the same five seconds.",
                "Inspect and repair": "Replace faulty frames with a matching take.",
                "Captions": "Transcribe locally and finish your vertical video."}[mode])
    default, anchor, server_pose, floor = identity(mode)
    if mode != "Create routine" or not server_pose:
        st.session_state.pop("pose_storyboard", None)
    if mode != "Six-step test":
        st.session_state.pop("dance_window", None)
    if mode == "Captions":
        return tools.captions(anchor, review, show_report)
    if mode == "Inspect and repair":
        return inspect_existing(anchor)
    if mode == "Six-step test":
        signature, sheet, audio, anchor = six_step_test(default, anchor)
    else:
        signature, sheet, audio, anchor = settings(default, anchor, mode, server_pose, floor)
    if mode == "Freestyle":
        return tools.freestyle(signature, sheet, audio, anchor, review, show_report)
    st.subheader("Reference dance video")
    if mode == "Six-step test":
        st.write("One full-body performer · constant frame rate · 24 fps or higher · 3–120 seconds.")
    else:
        st.write("Use one full-body performer matching the score, including the final expression. "
                 "Use constant-frame-rate MP4 or MOV at 24 fps or higher, trimmed to the routine duration.")
    source = st.file_uploader("Reference dance video", type=["mp4", "mov"], max_upload_size=120)
    auto = mode == "Six-step test" or st.toggle("Automatic quality inspection on import", True)
    st.caption("Inspection is required before acceptance. Motion estimates cannot certify dance technique.")
    if not source:
        return
    video = source.getvalue()
    if mode == "Six-step test":
        video = test_window(video)
    uid = signature + sha256(video).hexdigest()
    if st.session_state.get("dance_work", {}).get("id") != uid:
        st.session_state["dance_work"] = dict(id=uid, jobs={}, candidates={}, accepted={}, qc={},
                                              audio=audio, attempt=0)
    state = st.session_state["dance_work"]
    if "driver" not in state and (auto or st.button("Inspect reference")):
        state["driver"] = studio.inspect_driver(video, sheet)
        if mode == "Six-step test":
            state["driver"][0]["prepared_window"] = True
    if "driver" not in state:
        return
    report = state["driver"][0]
    show_report(report)
    if any(state["driver"][1]) and st.toggle("Rehearse tracked movement on stage"):
        from silver_screen.dance_stage import rehearsal_html
        st.caption("Estimated depth and scale. Cyan is left, orange is right. "
                   "Gaps mean the joint could not be tracked. The camera export excludes this track.")
        st.components.v1.html(rehearsal_html(sheet, state["driver"], audio=audio), height=630, scrolling=True)
    if not report["passed"]:
        if mode == "Six-step test":
            st.video(video, width=360)
            st.caption("This selection failed inspection. No render was submitted.")
        return
    seen = review(video, uid, "driver")
    approved = st.checkbox("I have rights to the inputs and verified the moves and musical timing.",
                           key="rights"+uid)
    if anchor and mode == "Compare":
        tools.compare(sheet, state, anchor, video, seen and approved, review)
    elif anchor:
        takes(state, sheet, anchor, video, seen and approved, auto, floor)
    else:
        st.info("A full-body identity reference is required for take inspection and rendering.")


try:
    main()
except Exception as exc:
    # Never display provider response bodies, local paths or private media.
    st.error(f"Dance Studio stopped ({type(exc).__name__}). Check media format, timing, "
             "model availability and the selected worker. No automatic resubmission.")
