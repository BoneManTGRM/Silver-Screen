import io
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from silver_screen import dance_studio as studio, dance_trials as trials, dance_dancer as dancer


@pytest.fixture
def routine(monkeypatch):
    buf = io.BytesIO()
    Image.new("RGB", (180,320), "white").save(buf, "JPEG")
    score = dict(beats=[i*.5 for i in range(30)], accents=[2.,8.,9.5,11.,14.])
    monkeypatch.setattr(studio.music, "analyze_music", lambda *args: score)
    sheet = studio.plan(b"audio", 15, 120, None, "Mischievous smile", .9, "Breaking", "Pro",
                        "Locked wide", "Warehouse", "Preview", wardrobe="Jacket open")
    calls = []
    def spawn(kind, prompt, settings):
        calls.append((kind, prompt, settings))
        return SimpleNamespace(object_id="job-1")
    # Simulate a verified still for the worker plumbing. No portrait goes in this fixture.
    monkeypatch.setattr(studio, "photo_ready", lambda anchor: anchor == buf.getvalue())
    monkeypatch.setattr(studio, "modal_configured", lambda: True)
    monkeypatch.setattr(studio, "modal_function", lambda *a, **kw: (None, SimpleNamespace(spawn=spawn)))
    monkeypatch.setattr(studio, "validate_worker_input", lambda kwargs: None)  # Trim is a tuple in this fixture.
    monkeypatch.setattr(studio.motion, "trim_reference", lambda path, start, end, fps: (start,end,fps))
    monkeypatch.setattr(dancer, "prepare_audio", lambda audio, duration, start: (audio,start,duration))
    return dict(sheet=sheet, start=8, seed=720, anchor=buf.getvalue(), audio=b"music",
                approved=True, reviewed=True, video=b"driver",
                driver=({"passed":True, "digest":sha256(b"driver").hexdigest()},[])), calls


def test_common_trial_separates_conditioning_without_secret_inputs(routine):
    args, calls = routine
    for model in trials.MODELS:
        assert trials.submit_trial(model, **args) == "job-1"
    assert [call[0] for call in calls] == ["dance","dancer","video"]
    assert len(set(call[1] for call in calls)) == 1
    assert "Jacket open" in calls[0][1] and "Windmill" in calls[0][1]
    assert "0.00s Windmill" in calls[0][1] and "4.00s Baby freeze" in calls[0][1]
    assert all(c[2]["seed"]==720 and c[2]["video_size"]==(432,768) for c in calls)
    animate, freestyle, baseline = [c[2] for c in calls]
    assert animate["reference"] == (8,13,24) and "audio" not in animate
    assert freestyle["audio"] == (b"music",8,5) and "reference" not in freestyle
    assert not baseline["allow_retake"] and not {"audio","reference"}.intersection(baseline)
    assert len({c[2]["image"] for c in calls}) == 1


@pytest.mark.parametrize("updates", [dict(approved=False),dict(reviewed=False),dict(video=b"changed"),
                                      dict(start=11),dict(seed=-1)])
def test_no_submissions_without_authorization_and_matching_input(routine,updates):
    args, calls = routine
    with pytest.raises(ValueError):
        trials.submit_trial(trials.DANCER, **(args|updates))
    assert not calls


def test_music_only_without_reference(routine):
    args,calls = routine
    args.update(freestyle=True, video=None, driver=None, duration=15, start=0)
    with pytest.raises(ValueError):
        trials.submit_trial(trials.ANIMATE, **args)
    trials.submit_trial(trials.DANCER, **args)
    assert calls[0][2]["audio"] == (b"music",0,15)
    assert trials.costs(600) == {"H100":.7152,"L40S":.3318}


def test_check_native_length_rejects_missing_rotation_and_retiming(routine, monkeypatch):
    args, _ = routine
    def inspect(*a,**k):
        return dict(width=432,height=768,fps=24,frames=360,issues=[]), [{}]*360
    monkeypatch.setattr(studio,"inspect",inspect)
    result=trials.check_freestyle(b"clip", args["sheet"], 15, args["anchor"])
    assert not result["passed"]
    assert {x["code"] for x in result["issues"]} == {
        "native_format_mismatch", "rotation_unconfirmed", "floorwork_unconfirmed", "freeze_unconfirmed"}


