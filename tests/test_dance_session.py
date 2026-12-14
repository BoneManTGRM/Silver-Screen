"""Private studio routing and multi-source production, all worker calls simulated."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from PIL import Image
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from silver_screen import chispa, dance_session as session, dance_studio as studio

ENTRY = Path(__file__).resolve().parents[1]/"streamlit_app.py"


def score(monkeypatch):
    monkeypatch.setattr(studio.music, "analyze_music",
                        lambda *a: dict(beats=[.5*i for i in range(30)], accents=[2,5,12], bpm=120))
    return studio.plan(b"song",15,120,None,"Mischievous smile",.9,"Breaking","Pro","Locked wide","Cinema","Master")


def test_bind_and_replace_one_verified_window_only():
    state = session.new_work("test",b"audio")
    def source(data):
        return dict(passed=True, digest=sha256(data).hexdigest()), []
    for i in range(2):
        video = str(i).encode()
        session.bind_source(state, i, video, source(video))
        state["accepted"][i] = state["candidates"][i] = b"accepted"
    state["master"] = b"master"
    with pytest.raises(ValueError):
        session.bind_source(state, 1, b"bad", source(b"good"))
    assert state["master"] == b"master"
    state["jobs"][1] = "pending"
    with pytest.raises(ValueError):
        session.bind_source(state, 1, b"next", source(b"next"))
    assert state["jobs"].pop(1) == "pending"
    session.bind_source(state, 1, b"next", source(b"next"))
    assert state["accepted"] == state["candidates"] == {0:b"accepted"}
    assert "master" not in state


def test_paid_call_is_not_retried_on_failed_receipt(monkeypatch):
    ids = []
    def mock(job, seconds):
        ids.append((job, seconds))
        raise TimeoutError
    monkeypatch.setattr("silver_screen.modal_renderer.remember_modal_render", mock)
    job = "fc-" + "8"*26
    assert session.receipt(job,2.6) is False
    assert session.receipt("unknown",3) is None
    assert ids == [(job,3)]


def test_isolated_takes_preserve_the_round_and_hold(monkeypatch):
    full = score(monkeypatch)
    parts = [session.isolate_take(full,i) for i in range(5)]
    assert [p["duration"] for p in parts] == [2,3,3,4,3]
    assert [p["routine_offset"] for p in parts] == [0,2,5,8,12]
    assert parts[1]["music"]["beats"] == [0,.5,1,1.5,2,2.5]
    assert parts[1]["takes"][0]["prompt"] == full["takes"][1]["prompt"]
    assert parts[2]["shots"][1]["start"] == 1.5
    assert parts[3]["shots"][0]["power"] and parts[3]["shots"][0]["start"]==0
    assert parts[-1]["minimum_activity"] == pytest.approx(2*.85/3)
    assert parts[-1]["closing_face"] and not parts[0]["closing_face"]
    assert full["shots"][2]["start"] == 5 and full["duration"] == 15
    assert "720 × 1280" in session.timeline(full)


def test_split_workflow_can_return_to_each_reference_and_send_only_selected_take(monkeypatch, tmp_path):
    score(monkeypatch)
    for name, color in [("callout.png","red"), ("footwork.png","blue")]:
        Image.new("RGB",(144,256),color).save(tmp_path / name)
    monkeypatch.setattr(chispa,"ASSETS",tmp_path)
    monkeypatch.setattr(studio.music,"original_breakbeat",lambda *a: b"song")
    monkeypatch.setattr(st,"file_uploader",lambda label,**kw: BytesIO(b"source")
                        if label=="Recording for this take" else None)
    monkeypatch.setattr(studio,"reference_duration",lambda video: 7.)
    monkeypatch.setattr(studio,"prepare_reference",lambda video,a,b: f"window-{b-a:g}".encode())
    monkeypatch.setattr(studio,"modal_configured",lambda: True)
    monkeypatch.setattr(studio,"photo_ready",lambda a: True)
    monkeypatch.setattr(studio,"slow_motion",lambda data:b"slow")
    calls=[]
    def inspect(video,part):
        return dict(passed=True,frames=round(part["duration"]*24),active_fraction=.99,
                    digest=sha256(video).hexdigest(),issues=[]), []
    def capture(part,index,photo,video,driver,*,approved,reviewed):
        assert index==0 and approved and reviewed and driver[0]["prepared_window"]
        calls.append((part["routine_offset"],photo,video))
        return "simulated"
    monkeypatch.setattr(studio,"inspect_driver",inspect)
    monkeypatch.setattr(studio,"submit",capture)
    app = AppTest.from_file(ENTRY,default_timeout=90).switch_page("pages/0_Dance_Studio.py").run()
    def button(label):
        return next(b for b in app.button if b.label==label)
    def click(label):
        button(label).click().run()
        assert not app.exception and not app.error
    def take(i):
        next(s for s in app.selectbox if s.label=="Take to render or replace").select_index(i).run()
    click("Score the routine")
    next(s for s in app.radio if s.label=="Motion source").set_value("Separate takes").run()
    click("Prepare and inspect selection")
    take(1)
    click("Check these three seconds")
    assert len(app.session_state["dance_work"]["sources"])==2
    assert button("Render this take").disabled
    click("Prepare ¼-speed review")
    for label in ("I reviewed both speeds","I have rights","I approve rendering charges"):
        next(b for b in app.checkbox if b.label.startswith(label)).check().run()
    click("Render this take")
    assert calls==[(2,(tmp_path/"footwork.png").read_bytes(),b"window-3")]
    take(0)
    assert button("Render this take").disabled
    assert app.session_state["dance_work"]["jobs"] == {1:"simulated"}
    assert not app.exception and not app.error


def test_home_and_desk_do_not_launch_production(monkeypatch):
    from silver_screen import studio_desk as desk
    job = "fc-" + "8"*26
    assert list(desk.session_clips({"dance_work":{"jobs":{0:job,1:"secret"}},
                                    "model_trial":{"jobs":{"trial":job}}}))==[("Dance take 1",job)]
    assert list(desk.project_rows([{"runId":"bad/../path"}]))==[]
    monkeypatch.setattr(studio,"submit",lambda *a,**kw:pytest.fail("unexpected submission"))
    app=AppTest.from_file(ENTRY,default_timeout=90).run()
    assert not app.exception and not app.error
    app.switch_page("pages/0_Studio_Desk.py").run()
    assert not app.exception and not app.error
    next(b for b in app.button if b.label=="Check this studio").click().run()
    assert not app.exception and len(app.session_state["desk_checks"])==8
    app.switch_page("pages/0_Dance_Studio.py")
    app.query_params["view"] = "saved"
    app.run()
    assert not app.exception and app.radio[0].value=="Saved takes"


def test_pending_job_requires_explicit_switch_and_stays_on_desk(monkeypatch):
    from silver_screen import studio_desk as desk
    monkeypatch.setattr(studio, "submit", lambda *a, **kw: pytest.fail("unexpected submission"))
    app = AppTest.from_string("""
from silver_screen import dance_controls as controls, dance_session as session
import streamlit as st
if "dance_work" not in st.session_state:
    old = session.new_work("old", b"music")
    old["jobs"][1] = "fc-" + "8"*26
    st.session_state["dance_work"] = old
controls.work("new", b"new")
""").run()
    assert app.session_state["dance_work"]["id"] == "old"
    assert not app.exception and len(app.warning) == 1
    app.button[0].click().run()
    assert not app.exception and app.session_state["dance_work"]["id"] == "new"
    assert list(desk.session_clips(app.session_state)) == [("Earlier job", "fc-" + "8"*26)]
