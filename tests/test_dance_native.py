"""Native worker boundaries and ComfyUI graph structure. No paid calls."""
import shutil
import subprocess

import pytest

from silver_screen import dance_dancer, dance_motion, dance_native
from silver_screen.ai_video import VideoGenerationError


def test_animate_single_graph_keeps_every_real_frame_and_discards_the_overlap():
    for fps in (16, 24):
        for frames in range(fps // 4, 5 * fps + 1):
            graph = dance_motion._graph("identity", "motion", 123, (720, 1280), frames,
                                        fps, "anchor.jpg", "driver.mp4")
            assert sum(n["class_type"] == "SaveVideo" for n in graph.values()) == 1
            head = graph["14"]["inputs"]
            assert head["length"] <= 81 and head["length"] % 4 == 1
            assert graph["20"]["inputs"]["fps"] == fps
            assert graph["19"]["inputs"]["length"] == frames
            if frames <= 81:
                assert graph["19"]["inputs"]["image"] == ["18", 0]
                assert frames <= head["length"] < frames + 4
                assert "22" not in graph
                continue
            tail = graph["22"]["inputs"]
            assert head["length"] == 81 and tail["length"] % 4 == 1
            assert tail["continue_motion"] == ["18", 0] and tail["video_frame_offset"] == ["14", 5]
            for slot in ("positive", "positive_pose", "reference_image", "pose_video",
                         "clip_vision_output", "clip_vision_output_pose", "reference_image_strength"):
                assert tail[slot] == head[slot]
            assert graph["23"]["inputs"]["seed"] == 122
            assert graph["23"]["inputs"]["latent_image"] == ["22", 2]
            assert graph["24"]["inputs"]["trim_amount"] == ["22", 3]
            trim = graph["26"]["inputs"]
            assert trim["batch_index"] == ["22", 4]
            assert 1 <= trim["length"] < tail["length"]
            assert graph["27"]["inputs"] == {"images.image0": ["18", 0], "images.image1": ["26", 0]}
            assert graph["19"]["inputs"]["image"] == ["27", 0]
            # Native node reads one picture before the offset if continue_motion is given.
            offset = head["length"] - 1
            in_order = list(range(head["length"])) + list(range(offset + 1, offset + 1 + trim["length"]))
            assert in_order == list(range(frames))


def test_preflight_continuation_fails_before_upload(monkeypatch):
    monkeypatch.setenv("SILVER_SCREEN_COMFYUI_URL", "http://127.0.0.1:8188")
    monkeypatch.delenv("SILVER_SCREEN_COMFYUI_TOKEN", raising=False)
    client = dance_motion.DanceClient()
    monkeypatch.setattr(client, "preflight", lambda: None)
    monkeypatch.setattr(client, "_json", lambda route: {})
    monkeypatch.setattr(client, "_upload_driver", lambda data: pytest.fail("unexpected upload"))
    with pytest.raises(VideoGenerationError, match="continuations"):
        client.create_prediction("dance", seed=11, duration=4, reference=b"0000ftypvideo", image="still")


def test_official_dancer_adapter_used_in_both_passes():
    name = "lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors"
    url, sha = dance_dancer.WEIGHTS["loras/" + name]
    assert url.endswith("/loras/" + name)
    assert sha == "85c4a61c30e0497aa44b91d93a893b624708461a56fe5485183b28fa07e2dfb3"
    graph = dance_dancer._graph("break", 13, (432, 768), 5, "still.jpg", "music.wav", .8)
    assert graph["14"]["inputs"]["lora_name"] == graph["28"]["inputs"]["lora_name"] == name


@pytest.fixture
def silent_driver(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("Requires FFmpeg and FFprobe")
    source = tmp_path / "test.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:size=720x1280:rate=24",
        "-frames:v", "24", "-c:v", "libx264", "-preset", "ultrafast", "-threads", "1", str(source)
    ], check=True)
    return source.read_bytes()


def test_short_driver_cannot_be_padded_into_a_longer_take(monkeypatch, silent_driver):
    from deploy.modal import worker
    settings = dict(image="photo", reference=silent_driver, duration=1, fps=24, video_size=(720, 1280))
    dance_native.require_driver(settings)
    settings["duration"] = 2
    monkeypatch.setattr(shutil, "disk_usage", lambda *a: pytest.fail("unexpected model provisioning"))
    monkeypatch.setattr(worker, "_start_comfy_server", lambda: pytest.fail("unexpected inference"))
    with pytest.raises(VideoGenerationError, match="complete silent"):
        worker._dance_take("to the beat", settings)


def test_native_metadata_is_file_evidence_only(silent_driver):
    settings = dict(duration=1, fps=24, video_size=(720, 1280))
    valid = dance_native.measurements(silent_driver, settings, music_driven=False)
    assert valid == dict(target_fps=24, target_frames=24, conditioning_windows=1, decoded_frames=24,
                         native_format="matched", width=720, height=1280, audio_present=False)
    mismatched = dance_native.measurements(silent_driver, dict(settings, duration=4), music_driven=False)
    assert mismatched["native_format"] == "mismatch" and mismatched["conditioning_windows"] == 2
    assert mismatched["target_frames"] == 96 and mismatched["decoded_frames"] == 24
    bad = dance_native.measurements(b"partial", dict(settings, duration=15), music_driven=True)
    assert bad["native_format"] == "unverified" and bad["target_frames"] == 447 and bad["target_fps"] == 30
    assert dance_native.measurements(b"partial", {}, music_driven=True)["target_frames"] == 149
    assert dance_native.measurements(b"partial", {}, music_driven=False) == {"native_format": "unverified"}
