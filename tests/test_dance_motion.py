import json
import re
import shutil
import subprocess

import pytest

from silver_screen.ai_video import VideoGenerationError
from silver_screen.dance_motion import DanceClient, MOVES, _MODELS, choreography, trim_reference


def test_target_timing_and_counts():
    shots = choreography(beats=[i * 0.5 for i in range(30)])
    assert [s["end"] for s in shots] == [2, 5, 6.5, 8, 12, 14, 15]
    assert [s["move"] for s in shots] == [
        "Toprock", "Six-step", "Coffee grinder", "Kick-through", "Windmill", "Baby freeze", "Baby freeze",
    ]
    assert shots[1]["beats"] == [0, .5, 1, 1.5, 2, 2.5]
    assert shots[4]["power"] and not shots[-1]["active"]
    assert sum(s["end"] - s["start"] for s in shots if s["active"]) == 14
    assert all(a["end"] == b["start"] for a, b in zip(shots, shots[1:]))


def test_custom_combinations_snap_to_actual_beats_and_limit_shot_duration():
    assert len(MOVES) == 14
    shots = choreography(15, ["Flare", "Chair freeze"], [0, 7.32, 8.01])
    assert [s["end"] for s in shots] == [3.66, 7.32, 11.16, 15]
    assert all(0 < s["end"] - s["start"] <= 5 for s in shots)
    assert "brake" in shots[2]["direction"]
    with pytest.raises(ValueError):
        choreography(15, ["not a move"])
    with pytest.raises(ValueError):
        choreography(2, list(MOVES))


@pytest.mark.skipif(not all(map(shutil.which, ["ffmpeg", "ffprobe"])), reason="Requires FFmpeg")
def test_reference_trim_preserves_frame_count_and_deletes_audio(tmp_path):
    driver = tmp_path / "driver.mov"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x128:rate=30",
        "-f", "lavfi", "-i", "sine", "-t", "1", "-threads", "1", str(driver),
    ], check=True)
    clip = tmp_path / "trim.mp4"
    clip.write_bytes(trim_reference(driver, .25, 1, fps=24))
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-of", "json", str(clip),
    ]))
    stream, = info["streams"]
    assert stream["codec_type"] == "video"
    assert (stream["width"], stream["height"], stream["nb_frames"]) == (720, 1280, "18")
    with pytest.raises(ValueError, match="ended"):
        trim_reference(driver, .25, 2)


def test_direct_graph_routes_rgb_and_identity_separately(monkeypatch):
    monkeypatch.setenv("SILVER_SCREEN_COMFYUI_URL", "http://127.0.0.1:8188")
    monkeypatch.delenv("SILVER_SCREEN_COMFYUI_TOKEN", raising=False)
    client = DanceClient()
    uploads = []
    graph = {}

    def request(route, data=None, **kwargs):
        if route == "/upload/image":
            name = re.search(br'filename="(.+?)"', data)[1].decode()
            uploads.append((name, data))
            return json.dumps({"name": name}).encode()
        if route.startswith("/object_info/"):
            key = route.split("/")[-1]
            if key == "WanAnimate2ToVideo":
                return json.dumps({key: {}}).encode()
            field, filename = _MODELS[key]
            return json.dumps({key: {"input": {"required": {field: [[filename]]}}}}).encode()
        assert route == "/prompt"
        graph.update(json.loads(data)["prompt"])
        return b'{"prompt_id":"take"}'

    monkeypatch.setattr(client, "_request", request)
    settings = dict(seed=12, image="data:image/jpeg;base64,YQ==", duration=1.5, fps=24)
    with pytest.raises(VideoGenerationError):
        client.create_prediction("performance", reference=b"", **settings)
    assert not uploads
    result = client.create_prediction("performance", reference=b"0000ftypdriver", **settings)
    assert result["id"] == "take"
    assert b"0000ftypdriver" in uploads[0][1]
    assert graph["8"]["inputs"]["image"] == uploads[1][0]
    assert graph["9"]["inputs"]["file"] == uploads[0][0]
    assert graph["14"]["class_type"] == "WanAnimate2ToVideo"
    assert graph["14"]["inputs"]["pose_video"] == ["10", 0]
    assert graph["14"]["inputs"]["reference_image"] == ["8", 0]
    assert graph["14"]["inputs"]["length"] == 37
    assert graph["17"]["inputs"]["trim_amount"] == ["14", 3]
    assert graph["19"]["inputs"]["length"] == 36
    assert graph["20"]["inputs"]["fps"] == 24


def test_rejects_unsecured_remote_and_incompatible_renderer(monkeypatch):
    monkeypatch.setenv("SILVER_SCREEN_COMFYUI_URL", "http://example.com")
    monkeypatch.delenv("SILVER_SCREEN_COMFYUI_TOKEN", raising=False)
    with pytest.raises(VideoGenerationError, match="HTTPS"):
        DanceClient()
    monkeypatch.setenv("SILVER_SCREEN_COMFYUI_URL", "http://localhost:8188")
    client = DanceClient()
    calls = []
    monkeypatch.setattr(client, "_request", lambda path, data: calls.append(path) or b"{}")
    with pytest.raises(VideoGenerationError, match="WanAnimate2ToVideo"):
        client.create_prediction("test", seed=12, image="identity", reference=b"0000ftypdriver", duration=2)
    assert calls == ["/object_info/WanAnimate2ToVideo"]


def test_power_reference_requires_consistent_low_rotation():
    from math import sin, cos, tau

    from silver_screen.dance_motion import rotation_evidence

    def pose(angle, upright=False):
        sample = {}
        for side, sign in (("left_", 1), ("right_", -1)):
            for name, length, height in (("hip", .09, .52), ("shoulder", .15, .25 if upright else .52),
                                         ("ankle", .34, .8)):
                offset = .30 if name == "shoulder" and not upright else 0
                sample[side + name] = (.5 + sign * length * cos(angle) - offset * sin(angle), height,
                                       sign * length * sin(angle) + offset * cos(angle), .95)
        return sample

    angles = [i * tau / 24 for i in range(25)]
    assert rotation_evidence([pose(a) for a in angles], 9/16)
    assert rotation_evidence([pose(-a) for a in angles], 9/16)
    assert not rotation_evidence([pose(a, True) for a in angles], 9/16)
    assert not rotation_evidence([pose(0)] * 60, 9/16)
    partial = [pose(a) for a in angles[:15]]
    assert not rotation_evidence(partial + partial[::-1] + partial, 9/16)
    assert not rotation_evidence(partial + [{}] + partial, 9/16)
