import io
import json
import zipfile

import pytest

from silver_screen.dance_stage import CAMERAS, ENVIRONMENTS, stage_export, stage_html, stage_timeline


@pytest.fixture
def sheet():
    return {
        "duration": 15, "fps": 24, "size": [720, 1280],
        "music": {"beats": [0, .5, 1], "downbeats": [0, 13.5], "accents": [2.25]},
        "takes": [{"prompt": "sensitive"}], "anchor": b"private reference",
        "shots": [
            {"start": 0, "end": 14, "active": True, "move": "Toprock"},
            {"start": 14, "end": 15, "active": False, "move": "Baby freeze"},
        ],
    }


@pytest.mark.parametrize("camera", CAMERAS)
def test_continuous_camera_and_musical_arrival(sheet, camera):
    data = stage_timeline(sheet, camera)
    frames = data["frames"]
    assert len(frames) == 360 and data["width"] / data["height"] == 9 / 16
    assert frames[0]["light"] > frames[12]["light"] > frames[18]["light"] == 0
    assert frames[54]["light"] == .72 and frames[54]["beat"] == 3
    positions = [f["position"] for f in frames]
    assert all(pos == positions[-1] for pos in positions[324:])
    if camera == "Locked wide":
        assert all(pos == positions[0] for pos in positions)
    else:
        assert positions[323] != positions[324]
        axis = 2 if camera == "Slow dolly in" else 0
        assert all(abs(b[axis] - a[axis]) < .02 for a, b in zip(positions, positions[1:]))


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_export_is_portable_and_has_no_private_media(sheet, environment):
    sheet["shots"][0]["move"] = "</script><img src=x onerror=alert()>"
    with zipfile.ZipFile(io.BytesIO(stage_export(sheet, environment=environment))) as z:
        html = z.read("stage.html").decode()
        assert html == stage_html(sheet, environment=environment)
        assert "three.js authors" in html and "THREE.PerspectiveCamera" in html
        assert "<script src" not in html and "<img" not in html
        assert "sensitive" not in html and "private reference" not in html
        assert json.loads(z.read("timeline.json"))["environment"] == environment
        assert b"registerHyperFrames" in z.read("adapters.mjs")
        title = z.read("index.html").decode()
        assert "<img" not in title and "sensitive" not in title
        assert 'data-duration="15.0"' in title and 'data-composition-id="stage"' in title
        assert b"useCurrentFrame()" in z.read("Composition.jsx")


def test_reject_invalid_settings(sheet):
    with pytest.raises(ValueError):
        stage_html(sheet, camera="unknown")
    sheet["shots"].pop()
    with pytest.raises(ValueError):
        stage_timeline(sheet)


def test_rehearsal_projection_omits_uncertain_joints_and_never_exports_track(sheet):
    from silver_screen.dance_stage import rehearsal_html
    sheet.update(camera="Locked wide", environment="Cinema")
    driver = (dict(frames=2, fps=24, width=720, height=1280),
              [{"left_shoulder": (.5,.3,0,.95), "left_elbow":(.4,.5,0,.1),
                "arbitrary": "private metadata"}, {}])
    html = rehearsal_html(sheet, driver)
    assert '"bones":[[0.0,0.0,0.0],null' in html and "private metadata" not in html
    assert '"bones":' not in stage_html(sheet)


def test_audio_preview_is_local_and_never_embedded_in_graphics_project(sheet):
    import shutil
    from silver_screen.dance_music import original_breakbeat
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg required for private audio preview")
    preview = stage_html(sheet, audio=original_breakbeat(1))
    assert "data:audio/mpeg;base64," in preview
    with zipfile.ZipFile(io.BytesIO(stage_export(sheet))) as archive:
        assert all(b"data:audio" not in archive.read(f) for f in archive.namelist())
