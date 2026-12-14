"""Authenticated via the existing studio gateway. Keep uploads session-local."""
import json
import os
from hashlib import sha256

import streamlit as st

from silver_screen import chispa, dance_studio as studio, dance_tools as tools
from silver_screen import dance_session as session, dance_controls as controls
from silver_screen.dance_identity import pair_signature, photo_for_take, validated_photo
from silver_screen.dance_stage import CAMERAS, ENVIRONMENTS
from silver_screen.dance_motion import MOVES
from silver_screen.dance_frames import render_comparison
from silver_screen.dance_quarantine import mark_rejected, rejected
from silver_screen.dance_performance import COMBINATIONS, EXPRESSIONS


def show_report(report, *, key="driver"):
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
        if "crossing_changes" in cue:
            st.caption(f'Sustained changes in shoe order · {cue["crossing_changes"]}. '
                       'Confirm the steps by eye, especially when a shoe is hidden.')
    for cue in report.get("holds", []):
        st.caption(f'Freeze · support detected in {cue["supported_frames"]} of {cue["frames"]} frames. '
                   'Check the planted hand, elbow and shoe for sliding.')
    identity_review = report.get("identity_review")
    if identity_review and (identity_review.get("compared_frames") or
                            any(i["code"].startswith(("identity", "closing_face")) for i in report["issues"])):
        st.caption(f'Face match in {identity_review["matched_frames"]} of '
                   f'{identity_review["compared_frames"]} comparable frames. '
                   'Check the face, braids and outfit at both speeds.')
    if report.get("take_matches"):
        with st.expander("Movement compared with each reference"):
            for i, match in enumerate(report["take_matches"], 1):
                st.write(f'**Take {i}** · Arms tracked {match["arm_coverage"]:.0%} · '
                         f'Legs tracked {match["leg_coverage"]:.0%}')
                st.caption(f'90th percentile error · arms {match["arm_degrees_p90"]:.1f}° · '
                           f'legs {match["leg_degrees_p90"]:.1f}°')
    coverage = report.get("anatomy_coverage")
    if coverage:
        st.caption(f'Both hands tracked in {coverage["both_hands_frames"]} frames · '
                   f'All reference segments compared in {coverage["all_reference_segments_frames"]} frames')
    if report["passed"]:
        st.success("Automated checks passed. Confirm identity, technique and timing by eye.")
    else:
        codes = sorted({i["code"] for i in report["issues"]})
        st.error("Rejected · " + ", ".join(codes))
    from silver_screen.dance_review import render_report
    render_report(report, key=key)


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
    # Use the standing reference for archived performances unless the owner
    # selects another pose. Always show which photo is used for inspection.
    if mode in ("Saved takes", "Inspect and repair", "Freestyle", "Captions", "Compare"):
        options = ["Call-out", *(name for name in options if name != "Call-out")]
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
    with st.expander("Performance and camera", expanded=False):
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
    previous = st.session_state.get("dance_work", {})
    st.html(session.timeline(sheet, previous if previous.get("id", "").startswith(signature) else None))
    st.audio(audio, format=song.type if song else "audio/wav")
    if not custom:
        st.download_button("Save original stereo beat", audio, "break.wav", "audio/wav")
    if mode == "Create routine" and server_pose:
        tools.preview_chispa(signature, sheet, audio, server_pose, anchor, floor)
    tools.preview_stage(sheet, audio)
    with st.expander("Move directions and beats"):
        for shot in sheet["shots"]:
            st.write(f'**{shot["start"]:g}–{shot["end"]:g} s · {shot["move"]}**')
            st.write(shot["direction"])
            st.caption("Beat offsets in seconds · " + ", ".join(map(str, shot["beats"])))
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


