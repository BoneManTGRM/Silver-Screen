"""Local reference and output checks. Synthetic coordinates do not certify technique."""
import io
import math
from pathlib import Path

import pytest
import streamlit as st
from PIL import Image
from streamlit.testing.v1 import AppTest

from silver_screen import chispa, dance_studio as studio

SHEET = dict(duration=3, size=(720,1280), music=dict(beats=[]),
             shots=[dict(start=0, end=3, move="Six-step", power=False)],
             takes=[dict(start=0, end=3, moves=["Six-step"])])


def pose(i, *, low=True, pan=0, mirror=False):
    frame = {}
    for sign, side in ((1, "left_"), (-1, "right_")):
        x = .5 + sign*.06 + pan
        ankle = .2*math.sin(2*math.pi*i/24)*sign
        knee = .14*sign*(-1 if mirror else 1)
        for key, dx, y in (("shoulder", 0, .38), ("elbow", .07*sign, .56),
                           ("wrist", .1*sign, .77 if low else .52), ("hip", 0, .6),
                           ("knee", knee, .655), ("ankle", ankle, .78)):
            frame[side+key] = (x+dx, y, 0., 1.)
    return frame


def report(n=72, fps=24):
    return dict(frames=n, fps=fps, width=720, height=1280, active_fraction=.9, passed=True, issues=[])


def test_lower_body_can_fail_independently_of_upper_body():
    driver = [pose(i) for i in range(72)]
    for altered in ([pose(i, mirror=True) for i in range(72)],
                    [{k:v for k,v in p.items() if not k.endswith(("knee","ankle"))} for p in driver]):
        result = report()
        studio.check_footwork(result, altered, SHEET, driver=(report(),driver))
        assert not result["passed"]
        assert "footwork_reference_mismatch" in [issue["code"] for issue in result["issues"]]
        match = studio.match_motion(driver, altered, 0, 24, 9/16)
        assert match["coverage"] == 1 and match["degrees_p90"] < .01


def test_matching_floorwork_across_cadences_and_take_offsets():
    source = [{}]*48 + [pose(i) for i in range(72)]
    output = [pose(round(i*24/30)) for i in range(89)]
    sheet = dict(duration=5, shots=[dict(start=2, end=5, move="Six-step")])
    result = report(89, 30)
    studio.check_footwork(result, output, sheet, start=2, driver=(report(120),source))
    cue, = result["footwork"]
    assert result["passed"] and cue["supported_frames"] == 89
    assert cue["leg_coverage"] == 1 and cue["leg_degrees_p90"] < .01
    assert (cue["first_frame"], cue["end_frame"]) == (0, 89)


@pytest.mark.parametrize("kind", ["upright", "pan", "missing", "one_jump", "missing_knees"])
def test_no_charge_for_reference_without_floorwork(monkeypatch,kind):
    poses = [pose(i, low=False) if kind=="upright" else
             pose(0, pan=i*.002) if kind=="pan" else
             pose(6 if i==20 else 0) if kind=="one_jump" else
             {k:v for k,v in pose(i).items() if not k.endswith("knee")} if kind=="missing_knees"
             else {} for i in range(72)]
    monkeypatch.setattr(studio, "inspect", lambda *a, **k: (report(), poses))
    monkeypatch.setattr(studio, "modal_function", lambda *a, **k: pytest.fail("no worker"))
    driver = studio.inspect_driver(b"bad", SHEET)
    assert not driver[0]["passed"]
    assert driver[0]["issues"][0]["code"] == "floorwork_unconfirmed"
    with pytest.raises(ValueError, match="verified references"):
        studio.submit(SHEET, 0, b"photo", b"bad", driver, approved=True, reviewed=True)
    qc = studio.check_take(b"result", SHEET, 0, b"photo", (report(), [pose(i) for i in range(72)]))
    assert not qc["passed"] and qc["issues"][0]["code"] == "floorwork_unconfirmed"


