"""Archive browsing uses an in-memory read-only volume and local FFmpeg."""
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from silver_screen import dance_library as library


DANCE, DIRECT, IMAGE, DELETED, PENDING, BOGUS = ("fc-" + str(i)*26 for i in range(1, 7))
MP4 = b"\x00\x00\x00\x20ftypisomexample"


class Volume:
    def __init__(self):
        self.reads = []
        self.files = {
            DANCE+".mp4": MP4,
            DANCE+".json": json.dumps({"render_stats": {
                "model": "Wan-Dancer", "seed": 72, "gpu_worker_seconds": 10.9,
                "observed_peak_mib": 45000, "untrusted": "NEVER-OUTPUT",
            }}).encode(),
            DIRECT+".mp4": MP4+b"two",
            DIRECT+".json": b'{"render_stats":{"model":"NEVER-OUTPUT"}}',
            IMAGE+".png": b"private still",
            DELETED+".deleted": b"\n",
            DELETED+".mp4": MP4,
            PENDING+".5.submitted": b"\n",
            BOGUS+".mp4": b"bad",
        }

    def iterdir(self, path, recursive=False):
        assert path == "/" and not recursive
        self.reads.append(path)
        return [SimpleNamespace(path=name, size=len(blob), mtime=1700000000+i)
                for i,(name,blob) in enumerate(self.files.items())]

    def read_file(self, path):
        self.reads.append(path)
        if path not in self.files:
            raise FileNotFoundError(path)
        yield self.files[path]


@pytest.fixture
def volume(monkeypatch):
    volume = Volume()
    monkeypatch.setattr(library, "_volume", lambda: volume)
    monkeypatch.setattr(library, "modal_configured", lambda: True)
    monkeypatch.delenv("SILVER_SCREEN_HTTP_RENDER_PREVIEW", raising=False)
    return volume


def app():
    return AppTest.from_string(
        "import streamlit as st\n"
        "from silver_screen import dance_library as lib\n"
        "st.session_state['inspect'] = lib.render_library()\n"
        "st.session_state['selected'] = lib.selected_take_id()\n",
        default_timeout=45,
    ).run()


def click(view, action):
    view.button(key="dance_library_"+action).click().run()
    assert not view.error and not view.exception


def test_list_reads_only_sidecars_and_respects_deletions(volume):
    index = library._recent()
    assert list(index)[0] == DANCE
    assert "Wan-Dancer" in index[DANCE] and "UTC" in index[DANCE]
    assert DIRECT in index and PENDING in index
    assert IMAGE not in index and DELETED not in index
    assert "NEVER-OUTPUT" not in str(index)
    assert not any(path.endswith((".mp4", ".png")) for path in volume.reads)
    assert library._open(DELETED) is None
    assert DELETED+".mp4" not in volume.reads
    assert all(library._open(key) is None for key in (PENDING, BOGUS, IMAGE))
    assert IMAGE+".png" not in volume.reads
    with pytest.raises(ValueError):
        library._open("../"+DANCE)


def test_reruns_do_not_download_or_inspect_and_selection_resets_preview(volume, monkeypatch):
    monkeypatch.setattr(library, "_picture", lambda _: "72 frames")
    monkeypatch.setenv("SILVER_SCREEN_HTTP_RENDER_PREVIEW", "1")
    view = app()
    assert not volume.reads and view.session_state["selected"] is None
    click(view, "refresh")
    assert view.selectbox[0].value == DANCE
    click(view, "open")
    assert view.session_state["selected"] == DANCE
    assert view.session_state["inspect"] is None
    assert any("72 frames" in m.value for m in view.markdown)
    assert any(f"](/renders/{DANCE})" in m.value for m in view.markdown)
    assert any("45,000 MiB" in c.value and "Seed 72" in c.value for c in view.caption)
    assert not any("NEVER-OUTPUT" in m.value for m in [*view.caption,*view.markdown])
    assert len(view.get("video")) == 1 and len(view.get("download_button")) == 1
    reads = volume.reads.copy()
    click(view, "inspect")
    assert view.session_state["inspect"] == MP4
    view.run()
    assert view.session_state["inspect"] is None
    view.selectbox[0].select(DIRECT).run()
    assert not view.exception and view.session_state["selected"] is None
    assert not view.get("video") and reads == volume.reads
    click(view, "open")
    assert view.session_state["selected"] == DIRECT
    click(view, "close")
    assert view.session_state["selected"] is None and not view.get("download_button")


def test_id_lookup_and_failed_refresh_clear_state(volume, monkeypatch):
    monkeypatch.setattr(library, "_picture", lambda _: "72 frames")
    view = app()
    view.radio[0].set_value("Render ID").run()
    view.text_input[0].set_value("../"+DANCE).run()
    assert view.warning and not volume.reads
    view.text_input[0].set_value(" "+DANCE+" ").run()
    assert not volume.reads
    click(view, "open")
    assert view.session_state["selected"] == DANCE
    assert not any("/renders/" in m.value for m in view.markdown)

    def failed():
        raise RuntimeError("NEVER-OUTPUT")
    monkeypatch.setattr(library, "_volume", failed)
    click(view, "open")
    assert view.warning and "NEVER-OUTPUT" not in view.warning[0].value
    assert view.session_state["selected"] is None and not view.get("video")
    view.radio[0].set_value("Recent clips").run()
    click(view, "refresh")
    assert view.warning and "NEVER-OUTPUT" not in view.warning[0].value
    monkeypatch.setattr(library, "modal_configured", lambda: False)
    view.run()
    assert not view.button and not view.exception