def takes(state, sheet, anchor, video, approved_driver, auto, floor=None, *, separate=None):
    if separate:
        index, part, driver, key = separate
        local_index = 0
    else:
        index = controls.select_take(sheet)
        part, driver = sheet, state["driver"]
        key, local_index = state["id"] + str(index), index
    take = sheet["takes"][index]
    selected = photo_for_take(take, anchor, floor) if floor else anchor
    show_photo(selected, "Photo used for this take and its identity check")
    jobs = state["jobs"]
    if index not in jobs:
        ready = studio.modal_configured() or os.getenv("SILVER_SCREEN_COMFYUI_URL")
        if ready:
            usable = tools.photo_ready(sheet, selected)
            tools.cost_notice("Wan-Animate-2")
            pay = st.checkbox("I approve rendering charges and sending both references to my configured worker.",
                              key="pay"+key+str(state["attempt"]))
            if st.button("Render this take", disabled=not (pay and approved_driver and usable)):
                state["attempt"] += 1
                jobs[index] = studio.submit(part, local_index, selected, video, driver,
                                            approved=pay, reviewed=approved_driver)
                state.setdefault("receipt", {})[index] = session.receipt(jobs[index], take["end"]-take["start"])
                st.rerun()
        else:
            st.info("Motion renderer offline. You can inspect a matching external take.")
        recovery = st.text_input("Resume an existing render ID", key="resume"+key, max_chars=100)
        if recovery and st.button("Connect render"):
            jobs[index] = recovery.strip()
            st.rerun()
    else:
        st.code(jobs[index])
        if state.get("receipt", {}).get(index) is False:
            st.warning("Keep the ID above. The archive could not confirm the receipt.")
        if os.getenv("SILVER_SCREEN_HTTP_RENDER_PREVIEW") == "1" and session.MODAL_RENDER_ID.fullmatch(jobs[index]):
            st.markdown(f"[Open private player](/renders/{jobs[index]})")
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
            state["qc"][token] = studio.check_take(data, part, local_index, selected, driver)
        if token in state["qc"]:
            report = state["qc"][token]
            show_report(report, key="candidate")
            if not report["passed"]:
                render_comparison(data, report, selected, key=token, reference=(video, driver[0]),
                                  offset=part["takes"][local_index]["start"])
            seen = review(data, token, "candidate")
            if st.button("Accept this take", disabled=not (seen and report["passed"] and approved_driver and not rejected(data))):
                state["accepted"][index] = data, report
                state.pop("master", None)
                st.rerun()
    for i, (content, _) in list(state["accepted"].items()):
        if rejected(content):
            state["accepted"].pop(i)
            state.pop("master", None)
            st.warning(f"Take {i+1} was rejected. Replace it before assembly.")
    st.write("Accepted takes · " + (", ".join(str(i+1) for i in sorted(state["accepted"])) or "None"))
    if len(state["accepted"]) == len(sheet["takes"]) and not jobs:
        hd = st.checkbox("Deliver at 1080 × 1920 with spatial upscale", True)
        if state.get("master_hd") != hd:
            state.pop("master", None)
            state["master_hd"] = hd
        if st.button("Assemble, mix and inspect every frame", disabled=not approved_driver):
            state["master"] = studio.assemble(sheet, state["accepted"], state["audio"], anchor, hd, floor=floor,
                drivers=([state["sources"][i][1] for i in range(len(sheet["takes"]))] if separate else driver))
        if "master" in state:
            movie, metadata, qc = state["master"]
            st.json(metadata)
            show_report(qc, key="master")
            if review(movie, key+"master"+sha256(movie).hexdigest(), "master") and qc["passed"]:
                st.download_button("Save reviewed performance", movie, "performance.mp4", "video/mp4")


