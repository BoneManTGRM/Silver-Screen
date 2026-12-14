import io
import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from silver_screen import dance_studio as studio


def test_iphone_entry_and_original_score_without_keys(monkeypatch):
    monkeypatch.setattr("silver_screen.chispa.ASSETS", None)
    root = Path(__file__).resolve().parents[1]
    app = AppTest.from_file(root / "streamlit_app.py", default_timeout=60)
    app = app.switch_page("pages/0_Dance_Studio.py").run()
    assert not app.exception and not app.error
    app.button[0].click().run()
    assert not app.exception and not app.error
    _, sheet, audio = app.session_state["dance_score"]
    assert audio.startswith(b"RIFF") and sheet["music"]["bpm"] == 120
    assert [s["end"] for s in sheet["takes"]] == [2, 5, 8, 12, 15]
    assert sheet["takes"][-1]["moves"] == ["Baby freeze", "Baby freeze"]
    assert len(sheet["performance"]) == 360
    assert "data:image" not in json.dumps(sheet)
    assert not any("Render this take" == b.label for b in app.button)


def test_submit_binds_approval_and_driver_to_exact_take(monkeypatch):
    monkeypatch.setattr(studio, "modal_configured", lambda: True)
    calls = []
    def spawn(*args):
        calls.append(args)
        return SimpleNamespace(object_id="test-job")
    monkeypatch.setattr(studio, "modal_function", lambda *a, **k: (None, SimpleNamespace(spawn=spawn)))
    monkeypatch.setattr(studio, "validate_worker_input", lambda kwargs: None)  # Trim is a tuple in this fixture.
    monkeypatch.setattr(studio.motion, "trim_reference", lambda path, a, b, fps: (a, b, fps))
    sheet = dict(takes=[dict(start=8, end=12, motion="windmill", prompt="test")], size=(720,1280))
    driver = (dict(passed=True, digest=sha256(b"driver").hexdigest()), [])
    buf = io.BytesIO()
    Image.new("RGB", (360,640), "red").save(buf, "PNG")
    args = sheet, 0, buf.getvalue()
    for approved, reviewed, video in [(False, True, b"driver"), (True, False, b"driver"), (True, True, b"x")]:
        with pytest.raises(ValueError):
            studio.submit(*args, video, driver, approved=approved, reviewed=reviewed)
    assert not calls
    job = studio.submit(*args, b"driver", driver, approved=True, reviewed=True)
    assert job == "test-job" and len(calls) == 1
    kind, _, settings = calls[0]
    assert kind == "dance" and settings["reference"] == (8,12,24)
    assert settings["motion_prompt"] == "windmill"


def test_pose_comparison_tolerates_shorter_limbs_and_rejects_inversion():
    def pose(scale):
        return {side + name: (.5, .5 + scale*i, 0, 1)
                for side in ("left_", "right_")
                for i, name in enumerate(("ankle", "knee", "hip", "shoulder", "elbow", "wrist"))}
    def error(scale):
        return studio.match_motion([pose(.08)], [pose(scale)], 0, 24, 9/16)["degrees_p90"]
    assert error(.05) < 1 and error(-.05) > 170


def test_cannot_assemble_rejected_shot():
    with pytest.raises(ValueError):
        studio.assemble({"takes": [{}]}, {0: (b"", {"passed":False})}, b"", b"", False)


def test_velocity_reversal_is_timed_relative_to_music():
    def frame(i):
        return {**{k: (.5,.5,0,1) for k in ("left_hip", "right_hip")},
                **{side+part:(.25 + abs(i-12)*.01,.5,0,1)
                   for side in ("left_", "right_") for part in ("wrist", "ankle")}}
    trajectory = [frame(i) for i in range(24)]
    result = studio.beat_alignment(trajectory, 24, 9/16, [0,.5], 0, 1)
    assert [x["nearest_hit_ms"] for x in result] == [None, 0]


def test_join_then_reject_static_delivery_and_review_each_frame(tmp_path, monkeypatch):
    """Exercise real concat, mixing, decode and playback without a GPU."""
    import shutil
    import subprocess
    from silver_screen import dance_temporal as qc

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Requires FFmpeg and ffprobe")

    class Empty:
        def __init__(self, *args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def inspect(self, _frame):
            return dict(points={}, issues=["pose_missing"])

    monkeypatch.setattr(qc, "PoseTracker", Empty)
    path = tmp_path / "base.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                    "color=black:s=144x256:r=24:d=1", "-c:v", "libx264", str(path)], check=True)
    accepted = {i: (path.read_bytes(), dict(passed=True)) for i in range(2)}
    sheet = dict(takes=[dict(start=0), dict(start=1)], duration=2)
    result, info, report = studio.assemble(sheet, accepted, studio.music.original_breakbeat(2), None, False)
    assert info["native"] == info["delivery"]
    assert report["frames"] == 48 and not report["passed"]
    assert len(report["repairs"]) == 2
    slow = tmp_path / "review.mp4"
    slow.write_bytes(studio.slow_motion(result))
    meta = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
        "stream=nb_frames,duration", "-of", "json", str(slow)]))["streams"][0]
    assert int(meta["nb_frames"]) == 48 and float(meta["duration"]) == pytest.approx(8, abs=.15)
