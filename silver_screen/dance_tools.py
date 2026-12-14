"""Session-local Streamlit tools for rehearsal, model trials and finishing."""
from hashlib import sha256
import json
import os

import streamlit as st

from . import dance_studio as studio, dance_trials as trials, dance_session


def photo_ready(sheet, anchor):
    """Keep only the latest input digest and a boolean in this session."""
    if not sheet.get("require_identity") or not anchor:
        return bool(anchor)
    digest = sha256(anchor).digest()
    entry = st.session_state.get("photo_ready")
    if not entry or entry[0] != digest:
        entry = digest, studio.photo_ready(anchor)
        st.session_state["photo_ready"] = entry
    if not entry[1]:
        st.warning("The local face check could not verify this photo after encoding. "
                   "Check the face models and use a clear photo of one person. Rendering is disabled.")
    return entry[1]


def preview_chispa(signature, sheet, audio, server_pose, anchor, floor=None):
    """Expose a labeled photo edit only for the current unlocked server cast."""
    from . import chispa, dance_storyboard

    cached = st.session_state.pop("pose_storyboard", None)
    paths = chispa.available_moves()
    if not anchor or server_pose not in paths:
        return
    st.caption("Still-photo storyboard · Chispa’s poses cut to the selected music. "
               "This previews timing only. No dance motion is generated or billed.")
    requested = st.button("Preview still photos with music")
    if not requested and not cached:
        return
    try:
        stills = {name: path.read_bytes() for name, path in paths.items() if name in chispa.MOVES}
    except OSError:
        st.info("Chispa’s server poses are unavailable. Select an unlocked pose to continue.")
        return
    if stills.get(server_pose) != anchor:
        return
    if floor:
        if stills.get("Footwork") != floor:
            return
        stills = {"Call-out": anchor, "Footwork": floor}
    key = (signature, server_pose, sha256(audio).digest(),
           tuple((name, sha256(data).digest()) for name, data in sorted(stills.items())))
    if cached and cached[0] == key:
        preview = cached[1]
    elif requested:
        with st.spinner("Editing the pose storyboard and mixing the soundtrack…"):
            preview = dance_storyboard.storyboard(stills, sheet, audio)
    else:
        return
    st.session_state["pose_storyboard"] = key, preview
    st.video(preview, width=360)
    st.download_button("Save pose storyboard", preview, "chispa-pose-preview.mp4", "video/mp4")


def preview_stage(sheet, audio):
    from .dance_stage import stage_export, stage_html
    if st.toggle("Camera guide only · no dancer"):
        args = (sheet, sheet["camera"], sheet["environment"])
        st.caption("This framing guide contains no person. Camera movement is a preview only.")
        st.components.v1.html(stage_html(*args, audio=audio), height=630, scrolling=True)
        st.download_button("Save camera and graphics project", stage_export(*args),
                           "stage.zip", "application/zip")


def cost_notice(model):
    if studio.modal_configured():
        cold = {trials.ANIMATE: "18 GB", trials.DANCER: "50 GB", trials.BASELINE: "no extra weights"}
        st.caption(f"Existing Modal worker · {cold[model]} on cold start. GPU time includes startup, "
                   "downloads and failed runs. One GPU per request. Single-GPU fit is unverified.")
        if model == trials.DANCER:
            st.warning("The previous small Wan-Dancer pilot reached about 54 GiB of device memory "
                       "on an H100. The 48 GB L40S fallback may run out of memory. "
                       "The updated model has not been measured.")
        with st.expander("Estimate GPU charges"):
            minutes = st.slider("Billable minutes", 1, 45, 10)
            rates = trials.costs(60 * minutes)
            st.write(f'H100 ${rates["H100"]:.2f}  ·  L40S ${rates["L40S"]:.2f}')
            st.caption("Public GPU rates only. CPU, memory and storage are extra. This estimate "
                       "does not set a spending limit. [Modal pricing](https://modal.com/pricing)")
    else:
        st.caption("The configured private ComfyUI server may charge for compute or storage.")


