"""Route both private poses all the way to the take, with no live submissions."""
import io
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from silver_screen import chispa, dance_studio as studio, dance_temporal, dance_trials


def photo(color):
    raw = io.BytesIO()
    Image.new("RGB", (90, 160), color).save(raw, "PNG")
    return raw.getvalue()


def test_unusable_identity_prevents_a_charge(monkeypatch):
    monkeypatch.setattr(dance_temporal, "_face_reviewer", lambda *_: None)
    monkeypatch.setattr(studio, "modal_function", lambda *_, **kw: pytest.fail("no worker call"))
    sheet = dict(takes=[{}], require_identity=True)
    reference = b"input"
    driver = dict(passed=True, digest=studio.sha256(reference).hexdigest()), []
    anchor = photo("red")
    assert not studio.photo_ready(anchor)
    with pytest.raises(ValueError, match="single-person"):
        studio.submit(sheet, 0, anchor, reference, driver, approved=True, reviewed=True)
    with pytest.raises(ValueError, match="single-person"):
        dance_trials.submit_trial(dance_trials.DANCER, sheet, 0, 1, anchor, b"audio",
                                  approved=True, reviewed=True, freestyle=True)


def test_render_transfer_encoding_must_match_reference(monkeypatch):
    anchor = photo("blue")
    stub = SimpleNamespace(reference=[object()], _frame_score=lambda im: .85 if im.format == "JPEG" else 0)
    monkeypatch.setattr(dance_temporal, "_face_reviewer", lambda *_: stub)
    assert studio.photo_ready(anchor)
    stub._frame_score = lambda _: .32
    assert not studio.photo_ready(anchor)
    stub._frame_score = lambda _: None
    assert not studio.photo_ready(anchor)


def test_selected_pair_routes_and_invalidates_authorization(tmp_path, monkeypatch):
    standing, floor = photo("red"), photo("blue")
    monkeypatch.setattr(chispa, "ASSETS", tmp_path)
    (tmp_path/"callout.png").write_bytes(standing)
    (tmp_path/"footwork.png").write_bytes(floor)
    monkeypatch.setattr(studio.music, "original_breakbeat", lambda *a: b"song")
    monkeypatch.setattr(studio.music, "analyze_music",
                        lambda *a: {"beats": [0, 1, 2], "accents": [], "bpm": 120})
    monkeypatch.setattr(st, "file_uploader", lambda label, **kw: io.BytesIO(b"source")
                        if label == "Reference dance video" else None)
    report = dict(passed=True, frames=360, active_fraction=.96, issues=[])
    monkeypatch.setattr(studio, "inspect_driver", lambda *_: (report, []))
    monkeypatch.setattr(studio, "slow_motion", lambda _: b"slow")
    monkeypatch.setattr(studio, "modal_configured", lambda: True)
    monkeypatch.setattr(studio, "photo_ready", lambda *_: True)
    calls = []

    def capture(sheet, index, anchor, video, driver, *, approved, reviewed):
        assert approved and reviewed and video == b"source"
        assert sheet["require_identity"] and sheet["closing_face"]
        calls.append((index, anchor))
        return "simulated"

    monkeypatch.setattr(studio, "submit", capture)
    root = Path(__file__).resolve().parents[1]
    app = AppTest.from_file(root/"streamlit_app.py", default_timeout=90)
    app = app.switch_page("pages/0_Dance_Studio.py").run()

    def button(label):
        return next(b for b in app.button if b.label == label)

    def click(label):
        button(label).click().run()
        assert not app.error and not app.exception

    def tick(label):
        next(b for b in app.checkbox if b.label.startswith(label)).check().run()
        assert not app.error and not app.exception

    assert app.selectbox[1].value == "Standing + floor · private photos"
    click("Score the routine")
    signature, sheet, _ = app.session_state["dance_score"]
    assert "data:image" not in json.dumps(sheet)
    assert button("Render this take").disabled
    click("Prepare ¼-speed review")
    tick("I reviewed both speeds")
    tick("I have rights")
    for index in (0, 1, 3, 4):
        next(s for s in app.selectbox if s.label == "Take to render or replace").select_index(index).run()
        assert button("Render this take").disabled
        tick("I approve rendering charges")
        click("Render this take")
    assert calls == [(0, standing), (1, floor), (3, floor), (4, floor)]
    (tmp_path/"footwork.png").write_bytes(photo("lime"))
    app.run()
    assert not any(b.label == "Render this take" for b in app.button)
    click("Score the routine")
    assert app.session_state["dance_score"][0] != signature
    assert not any(b.label == "Render this take" for b in app.button)
    assert len(app.session_state["dance_work"]["jobs"]) == 4
    click("Switch inputs and clear this workspace")
    assert not app.session_state["dance_work"]["jobs"]
    assert button("Render this take").disabled
