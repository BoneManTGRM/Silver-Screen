"""Offline Wan-Dancer contracts. No inference, downloads or external calls."""
import io
import json
import re
import shutil
import wave

import pytest

from silver_screen.ai_video import VideoGenerationError
from silver_screen.dance_dancer import DancerClient, SIZES, WEIGHTS, _graph, prepare_audio


def _audio(seconds):
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((2, 2, 48000, 0, "NONE", ""))
        for i in range(seconds):
            stream.writeframes(bytes([i + 1, 0, i + 2, 0]) * 48000)
    return output.getvalue()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="Requires FFmpeg")
def test_extracts_exact_stereo_window():
    data = _audio(15)
    with wave.open(io.BytesIO(prepare_audio(data, 5, start=8)), "rb") as stream:
        assert stream.getparams()[:4] == (2, 2, 48000, 240000)
        assert stream.readframes(1) == b"\x09\0\x0a\0"
        stream.setpos(239999)
        assert stream.readframes(1) == b"\x0d\0\x0e\0"
    with pytest.raises(ValueError, match="too short"):
        prepare_audio(data, 10, start=8)


@pytest.mark.parametrize("duration", [5, 10, 15])
@pytest.mark.parametrize("size", SIZES)
def test_audio_conditioning_reaches_both_passes_and_only_refined_output_is_saved(duration, size):
    graph = _graph("dance", 10, size, duration, "anchor.jpg", "score.wav", .7)
    assert graph["20"]["inputs"]["num_segments"] == duration // 5
    assert graph["20"]["inputs"]["segment_length"] == 149
    context = graph["8"]["inputs"]["audio"]
    assert graph["20"]["inputs"]["audio"] == context
    if duration == 5:
        assert context[1] == 0
        assert graph[context[0]] == {
            "class_type": "AudioConcat",
            "inputs": {"audio1": ["2", 0], "audio2": ["2", 0], "direction": "after"},
        }
    else:
        assert context == ["2", 0]
        assert all(n["class_type"] != "AudioConcat" for n in graph.values())
    assert graph["23"]["inputs"]["audio"] == ["20", 2]
    assert graph["8"]["inputs"]["video_frames"] == graph["23"]["inputs"]["video_frames"] == 149
    for key, audio_key in (("12", "8"), ("26", "23")):
        node = graph[key]
        assert node["class_type"] == "WanDancerVideo"
        fields = node["inputs"]
        assert fields["audio_encoder_output"] == [audio_key, 0]
        assert fields["length"] == 149
        assert (fields["width"], fields["height"]) == size
    assert graph["26"]["inputs"]["mask"] == ["20", 1]
    assert graph["32"]["inputs"] == {"images": ["31", 0], "fps": 30}
    assert [k for k, n in graph.items() if n["class_type"] == "SaveVideo"] == ["33"]
    assert graph["33"]["inputs"]["video"] == ["32", 0]
    assert all(re.search(r"/resolve/[0-9a-f]{40}/", url) and re.fullmatch("[a-f0-9]{64}", digest)
               for url, digest in WEIGHTS.values())
    assert all(path.split("/")[-1] in json.dumps(graph) for path in WEIGHTS)


def test_client_preflights_before_upload(monkeypatch):
    monkeypatch.setenv("SILVER_SCREEN_COMFYUI_URL", "http://localhost:8188")
    monkeypatch.delenv("SILVER_SCREEN_COMFYUI_TOKEN", raising=False)
    client = DancerClient()
    uploads, graph = [], {}
    available = []
    missing = {"AudioConcat"}

    def request(route, data=None, **kwargs):
        if route.startswith("/object_info/"):
            kind = route.split("/")[-1]
            if kind in missing:
                return b"{}"
            opts = {key: [available] for key in ("unet_name", "clip_name", "vae_name", "lora_name")}
            return json.dumps({kind: {"input": {"required": opts}}}).encode()
        if route == "/upload/image":
            filename = re.search(br'filename="(.+?)"', data)[1].decode()
            uploads.append((filename, data))
            return json.dumps(dict(name=filename)).encode()
        assert route == "/prompt"
        graph.update(json.loads(data)["prompt"])
        return b'{"prompt_id": "job"}'

    monkeypatch.setattr(client, "_request", request)
    kwargs = dict(image="data:image/jpeg;base64,YQ==", seed=100)
    with pytest.raises(VideoGenerationError, match="stereo"):
        client.create_prediction("dance", audio=_audio(1), **kwargs)
    with pytest.raises(VideoGenerationError, match="AudioConcat"):
        client.create_prediction("dance", audio=_audio(5), **kwargs)
    assert not uploads
    missing.clear()
    with pytest.raises(VideoGenerationError, match="missing"):
        client.create_prediction("dance", audio=_audio(5), **kwargs)
    assert not uploads
    available.extend(name.split("/")[-1] for name in WEIGHTS)
    result = client.create_prediction("dance", audio=_audio(5), **kwargs)
    assert result["id"] == "job"
    assert uploads[0][0].endswith(".wav") and b"audio/wav" in uploads[0][1]
    assert len(uploads) == 2 and uploads[0][1].count(_audio(5)) == 1
    assert graph["2"]["inputs"]["audio"] == uploads[0][0]
    assert graph["1"]["inputs"]["image"] == uploads[1][0]
    missing.add("AudioConcat")
    for duration in (10, 15):
        client.preflight(duration)
