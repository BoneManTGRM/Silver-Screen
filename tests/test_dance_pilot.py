from contextlib import contextmanager
import time

import pytest

from silver_screen import dance_pilot as pilot


class Volume:
    def __init__(self):
        self.claimed = set()

    @contextmanager
    def batch_upload(self, *, force):
        assert not force
        yield self

    def put_file(self, file, path):
        if path in self.claimed:
            raise FileExistsError
        self.claimed.add(path)


def test_paid_request_is_one_shot_even_after_lost_response(monkeypatch):
    calls = []
    volume = Volume()
    args = dict(request="1"*32, expires=int(time.time())+600, approved=True)
    monkeypatch.setattr(pilot.studio, "modal_configured", lambda: True)
    monkeypatch.setattr(pilot.studio, "photo_ready", lambda img: img == b"verified")

    def fake(*a, **kw):
        calls.append((a, kw))
        raise TimeoutError

    monkeypatch.setattr(pilot.trials, "submit_trial", fake)
    for update in ({"expires": 1}, {"expires": time.time()+9000}, {"approved": False}, {"request": "../"}):
        with pytest.raises(ValueError):
            pilot.submit_once(volume, b"verified", {}, b"beat", **(args | update))
    with pytest.raises(ValueError):
        pilot.submit_once(volume, b"invalid", {}, b"beat", **args)
    assert not calls and not volume.claimed
    with pytest.raises(TimeoutError):
        pilot.submit_once(volume, b"verified", {}, b"beat", **args)
    with pytest.raises(FileExistsError):
        pilot.submit_once(volume, b"verified", {}, b"beat", **args)
    assert len(calls) == 1
    assert calls[0][0] == (pilot.trials.DANCER, {}, 0, 720, b"verified", b"beat")
    assert calls[0][1] == dict(approved=True, reviewed=True, duration=5, freestyle=True)


def test_pilot_freestyle_recipe():
    sheet, audio = pilot.score()
    assert sheet["duration"] == 5 and sheet["music"]["bpm"] == 120 and sheet["fps"] == 30
    assert sheet["size"] == (432, 768) and sheet["require_identity"]
    assert [s["move"] for s in sheet["shots"]] == ["Toprock", "Six-step"]
    assert audio.startswith(b"RIFF")


def test_observe_never_submits(monkeypatch):
    job = "fc-" + "3" * 26
    class Client:
        def get_prediction(self, ref, prefer_saved):
            assert ref == job
            return dict(status="succeeded", archived=True)
        def read_output(self, result):
            return b"frames"
    monkeypatch.setattr(pilot.modal_renderer, "ModalComfyUIClient", Client)
    monkeypatch.setattr(pilot.trials, "submit_trial", lambda *_: pytest.fail("submitted twice"))
    calls = []
    monkeypatch.setattr(pilot, "check_clip", lambda *a: calls.append(a))
    pilot.observe(job, {}, b"photo")
    assert calls == [(b"frames", {}, b"photo")]
