"""Verify native episode joins while keeping audio and format changes on the encoder."""
from pathlib import Path
import shutil
import subprocess

import pytest

from silver_screen import ai_video, cinematic_continuity
from silver_screen.native_cut import native_cut
from silver_screen.direct_generation import finish_short_video


def test_initial_episode_assembly_keeps_the_explicit_mode(monkeypatch):
    modes = []

    def assemble(queue, root, *, mode, **kwargs):
        modes.append(mode)
        return {}

    monkeypatch.setattr(cinematic_continuity, "_assemble_verified", assemble)
    for queue in ({"initialTransitionMode": "off"}, {}):
        ai_video.assemble_verified_production(queue, Path("."), complete=True)
    assert modes == ["off", "auto"]


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="Requires FFmpeg")
def test_native_frames_and_fallbacks(tmp_path):
    def take(name, *, width=288, audio=False):
        path = tmp_path / name
        source = ["-f", "lavfi", "-i", f"testsrc2=size={width}x512:rate=24"]
        if audio:
            source += ["-f", "lavfi", "-i", "sine=frequency=660"]
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *source, "-t", "1", "-threads", "2",
                        "-c:v", "libx264", "-preset", "ultrafast", str(path)], check=True)
        return path

    def decoded(path):
        return subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path),
                                        "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"])

    reference = take("native.mp4")
    joined = tmp_path / "joined.mp4"
    assert native_cut([reference, reference], joined)
    frames = decoded(reference) * 2
    assert decoded(joined) == frames
    master = finish_short_video(joined, tmp_path / "master.mp4", seconds=2)
    assert decoded(master) == frames
    original = joined.read_bytes()
    for other in (take("size.mp4", width=320), take("sound.mp4", audio=True)):
        assert not native_cut([reference, other], joined)
        assert joined.read_bytes() == original