def trial_job(state, model, sheet, start, seed, anchor, audio, reviewed, *,
              duration=5, video=None, driver=None, freestyle=False):
    key = state["key"] + model
    jobs = state["jobs"]
    ready = studio.modal_configured() or (model != trials.BASELINE and os.getenv("SILVER_SCREEN_COMFYUI_URL"))
    if model in jobs:
        if state.get("receipt", {}).get(model) is False:
            st.warning("Couldn’t confirm the archive receipt. Keep this ID and check the same job.")
        st.caption("Save the ID before leaving this page.")
        st.code(jobs[model])
        if st.button("Check job"):
            stats = {}
            result = studio.fetch(jobs[model], stats=stats)
            if result:
                state["stats"][model] = stats
                state["clips"][model] = result
                state["origin"][model] = state["origin"].get("pending_"+model, "Recovered ID")
                del jobs[model]
                st.rerun()
            st.info("Still processing.")
        if st.button("Detach without cancelling"):
            del jobs[model]
            st.rerun()
    elif ready:
        usable = photo_ready(sheet, anchor)
        cost_notice(model)
        pay = st.checkbox("I authorize one billable job on my worker and transfer of the selected inputs.",
                          key="authorize"+key+str(state["attempt"]))
        if st.button("Generate one clip", type="primary", disabled=not (reviewed and pay and usable)):
            # Consume a checked authorization even when the service response is lost.
            state["attempt"] += 1
            jobs[model] = trials.submit_trial(model, sheet, start, seed, anchor, audio,
                approved=pay, reviewed=reviewed, duration=duration, video=video, driver=driver,
                freestyle=freestyle)
            state["origin"]["pending_"+model] = "Submitted from this trial"
            state.setdefault("receipt", {})[model] = dance_session.receipt(jobs[model], duration)
            st.rerun()
        job = st.text_input("Resume job by ID", key="recover"+key, max_chars=100)
        if job and st.button("Resume without generating"):
            state["origin"]["pending_"+model] = "Recovered ID · settings unverified"
            jobs[model] = job.strip()
            st.rerun()
    else:
        st.info("Import a native render to inspect it. No compatible worker is configured here.")
    upload = st.file_uploader("Import native MP4", type=["mp4"], key="native"+key, max_upload_size=100)
    if upload and st.button("Use imported clip"):
        state["stats"].pop(model, None)
        state["clips"][model] = upload.getvalue()
        state["origin"][model] = "Operator import · settings unverified"


    stats = state["stats"].get(model)
    if stats:
        with st.expander("Observed worker resources"):
            st.json(stats)
            st.caption("Memory samples are device-wide. Billable time may exceed worker execution time. "
                       "Sampled peaks are lower bounds, not guaranteed minimum VRAM.")


def workspace(key):
    if st.session_state.get("model_trial", {}).get("key") != key:
        from .dance_controls import confirm_switch
        confirm_switch(st.session_state.get("model_trial", {}), key)
        st.session_state["model_trial"] = dict(key=key, jobs={}, clips={}, origin={}, stats={}, attempt=0)
    return st.session_state["model_trial"]


def compare(sheet, state, anchor, video, approved, review):
    from .dance_benchmark import benchmark
    st.subheader("Compare native motion")
    st.write("Use the same five seconds, identity, direction and seed. Animate receives the video, "
             "Dancer receives the music and I2V starts from the still.")
    start = st.slider("Start in seconds", 0, sheet["duration"]-5, min(8, sheet["duration"]-5))
    seed = st.number_input("Shared seed", 0, 2**31-1, 720)
    st.caption("For the first round, 8–13 s covers the windmill and catch. "
               "Changing the window or seed starts a new trial. Save pending IDs first.")
    case = workspace(f'{state["id"]}-{start}-{seed}')
    model = st.selectbox("Model", trials.MODELS)
    st.write(f"{start}–{start+5} s   ·   {trials.formats()[model]} fps expected")
    st.caption(trials.trial_plan(sheet, start)["motion"])
    trial_job(case, model, sheet, start, seed, anchor, state["audio"], approved,
              video=video, driver=state["driver"])
    clips = case["clips"]
    for name in trials.MODELS:
        st.caption(f'{name}   ·   {case["origin"].get(name, "Awaiting clip")}')
    if not clips:
        return
    key = sha256(b"".join(sha256(clips.get(name,b"")).digest() for name in trials.MODELS)).hexdigest()
    if st.button("Inspect submitted frames"):
        result = benchmark(sheet, start, anchor, state["driver"], clips)
        result.update(worker_stats=case["stats"].copy(), requested_seed=seed, origins={k: case["origin"][k] for k in clips},
                      requested_size=sheet["size"])
        case["result"] = key, result
    if case.get("result", (None,))[0] == key:
        result = case["result"][1]
        if not result["comparable"]:
            st.warning("Incomplete comparison · " + ", ".join(result["reasons"]))
        elif not result["identical_format"]:
            st.info("Native formats differ. Measurements use elapsed time without interpolation.")
        st.dataframe(result["results"], hide_index=True)
        st.caption("Smaller joint-angle errors indicate closer motion. Check tracking coverage "
                   "before interpreting errors. A beat offset is measured only for detected hits.")
        st.download_button("Save measurements", json.dumps(result), "trial.json", "application/json")
        if model in result["reports"]:
            st.json(result["reports"][model], expanded=False)
            native = result["reports"][model]
            audition_key = case["key"]+model+key
            playback = clips[model]
            if st.toggle("Listen against the same five-second music window"):
                if case.get("listening", (None,))[0] != audition_key:
                    mux = trials.audition(playback, state["audio"], start,
                                          min(5, native["frames"]/native["fps"]))
                    case["listening"] = (audition_key, mux)
                playback = case["listening"][1]
            review(playback, audition_key, "trial")


