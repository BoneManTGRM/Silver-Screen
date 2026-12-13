from io import BytesIO
import json
import shutil
import subprocess

from PIL import Image
import pytest

from silver_screen import dance_storyboard as board
from silver_screen.dance_music import original_breakbeat


def photo(color):
    buf = BytesIO()
    Image.new("RGB", (90, 160), color).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def score():
    return {
        "duration": 3,
        "music": {"beats": [0, .5, 1, 1.5, 2, 2.5]},
        "shots": [
            {"move": "Toprock", "start": 0, "end": 1},
            {"move": "Windmill", "start": 1, "end": 2},
            {"move": "Baby freeze", "start": 2, "end": 2.5},
            {"move": "Baby freeze", "start": 2.5, "end": 3},
        ],
    }


def test_pose_choices_and_fallback(score):
    assert board._cuts(dict.fromkeys(["Toprock", "Footwork", "Call-out", "Freeze"], b"x"), score) == [
        ("Toprock", "Toprock", 12), ("Call-out", "Toprock", 12),
        ("Footwork", "Windmill", 24), ("Freeze", "Baby freeze", 24),
    ]
    assert {pose for pose, _, _ in board._cuts({"Footwork": b"x"}, score)} == {"Footwork"}
    with pytest.raises(ValueError):
        board.storyboard({}, score, b"")
    with pytest.raises(ValueError):
        board._card(b"not a photo", "Toprock", "Toprock", 1, 2)


@pytest.mark.skipif(not shutil.which("ffprobe") or not shutil.which("ffmpeg"), reason="needs FFmpeg")
def test_cpu_storyboard_real_mp4(score, tmp_path):
    stills = {pose: photo(color) for pose, color in zip(
        ["Toprock", "Call-out", "Footwork", "Freeze"], ["red", "lime", "blue", "white"])}
    data = board.storyboard(stills, score, original_breakbeat(3))
    path = tmp_path / "preview.mp4"
    path.write_bytes(data)
    report = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]))
    video, audio = report["streams"]
    assert (video["codec_name"], video["width"], video["height"]) == ("h264", 540, 960)
    assert video["r_frame_rate"] == "24/1" and video["nb_frames"] == "72"
    assert (audio["codec_name"], audio["channels"], audio["sample_rate"]) == ("aac", 2, "48000")
    assert report["format"]["tags"]["title"] == "Pose preview"
    rgb = subprocess.check_output([
        "ffmpeg", "-loglevel", "error", "-i", str(path), "-vf", "crop=4:4,scale=1:1",
        "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
    for n, color in ((0, "red"), (11, "red"), (12, "lime"), (24, "blue"), (48, "white")):
        expected = Image.new("RGB", (1, 1), color).getpixel((0, 0))
        assert tuple(rgb[n*3:n*3+3]) == pytest.approx(expected, abs=8)


def test_storyboard_is_opt_in_private_and_invalidates_on_changes(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from silver_screen import chispa, dance_studio

    monkeypatch.setattr(chispa, "ASSETS", tmp_path)
    for name, _ in chispa.MOVES.values():
        (tmp_path / name).write_bytes(photo("green"))
    monkeypatch.setattr(dance_studio.music, "original_breakbeat", lambda *a: b"song")
    monkeypatch.setattr(dance_studio.music, "analyze_music",
                        lambda *a: {"beats": [0, 1, 2], "accents": [], "bpm": 120})
    calls = []

    def encode(stills, sheet, audio):
        calls.append((set(stills), audio))
        return b"preview"

    monkeypatch.setattr(board, "storyboard", encode)
    root = Path(__file__).resolve().parents[1]
    app = AppTest.from_file(root/"streamlit_app.py", default_timeout=90)
    app = app.switch_page("pages/0_Dance_Studio.py").run()
    label = "Preview still photos with music"
    next(b for b in app.selectbox if b.label == "Private identity anchor").select("Toprock").run()

    def click(text):
        next(b for b in app.button if b.label == text).click().run()
        assert not app.exception and not app.error

    click("Score the routine")
    assert not calls and any(t.label == "Camera guide only · no dancer" for t in app.toggle)
    click(label)
    app.run()
    assert "pose_storyboard" in app.session_state and calls == [(set(chispa.MOVES), b"song")]
    (tmp_path / "freeze.png").write_bytes(photo("red"))
    app.run()
    assert "pose_storyboard" not in app.session_state
    click(label)
    signature, sheet, _ = app.session_state["dance_score"]
    app.session_state["dance_score"] = (signature, sheet, b"new score")
    app.run()
    assert "pose_storyboard" not in app.session_state
    click(label)
    assert calls[-1][1] == b"new score"
    next(b for b in app.selectbox if b.label == "Private identity anchor").select("Session upload").run()
    click("Score the routine")
    assert "pose_storyboard" not in app.session_state and all(b.label != label for b in app.button)
    app.selectbox[0].select("Authorized adult performer").run()
    click("Score the routine")
    assert all(b.label != label for b in app.button) and len(calls) == 3
    app.selectbox[0].select("Lucía “Chispa” Reyes").run()
    next(b for b in app.selectbox if b.label == "Private identity anchor").select("Toprock").run()
    click("Score the routine")
    click(label)
    monkeypatch.setattr(chispa, "ASSETS", None)
    app.run()
    assert "pose_storyboard" not in app.session_state and all(b.label != label for b in app.button)