def inspect_existing(anchor, require_identity, *, library=False):
    if not library:
        st.write("Check a constant-rate clip. Replacements keep the original audio and must match "
                 "the selected frame count, dimensions and frame rate.")
        source = st.file_uploader("Existing performance", type=["mp4", "mov"], max_upload_size=120)
        if not source:
            return
        original = source.getvalue()
        media_id = sha256(original).hexdigest()
        inspect_now = st.button("Inspect original footage", disabled=require_identity and not anchor)
    else:
        from silver_screen.dance_library import render_library, selected_take_id
        original = render_library()
        media_id = selected_take_id()
        if not media_id:
            st.session_state.pop("dance_archive_edit", None)
            return
        inspect_now = original is not None
    if require_identity and not anchor:
        st.info("Choose a readable identity photo to inspect this take.")
        return
    uid = (media_id, require_identity, pair_signature(anchor, None))
    cache = "dance_archive_edit" if library else "dance_edit"
    if inspect_now:
        with st.spinner("Inspecting the original footage frame by frame…"):
            report, _ = studio.inspect(original, None, anchor=anchor, minimum=.85,
                                       require_identity=require_identity)
        st.session_state[cache] = (uid, original, report, False)
    if st.session_state.get(cache, (None,))[0] != uid:
        return
    _, movie, report, edited = st.session_state[cache]
    show_report(report, key=cache)
    key = sha256(movie + repr(uid).encode()).hexdigest()
    if library and not edited and not report["passed"] and not rejected(movie):
        st.caption("Mark this original as rejected to keep it out of future edits. "
                   "The archive keeps the footage. A repaired version gets its own inspection.")
        if st.button("Mark original as rejected", key="reject"+key):
            try:
                mark_rejected(media_id, movie, confirmed=True)
            except Exception:
                st.error("Couldn’t confirm the archive decision. Reopen this take and check its status.")
            else:
                st.rerun()
    if not report["passed"]:
        render_comparison(movie, report, anchor, key=key)
    watched = review(movie, key, "edit")
    if report["passed"]:
        if watched and edited:
            st.download_button("Save reviewed edit", movie, "reviewed-edit.mp4", "video/mp4")
        return
    if report.get("frames") and sum(b["end_frame"] - b["first_frame"] for b in report["repairs"]) >= .7 * report["frames"]:
        st.warning("Most of this take needs attention. Start with a new motion reference before spending "
                   "time patching individual frames.")
        st.markdown("[Check a three-second six-step reference](/dance?view=test)")
    spans = report["repairs"]
    if not spans:
        return
    span = st.selectbox("Flagged interval", spans, key="span"+key,
                        format_func=lambda r: f'{r["start"]:.3f}–{r["end"]:.3f} s')
    first, last = st.slider("Replacement frames, zero-based and inclusive", 0, report["frames"]-1,
                            (span["first_frame"], span["end_frame"]-1), key=key+str(span["first_frame"]))
    st.caption(f'{last-first+1} frames · {report["width"]} × {report["height"]} · {report["fps"]:g} fps')
    patch = st.file_uploader("Replacement footage", type=["mp4","mov"], key="patch"+key)
    if patch and st.button("Replace interval and inspect again"):
        candidate, updated = studio.repair(movie, patch.getvalue(), first, last+1, report["fps"], anchor,
                                           require_identity=require_identity)
        if candidate:
            st.session_state[cache] = (uid, candidate, updated, True)
            st.rerun()
        else:
            reasons = {
                "frame_count": "The frame count changed. Use an exact-length replacement.",
                "new_defects": "The edit introduced new problems. Check both seams.",
                "no_local_improvement": "The selected interval still has the same problems.",
                "identity_unverified": "The replacement hides the face or does not restore the identity match.",
                "tracking_unverified": "Tracking was lost where the defect occurred. Choose a clearer replacement.",
            }
            reason = reasons.get(updated.get("repair_blocked"), "The edit did not reduce defects.")
            st.warning(reason + " Previous footage kept.")


def driver_review(video, driver, uid):
    show_report(driver[0])
    if not driver[0]["passed"]:
        st.video(video, width=360)
        st.caption("This selection failed inspection. No render was submitted.")
        st.stop()
    seen = review(video, uid, "driver")
    rights = st.checkbox("I have rights to the inputs and verified the moves and musical timing.",
                         key="rights"+uid)
    return seen and rights


def separate_takes(signature, sheet, audio, anchor, floor):
    st.write("Choose one recording per take. You can use different sections of the same video. "
             "Checked selections stay in this session while you switch takes.")
    state = controls.work(signature+"-separate", audio)
    index = controls.select_take(sheet)
    part, video, driver, uid = controls.separate_reference(sheet, state, index)
    from silver_screen.dance_sync import render_take_sync
    render_take_sync(part, driver, video, audio, key=uid)
    approved = driver_review(video, driver, uid)
    if not anchor:
        st.info("Choose the character photos before rendering.")
        return
    takes(state, sheet, anchor, video, approved, True, floor, separate=(index, part, driver, uid))