def test_deleted_after_open_cannot_be_reopened_from_stale_selection(volume, monkeypatch):
    monkeypatch.setattr(library, "_picture", lambda _: "72 frames")
    view = app()
    click(view, "refresh")
    click(view, "open")
    volume.files[DANCE+".deleted"] = b"\n"
    click(view, "open")
    assert not view.get("video") and view.session_state["selected"] is None
    click(view, "refresh")
    assert not view.exception and view.selectbox[0].value != DANCE


@pytest.mark.skipif(not all(map(shutil.which, ("ffmpeg","ffprobe"))), reason="Needs FFmpeg")
def test_archive_original_and_metadata_measured_from_file(tmp_path: Path, volume):
    movie = tmp_path / "native.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=144x256:r=24:d=1",
                    "-f", "lavfi", "-i", "anullsrc=d=1:cl=stereo", "-c:v", "libx264",
                    "-threads", "2", "-c:a", "aac", str(movie)], check=True, timeout=30)
    volume.files[DANCE+".mp4"] = movie.read_bytes()
    take = library._open(DANCE)
    assert take.original == movie.read_bytes()
    assert take.picture == "144 × 256 · 24 fps · 24 frames · 1.000 s · Stereo"
    assert take.worker.startswith("Wan-Dancer · Seed 72")


def test_player_link_prefills_only_valid_id_and_requires_explicit_read(volume, monkeypatch):
    monkeypatch.setattr(library, "_picture", lambda _: "72 frames")
    view = app()
    view.query_params.update(view="saved", take=DANCE)
    view.run()
    assert not view.exception and not volume.reads
    assert view.radio[0].value == "Render ID" and view.text_input[0].value == DANCE
    click(view, "open")
    assert view.session_state["selected"] == DANCE
    reads = volume.reads.copy()
    view.query_params["take"] = "../" + DIRECT
    view.run()
    assert not view.exception and view.radio[0].value == "Recent clips"
    assert not view.text_input and not view.get("video")
    assert view.session_state["selected"] is None
    assert reads == volume.reads


def test_pending_job_links_to_player_without_creating_another_job(volume, monkeypatch):
    monkeypatch.setenv("SILVER_SCREEN_HTTP_RENDER_PREVIEW", "1")
    view = app()
    click(view, "refresh")
    view.selectbox[0].select(PENDING).run()
    click(view, "open")
    assert view.info and any(f"](/renders/{PENDING})" in m.value for m in view.markdown)
    assert not view.get("video") and not view.get("download_button")


def test_unverified_timing_preserves_original_and_disables_inspection(volume, monkeypatch):
    def unsupported(_):
        raise ValueError("NEVER-SHARE")

    monkeypatch.setattr(library, "_picture", unsupported)
    view = app()
    click(view, "refresh")
    click(view, "open")
    assert view.warning and "NEVER-SHARE" not in view.warning[0].value
    assert view.session_state["selected"] == DANCE and view.session_state["inspect"] is None
    assert view.button(key="dance_library_inspect").disabled
    assert view.get("video") and view.get("download_button")


def test_native_mismatch_warns_with_measured_and_requested_frames(volume, monkeypatch):
    monkeypatch.setattr(library, "_picture", lambda _: "120 frames")
    volume.files[DANCE+".json"] = json.dumps({"render_stats": {
        "model": "Wan-Dancer", "native_format": "mismatch", "target_fps": 30, "target_frames": 149,
    }}).encode()
    view = app()
    click(view, "refresh")
    click(view, "open")
    assert "Native format mismatch" in view.warning[0].value
    assert any("Target 149 frames at 30 fps" in c.value for c in view.caption)
    assert any("120 frames" in item.value for item in view.markdown)


def test_receipt_and_later_local_rejection_show_on_original(volume, monkeypatch):
    from hashlib import sha256
    from silver_screen import dance_quarantine
    monkeypatch.setattr(dance_quarantine, "_seen", set())
    monkeypatch.setattr(library, "_picture", lambda _: "72 frames")
    volume.files[DANCE+".rejected"] = sha256(MP4).digest()
    view = app()
    click(view, "refresh")
    view.button(key="dance_library_open").click().run()
    assert not view.exception and "Rejected for production" in view.error[0].value
    assert view.get("download_button") and view.get("video")
    view.selectbox[0].select(DIRECT).run()
    click(view, "open")
    assert not view.error
    reads = volume.reads.copy()
    dance_quarantine._remember(sha256(MP4+b"two").digest())
    view.run()
    assert not view.exception and "Rejected for production" in view.error[0].value
    assert reads == volume.reads