def test_iphone_short_test_uses_floor_photo_and_blocks_bad_driver(tmp_path, monkeypatch):
    Image.new("RGB", (180,320), "blue").save(tmp_path/"footwork.png")
    monkeypatch.setattr(chispa, "ASSETS", tmp_path)
    monkeypatch.setattr(st, "file_uploader", lambda *a, **kw: io.BytesIO(b"driver"))
    monkeypatch.setattr(studio, "reference_duration", lambda video: 5.)
    windows = []
    def trim(video, start, end):
        windows.append((video,start,end))
        return b"cut"
    monkeypatch.setattr(studio, "prepare_reference", trim)
    monkeypatch.setattr(studio, "inspect", lambda *a,**k: (report(),[pose(i,low=False) for i in range(72)]))
    monkeypatch.setattr(studio, "submit", lambda *a,**k: pytest.fail("no render"))
    app = AppTest.from_file(Path(__file__).resolve().parents[1]/"streamlit_app.py", default_timeout=90)
    app = app.switch_page("pages/0_Dance_Studio.py").run()
    app.radio[0].set_value("Six-step test").run()
    assert not app.exception and app.selectbox[1].value=="Footwork"
    sheet = app.session_state["dance_score"][1]
    assert sheet["duration"]==3 and sheet["fps"]==24 and sheet["size"]==(720,1280)
    assert sheet["takes"][0]["moves"]==["Six-step"] and len(sheet["takes"])==1
    app.slider[0].set_value(1.25).run()
    assert not windows
    next(b for b in app.button if b.label=="Check these three seconds").click().run()
    assert windows == [(b"driver", 1.25, 4.25)]
    assert any("floorwork_unconfirmed" in message.value for message in app.error)
    assert not any(b.label=="Render this take" for b in app.button)
    app.slider[0].set_value(1.5).run()
    assert not app.error and not app.exception and len(windows)==1


def test_phone_footage_to_single_silent_72_frame_window(tmp_path, monkeypatch):
    import shutil
    import subprocess
    from types import SimpleNamespace
    from silver_screen.dance_temporal import _probe

    if not all(map(shutil.which, ("ffprobe","ffmpeg"))):
        pytest.skip("Requires FFmpeg and ffprobe")
    src = tmp_path / "phone.mov"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=4",
                    "-f", "lavfi", "-i", "anullsrc=d=4", "-c:v", "libx264", "-c:a", "aac",
                    str(src)], check=True)
    assert studio.reference_duration(src.read_bytes()) == 4
    window = studio.prepare_reference(src.read_bytes(), 1, 4)
    cut = tmp_path / "cut.mp4"
    cut.write_bytes(window)
    meta = _probe(cut)
    assert (meta.width,meta.height,meta.fps,meta.frames)==(720,1280,24,72)
    assert not subprocess.check_output(["ffprobe","-v","error","-select_streams","a",
                                        "-show_streams",str(cut)])
    driver = (dict(report(), prepared_window=True, digest=studio.sha256(window).hexdigest()), [])
    monkeypatch.setattr(studio, "modal_configured", lambda: True)
    monkeypatch.setattr(studio, "prepare_reference", lambda *a: pytest.fail("extra compression"))
    calls = []
    def spawn(kind, prompt, settings):
        calls.append((kind,settings["reference"]))
        return SimpleNamespace(object_id="simulated")
    monkeypatch.setattr(studio, "modal_function", lambda *a,**kw: (None,SimpleNamespace(spawn=spawn)))
    sheet = dict(SHEET, takes=[dict(start=0,end=3,motion="Six-step",prompt="test")])
    photo = io.BytesIO()
    Image.new("RGB", (180,320), "blue").save(photo, "PNG")
    with pytest.raises(ValueError):
        studio.submit(sheet,0,photo.getvalue(),src.read_bytes(),driver,approved=True,reviewed=True)
    studio.submit(sheet,0,photo.getvalue(),window,driver,approved=True,reviewed=True)
    assert calls == [("dance",window)]