def main():
    st.html("""
    <section style="background:linear-gradient(115deg,#101c30,#243953);color:#fff8ec;
              padding:22px 24px;border-radius:16px;position:relative;overflow:hidden">
      <svg aria-hidden="true" viewBox="0 0 136 120" style="position:absolute;right:0;top:0;height:100%;
        max-width:36%;opacity:.72" fill="none" stroke="#eeb45e">
        <g transform="rotate(-20 88 65)">
          <circle cx="88" cy="65" r="56"/><circle cx="88" cy="65" r="48" stroke-dasharray="2 5"/>
          <circle cx="88" cy="65" r="40"/><circle cx="88" cy="65" r="36"/>
          <circle cx="88" cy="65" r="20" fill="#eeb45e"/><circle cx="88" cy="65" r="5" fill="#142132"/>
          <path d="M88 9V30M88 100V121M32 65H53M123 65H144" stroke-width="3"/>
        </g>
      </svg>
      <div style="position:relative;font:600 11px/1.4 system-ui;letter-spacing:2px;color:#f5c37b">SILVER SCREEN</div>
      <h1 style="position:relative;color:inherit;font-size:clamp(1.6rem,5vw,2.3rem);
                 letter-spacing:-1px;padding:6px 0">Dance Studio</h1>
      <div style="position:relative;font-size:13px">Breaking &nbsp; / &nbsp; 9:16 portrait</div>
    </section>""")
    workflows = {
        "Create routine": "Score the whole routine, then use one recording or a different reference for each take.",
        "Six-step test": "Check one floorwork move before attempting a full routine.",
        "Saved takes": "Reopen an existing clip, download it or check it frame by frame.",
        "Inspect and repair": "Replace a faulty interval while keeping the original soundtrack.",
        "Compare": "Measure three native renders against the same five seconds.",
        "Freestyle": "Experimental · Wan-Dancer uses a still and music. It can miss specific steps.",
        "Captions": "Transcribe locally and finish your vertical video.",
    }
    modes = list(workflows)
    entry = {"saved":"Saved takes", "test":"Six-step test", "inspect":"Inspect and repair", "captions":"Captions"}.get(
        st.query_params.get("view"), modes[0])
    mode = st.radio("Workflow", modes, horizontal=True, index=modes.index(entry))
    st.caption(workflows[mode])
    default, anchor, server_pose, floor = identity(mode)
    if mode != "Create routine" or not server_pose:
        st.session_state.pop("pose_storyboard", None)
    if mode == "Captions":
        return tools.captions(anchor, review, show_report, require_identity=default)
    if mode in ("Inspect and repair", "Saved takes"):
        return inspect_existing(anchor, default, library=mode=="Saved takes")
    six = mode == "Six-step test"
    if six:
        signature, sheet, audio, anchor = six_step_test(default, anchor)
    else:
        signature, sheet, audio, anchor = settings(default, anchor, mode, server_pose, floor)
    if mode == "Freestyle":
        return tools.freestyle(signature, sheet, audio, anchor, review, show_report)
    st.subheader("Reference dance video")
    if mode == "Create routine":
        source_mode = st.radio("Motion source", ["Whole routine", "Separate takes", "Trim a longer recording"],
                               horizontal=True)
        if source_mode == "Separate takes":
            return separate_takes(signature, sheet, audio, anchor, floor)
    else:
        source_mode = "Whole routine"
    prepare = six or source_mode == "Trim a longer recording"
    if not prepare and st.toggle("Prepare a phone recording or select a section", value=False):
        prepare = True
    if prepare:
        st.write(f'Use at least {sheet["duration"]:g} seconds of full-body footage at nominal 24 fps (including 23.976) or higher. '
                 "MP4 and MOV up to 2 minutes. Keep shoes, hands and the floor visible.")
    else:
        st.write("Use one full-body performer. Match the score, duration and final expression. "
                 "Choose a constant-rate MP4 or MOV at 24 fps or higher.")
    source = st.file_uploader("Reference dance video", type=["mp4","mov"], max_upload_size=120)
    auto = prepare or st.toggle("Automatic quality inspection on import", True)
    st.caption("Motion estimates cannot certify dance technique. Inspect the actual steps at both speeds.")
    if not source:
        return
    video = source.getvalue()
    if prepare:
        video = controls.window(video, sheet["duration"], six=six, scope=signature)
    source_key = signature + sha256(video).hexdigest()
    if st.session_state.get("dance_inspection", (None,))[0] != source_key:
        if not auto and not st.button("Inspect reference"):
            return
        with st.spinner("Inspecting the reference frame by frame…"):
            driver = studio.inspect_driver(video, sheet)
        driver[0]["prepared_window"] = prepare
        st.session_state["dance_inspection"] = source_key, driver
    driver = st.session_state["dance_inspection"][1]
    from silver_screen.dance_sync import render_sync
    sheet, audio = render_sync(sheet, driver, video, audio, key=source_key)
    uid = source_key + "_" + str(sheet["music"].get("offset_ms", 0))
    state = controls.work(uid, audio)
    state["driver"] = driver
    if any(driver[1]) and st.toggle("Rehearse tracked movement on stage"):
        from silver_screen.dance_stage import rehearsal_html
        st.caption("Estimated depth and scale. Cyan is left, orange is right. "
                   "Gaps mark missing joints. The camera export excludes this track.")
        st.components.v1.html(rehearsal_html(sheet, driver, audio=audio), height=630, scrolling=True)
    approved = driver_review(video, driver, uid)
    if anchor and mode == "Compare":
        tools.compare(sheet, state, anchor, video, approved, review)
    elif anchor:
        takes(state, sheet, anchor, video, approved, auto, floor)
    else:
        st.info("A full-body identity reference is required for take inspection and rendering.")


try:
    main()
except Exception as exc:
    # Never display provider response bodies, local paths or private media.
    st.error(f"Dance Studio stopped ({type(exc).__name__}). Check media format, timing, "
             "model availability and the selected worker. No automatic resubmission.")