def test_switch_dance_tools_and_score_short_freestyle(monkeypatch):
    monkeypatch.setattr("silver_screen.chispa.ASSETS", None)
    root = Path(__file__).resolve().parents[1]
    app = AppTest.from_file(root/"streamlit_app.py", default_timeout=100)
    app = app.switch_page("pages/0_Dance_Studio.py").run()
    for mode in ("Captions","Inspect and repair","Compare","Freestyle"):
        app.radio[0].set_value(mode).run()
        assert not app.exception and not app.error
    next(s for s in app.select_slider if s.label=="Duration in seconds").set_value(5).run()
    next(b for b in app.button if b.label=="Score the routine").click().run()
    assert not app.exception and not app.error
    assert app.session_state["dance_score"][1]["duration"]==5
    assert app.session_state["dance_score"][1]["fps"] == 30


def test_audition_retains_native_frames(tmp_path):
    import json
    import shutil
    import subprocess
    if not all(map(shutil.which, ("ffmpeg","ffprobe"))):
        pytest.skip("FFmpeg and ffprobe are required")
    source = tmp_path/"source.mp4"
    subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=s=144x256:r=16:d=1",
                    "-c:v","libx264",str(source)],check=True)
    target = tmp_path/"music.mp4"
    target.write_bytes(trials.audition(source.read_bytes(), studio.music.original_breakbeat(2), 1, 1))
    def streams(path):
        return json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-of","json",
                                                   str(path)]))["streams"]
    before, = streams(source)
    after, track = streams(target)
    assert before["nb_frames"] == after["nb_frames"] == "16"
    assert before["avg_frame_rate"] == after["avg_frame_rate"]
    assert track["channels"] == 2 and float(track["duration"]) == pytest.approx(1,abs=.04)


def test_gpu_memory_reporting_is_optional_and_excludes_invalid_samples(monkeypatch):
    from silver_screen import dance_meter
    assert dance_meter.observations(["N/A, N/A", "2, 1", "12, 100", "88, 100"]) == {
        "observed_peak_mib": 88, "device_mib": 100, "samples": 2}
    def no_gpu(*args, **kwargs):
        raise FileNotFoundError
    monkeypatch.setattr(dance_meter.subprocess, "Popen", no_gpu)
    with dance_meter.measure() as stats:
        pass
    assert stats["gpu_worker_seconds"] >= 0 and "observed_peak_mib" not in stats


@pytest.mark.parametrize("kind,model", [("video", trials.BASELINE), ("dance", trials.ANIMATE),
                                        ("dancer", trials.DANCER)])
def test_worker_records_single_take_and_measurements(monkeypatch, tmp_path, kind, model):
    import json
    from types import SimpleNamespace
    from deploy.modal import worker
    from silver_screen import dance_meter

    submitted = []
    def single(prompt, settings, *, music_driven):
        submitted.append("dancer" if music_driven else "dance")
        return b"take"

    def baseline(kind, prompt, params, **kwargs):
        assert kwargs == {"wan_14b": True, "allow_retake": False}
        assert "dance_trial" not in params
        submitted.append(kind)
        return b"take"

    def no_gpu(*args, **kwargs):
        raise FileNotFoundError

    ident = "fc-" + "8"*26
    monkeypatch.setattr(worker, "CLIPS_MOUNT", tmp_path)
    monkeypatch.setattr(worker.modal, "current_function_call_id", lambda: ident)
    monkeypatch.setattr(worker, "clips_volume", SimpleNamespace(commit=lambda: None))
    monkeypatch.setattr(worker, "_gpu_names", lambda: [])
    monkeypatch.setattr(worker, "_render", baseline)
    monkeypatch.setattr(worker, "_dance_take", single)
    monkeypatch.setattr(dance_meter, "subprocess", SimpleNamespace(Popen=no_gpu, DEVNULL=-3))
    settings = dict(seed=720, image="photo", duration=5, dance_trial=kind=="video")
    with pytest.warns(UserWarning, match="executing locally"):
        result = worker.render_wan14.local(kind, "dance", settings)
    assert submitted == [kind] and result["archived"]
    assert (tmp_path/f"{ident}.mp4").read_bytes() == b"take"
    stats = json.loads((tmp_path/f"{ident}.json").read_bytes())["render_stats"]
    assert stats["seed"] == 720 and stats["model"] == model and stats["gpu_worker_seconds"] >= 0
