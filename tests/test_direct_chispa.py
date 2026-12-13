"""Check the opt-in character locally. Neither renderer can send a prediction."""

import base64
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

from PIL import Image
import pytest
from streamlit.testing.v1 import AppTest

from silver_screen import chispa, comfyui, modal_renderer, seedance
from silver_screen.ai_video import VideoGenerationError
from silver_screen.direct_generation import prepare_wan_reference

PAGE = Path(__file__).resolve().parents[1] / "pages" / "0_Direct_Create.py"


@pytest.fixture
def studio(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(chispa, "ASSETS", tmp_path)
    for i, (_, (name, _)) in enumerate(chispa.MOVES.items()):
        Image.new("RGB", (360, 640), (i * 90, 125, 36)).save(tmp_path / name)
    monkeypatch.setattr(modal_renderer, "modal_configured", lambda: True)
    monkeypatch.setattr(modal_renderer, "recent_modal_renders", lambda: [])
    monkeypatch.setattr(comfyui, "comfyui_ready", lambda kind: True)
    monkeypatch.setattr(comfyui, "video_controls_ready", lambda kind: True)
    monkeypatch.setattr(seedance, "seedance_configured", lambda: True)
    monkeypatch.delenv("SILVER_SCREEN_CAST_LIBRARY_DIR", raising=False)
    provider = Mock()
    provider.create_prediction.side_effect = VideoGenerationError("Offline test stopped at the boundary.")
    monkeypatch.setattr(comfyui, "make_comfyui_client", lambda **kwargs: provider)
    monkeypatch.setattr(seedance, "SeedanceVideoClient", lambda: provider)
    app = AppTest.from_file(PAGE).run()
    assert not app.exception and all("Chispa" not in item.label for item in app.checkbox)
    app.radio[0].set_value("Video clip").run()
    assert not app.exception and app.text_area[0].value == "" and not app.checkbox(key="direct-chispa").value
    return app, provider


def generate(app):
    return next(item for item in app.button if item.label == "Generate")


def test_chispa_defaults_to_toprock_and_uses_selected_frame_on_explicit_generate(studio):
    app, provider = studio
    app.checkbox(key="direct-chispa").check().run()
    assert not app.exception and app.selectbox(key="direct-chispa-move").value == "Toprock"
    assert app.text_area[0].value == chispa.motion_prompt("Toprock")
    assert next(box for box in app.selectbox if box.label == "Render model").value.startswith("Wan 2.2 14B")
    app.selectbox(key="direct-chispa-move").select("Footwork").run()
    assert app.text_area[0].value == chispa.motion_prompt("Footwork")
    new_prompt = "A vertical video. Chispa rocks back on her heel and smiles."
    app.text_area[0].set_value(new_prompt)
    provider.create_prediction.assert_not_called()
    generate(app).click().run()
    assert not app.exception
    provider.create_prediction.assert_called_once()
    args, kwargs = provider.create_prediction.call_args
    assert args[0].startswith(new_prompt)
    assert kwargs["wan_14b"] and kwargs["duration"] == 5 and kwargs["video_size"] == (720, 1280)
    assert kwargs["allow_retake"] is False and kwargs["check_face"] and kwargs["check_body"]
    expected, _ = prepare_wan_reference(chispa.ASSETS / "footwork.png", (720, 1280),
                                        wan_14b=True, preserve_framing=True)
    assert base64.b64decode(kwargs["image"].split(",")[1]) == expected
    app.checkbox(key="direct-chispa").uncheck().run()
    assert not app.exception and app.text_area[0].value == ""
    provider.create_prediction.assert_called_once()


def test_seedance_uses_chispa_as_first_frame_without_real_person_asset(studio):
    app, provider = studio
    app.radio[1].set_value(seedance.SEEDANCE_LABEL).run()
    app.checkbox(key="direct-chispa").check().run()
    app.selectbox(key="direct-chispa-move").select("Freeze").run()
    assert not app.exception and app.text_area[0].value == chispa.motion_prompt("Freeze")
    provider.create_prediction.assert_not_called()
    generate(app).click().run()
    assert not app.exception
    provider.create_prediction.assert_called_once()
    args, kwargs = provider.create_prediction.call_args
    assert args[0] == chispa.motion_prompt("Freeze")
    assert kwargs["duration"] == 5 and kwargs["ratio"] == "9:16" and not kwargs["portrait_asset"]
    with Image.open(BytesIO(base64.b64decode(kwargs["image"].split(",")[1]))) as frame:
        assert frame.getpixel((10, 10))[0] == pytest.approx(180, abs=3)


def test_text_only_backend_and_missing_frames_never_silently_drop_the_character(studio):
    app, provider = studio
    app.radio[1].set_value("Replicate").run()
    app.checkbox(key="direct-chispa").check().run()
    assert not app.exception and generate(app).disabled
    assert any("Choose ComfyUI" in item.value for item in app.info)
    for path in chispa.available_moves().values():
        path.unlink()
    app.radio[1].set_value("ComfyUI").run()
    assert not app.exception and generate(app).disabled
    assert any("missing" in item.value for item in app.error)
    provider.create_prediction.assert_not_called()


def test_direct_link_is_consumed_and_does_not_reset_manual_edits(studio):
    _, provider = studio
    app = AppTest.from_file(PAGE.parents[1] / "streamlit_app.py").switch_page("pages/0_Direct_Create.py")
    app.query_params["character"] = "chispa"
    app.query_params["other"] = "keep"
    app.run()
    assert not app.exception and app.radio[0].value == "Video clip"
    assert app.query_params == {"other": "keep"}
    assert app.checkbox(key="direct-chispa").value
    assert app.selectbox(key="direct-chispa-move").value == "Toprock"
    app.selectbox(key="direct-chispa-move").select("Footwork").run()
    assert app.selectbox(key="direct-chispa-move").value == "Footwork"
    app.checkbox(key="direct-chispa").uncheck().run()
    assert not app.checkbox(key="direct-chispa").value
    app.radio[0].set_value("Image").run()
    assert not app.exception and app.radio[0].value == "Image"
    provider.create_prediction.assert_not_called()


@pytest.mark.parametrize("move", ["Toprock", "Footwork", "Freeze"])
def test_cast_handoff_clears_action_shot_and_selects_requested_move(studio, move):
    app, provider = studio
    app.checkbox(key="direct-action-shot-list").check().run()
    assert app.checkbox(key="direct-action-shot-list").value
    app.session_state["open_chispa_dance"] = move
    app.run()
    assert not app.exception and "open_chispa_dance" not in app.session_state
    assert not app.checkbox(key="direct-action-shot-list").value
    assert app.checkbox(key="direct-chispa").value
    assert app.selectbox(key="direct-chispa-move").value == move
    assert app.text_area[0].value == chispa.motion_prompt(move)
    app.checkbox(key="direct-chispa").uncheck().run()
    assert not app.checkbox(key="direct-chispa").value
    provider.create_prediction.assert_not_called()


def test_chispa_request_cannot_replace_an_active_render(studio):
    app, provider = studio
    app.radio[0].set_value("Image").run()
    job = {"backend": "Replicate", "model": "existing", "prediction": {"id": "in-progress", "status": "starting"}}
    app.session_state["direct_create_job"] = job
    app.session_state["open_chispa_dance"] = "Freeze"
    app.query_params["character"] = "chispa"
    app.run()
    assert not app.exception and app.radio[0].value == "Image" and generate(app).disabled
    assert app.session_state["direct_create_job"] == job
    assert "open_chispa_dance" not in app.session_state and "character" not in app.query_params
    provider.create_prediction.assert_not_called()


def test_all_pose_expression_combinations_are_distinct():
    prompts = {chispa.motion_prompt(move, phrase, face)
               for move in chispa.MOVES for phrase in chispa.ROUNDS[move] for face in chispa.EXPRESSIONS}
    assert len(prompts) == 96
    assert all("knees tracking" in p and "96 BPM" in p for p in prompts)


def test_personalized_prompt_is_used_on_submission(studio):
    app, provider = studio
    app.checkbox(key="direct-chispa").check().run()
    app.selectbox(key="direct-chispa-move").select("Call-out").run()
    app.selectbox(key="phrase-Call-out").select("Crowd check").run()
    app.selectbox(key="expression-Call-out").select("Wink").run()
    expected = chispa.motion_prompt("Call-out", "Crowd check", "Wink")
    assert app.text_area[0].value == expected
    provider.create_prediction.assert_not_called()
    generate(app).click().run()
    assert provider.create_prediction.call_args.args[0].startswith(expected)
