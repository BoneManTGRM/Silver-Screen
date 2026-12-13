"""Offline checks for the bundled fictional cast member and the personal cast boundary."""
from pathlib import Path

import pytest
from PIL import Image

from silver_screen import chispa
from streamlit.testing.v1 import AppTest

from silver_screen.ai_video import image_to_data_url
from silver_screen.cast_library import PHOTO_SLOTS, chispa_references, save_cast_photo, saved_cast_photos
from silver_screen.direct_generation import prepare_wan_reference
from silver_screen.star_profile import starter_payload

APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"


@pytest.fixture(autouse=True)
def synthetic_references(tmp_path, monkeypatch):
    folder = tmp_path / "test-cast"
    folder.mkdir()
    for name, _ in [*chispa.MOVES.values(), ("avatar.png", "")]:
        Image.new("RGB", (360, 640 if name != "avatar.png" else 360), "orange").save(folder / name)
    monkeypatch.setattr(chispa, "ASSETS", folder)


def test_chispa_reference_pack_is_usable_by_both_renderers():
    references = chispa_references()
    assert next(iter(references.values())).name == "toprock.png"
    assert references["Portrait · face"].name == "avatar.png"
    for path in references.values():
        data, size = prepare_wan_reference(path, (720, 1280), wan_14b=True)
        assert data.startswith(b"\xff\xd8") and size == (720, 1280)
        assert image_to_data_url(path).startswith("data:image/jpeg;base64,")
    profile = starter_payload("chispa")
    assert profile["lead_name"] == "Lucía “Chispa” Reyes"
    assert profile["mode"] == "fictional_character"
    assert "28-year-old" in profile["lead_appearance"]
    assert "white streak" in profile["identity_invariants"]


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SILVER_SCREEN_CAST_LIBRARY_DIR", raising=False)
    monkeypatch.delenv("REPLICATE_API_TOKEN", raising=False)
    monkeypatch.delenv("SILVER_SCREEN_VIDEO_BACKEND", raising=False)
    return AppTest.from_file(APP, default_timeout=12)


@pytest.mark.parametrize(("pose", "filename"), [("Toprock · full body", "toprock.png"), ("Portrait · face", "avatar.png")])
def test_cast_library_opens_chispa_with_chosen_anchor_without_rendering(studio, tmp_path, pose, filename):
    app = studio.switch_page("pages/0_Cast_Library.py").run()
    assert not app.exception
    app.selectbox[0].select(pose).run()
    cast = next(button for button in app.button if button.label.startswith("Cast Chispa"))
    cast.click().run()
    app.run()
    assert not app.exception
    assert app.selectbox[0].value == "chispa"
    assert app.selectbox(key="mode-chispa").value == "fictional_character"
    assert app.text_input(key="lead-name-chispa").value == "Lucía “Chispa” Reyes"
    assert app.selectbox(key="primary-image-chispa").options == [filename]
    assert not app.checkbox(key="authorization-chispa").value
    assert app.button(key="start-chispa").disabled
    assert not list(tmp_path.glob("runs/*"))
    app.selectbox[0].select("original_character").run()
    assert not app.exception
    assert not any(box.label in {"Chispa reference", "Primary identity anchor"} for box in app.selectbox)


def test_bundled_references_never_replace_or_become_deletable_personal_slots(studio, monkeypatch, tmp_path):
    root = tmp_path / "personal"
    monkeypatch.setenv("SILVER_SCREEN_CAST_LIBRARY_DIR", str(root))
    assert saved_cast_photos(root) == {}
    save_cast_photo(root, "Your photo", chispa_references()["Portrait · face"].read_bytes())
    before = (root / "lead.jpg").read_bytes()
    app = studio.switch_page("pages/0_Cast_Library.py").run()
    assert not app.exception
    assert next(box for box in app.selectbox if box.label == "Cast photo").options == list(PHOTO_SLOTS)
    assert [button.key for button in app.button if button.label == "Remove photo"] == ["remove-photo-Your photo"]
    app.selectbox[0].select("Portrait · face").run()
    assert saved_cast_photos(root) == {"Your photo": root / "lead.jpg"}
    assert (root / "lead.jpg").read_bytes() == before


@pytest.mark.parametrize(("page", "default"), [
    ("0_Star_Vehicle_Studio", "star_as_myself"),
    ("1_Full_Blueprint_Production", "blank_project"),
])
def test_studio_defaults_unchanged(studio, page, default):
    app = studio.switch_page(f"pages/{page}.py").run()
    assert not app.exception
    assert app.selectbox[0].value == default
    assert not any(box.label == "Chispa reference" for box in app.selectbox)


@pytest.mark.parametrize("pose", ["Toprock · full body", "Footwork", "Freeze", "Call-out"])
def test_cast_routes_to_video_with_correct_start_and_no_job(studio, pose):
    app = studio.switch_page("pages/0_Cast_Library.py").run()
    app.selectbox[0].select(pose).run()
    next(button for button in app.button if button.label == "Make a dance video").click().run()
    app.run()
    assert not app.exception
    assert app.selectbox(key="direct-chispa-move").value == pose.split(" · ")[0]
    assert app.radio(key="direct_create_output").value == "Video clip"
    assert "direct_create_job" not in app.session_state