def freestyle(signature, sheet, audio, anchor, review, show_report):
    st.subheader("Music-driven freestyle")
    if any(shot["move"] in studio.motion.FOOTWORK or shot["power"] for shot in sheet["shots"]):
        st.warning("A music-only take can stay upright or distort the face. For floorwork, "
                   "choose Six-step test or Create routine and supply a dance video.")
    st.write("Wan-Dancer follows music and an identity image. Use the reference workflow "
             "for prescribed foot placements. No motion video is sent in this mode.")
    if not anchor:
        st.info("Select an authorized full-body image to continue.")
        return
    duration = sheet["duration"]
    native = 149*(duration//5)/30
    st.caption(f"Expected {native:.3f} s at 30 fps. The mix ends with the last frame. "
               "Changing the music window or seed starts a new trial.")
    seed = st.number_input("Seed", 0, 2**31-1, 720)
    key = f"music-{signature}-{seed}-{duration}"
    case = workspace(key)
    rights = st.checkbox("I have permission to use the music and identity image.", key="rights"+key)
    trial_job(case, trials.DANCER, sheet, 0, seed, anchor, audio, rights,
              duration=duration, freestyle=True)
    data = case["clips"].get(trials.DANCER)
    if not data:
        return
    token = key + sha256(data).hexdigest()
    if case.get("qc", (None,))[0] != token:
        case["qc"] = token, trials.check_freestyle(data, sheet, duration, anchor)
    report = case["qc"][1]
    show_report(report, key="freestyle")
    watched = review(data, token, "freestyle")
    hd = st.checkbox("Upscale delivery to 1080 × 1920", value=True)
    if st.button("Mix soundtrack and inspect master", disabled=not (watched and rights and report["passed"])):
        movie, meta = studio.music.deliver_video(data, audio, native, full_hd=hd)
        final = trials.check_freestyle(movie, dict(sheet, size=(1080,1920)) if hd else sheet,
                                      duration, anchor)
        case["master"] = token, hd, movie, meta, final
    if case.get("master", ())[:2] == (token, hd):
        _, _, movie, meta, final = case["master"]
        st.json(meta)
        show_report(final, key="freestyle_master")
        if review(movie, token+"mix"+str(hd), "mix") and rights and final["passed"]:
            st.download_button("Download freestyle", movie, "freestyle.mp4", "video/mp4")


def captions(anchor, review, show_report, *, require_identity=False):
    from . import dance_captions as cc
    st.subheader("Caption a vertical master")
    tools = cc.capabilities()
    st.caption(tools["message"])
    media = st.file_uploader("9:16 performance with speech · up to 120 seconds",
                             type=["mp4","mov"], max_upload_size=120)
    if not media:
        return
    data = media.getvalue()
    token = sha256(data).hexdigest()
    lang = st.selectbox("Language", ["auto","es","en"])
    if st.button("Transcribe locally", disabled=not tools["whisper"]):
        cues = cc.transcribe(data, lang)
        st.session_state["speech"] = token, cues
        if not cues:
            st.info("No speech detected. Add a caption manually if needed.")
    source, cues = st.session_state.get("speech", ("", []))
    if source != token or not cues:
        cues = [dict(start=0., end=1., text="")]
    st.caption("Edit times in seconds. Leave out instrumental passages.")
    rows = st.data_editor(cues, num_rows="dynamic", hide_index=True,
                          key=token+sha256(json.dumps(cues).encode()).hexdigest())
    edited = [row for row in rows if (row.get("text") or "").strip()]
    if not edited:
        return
    try:
        files = cc.sidecars(edited)
    except (TypeError, ValueError, KeyError):
        st.warning("Use positive durations and ordered, non-overlapping times.")
        return
    for fmt, content in files.items():
        st.download_button("Save "+fmt.upper(), content, "captions."+fmt)
    key = token + sha256(files["srt"]+(anchor or b"")).hexdigest()
    if require_identity and not anchor:
        st.info("Select an identity photo to check the captioned video.")
    if st.button("Burn captions and inspect", disabled=not tools["burn_in"] or (require_identity and not anchor)):
        movie = cc.burn_in(data, edited)
        report, _ = studio.inspect(movie, None, anchor=anchor, minimum=.85, require_identity=require_identity)
        st.session_state["caption_master"] = key, movie, report
    if st.session_state.get("caption_master", (None,))[0] == key:
        _, movie, report = st.session_state["caption_master"]
        show_report(report, key="caption")
        if review(movie, key, "caption") and report["passed"]:
            st.download_button("Save captioned performance", movie, "captioned.mp4", "video/mp4")
