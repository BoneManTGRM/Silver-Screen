"""Negative controls for original recovery, pre-charge checks and delivered motion."""
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from silver_screen import dance_quarantine as decisions, dance_studio as studio
from silver_screen.ai_video import VideoGenerationError
from silver_screen.dance_review import review_summary
from silver_screen.modal_clip_archive import delete_saved_media

JOB = "fc-" + "4" * 26
CLIP = b"testftyp-original skipped in future productions"


class Archive:
    def __init__(self):
        self.files = {JOB + ".mp4": CLIP}
        self.writes = 0

    def read_file(self, path):
        if path not in self.files:
            raise FileNotFoundError
        yield self.files[path][:9]
        yield self.files[path][9:]

    def remove_file(self, path):
        if self.files.pop(path.lstrip("/"), None) is None:
            raise FileNotFoundError

    @contextmanager
    def batch_upload(self, *, force):
        def save(file, name):
            key = name.lstrip("/")
            if key in self.files and not force:
                raise FileExistsError
            self.files[key] = file.read()
            self.writes += 1
        yield SimpleNamespace(put_file=save)


@pytest.fixture
def archive(monkeypatch):
    monkeypatch.setattr(decisions, "_seen", set())
    return Archive()


def test_private_rejection_survives_restart_and_never_changes_the_original(archive):
    assert not decisions.rejected(CLIP, render_id=JOB, volume=archive)
    for _ in range(2):
        decisions.mark_rejected(JOB, CLIP, confirmed=True, volume=archive)
    assert archive.writes == 1
    assert archive.files == {JOB+".mp4": CLIP, JOB+".rejected": sha256(CLIP).digest()}
    decisions._seen.clear()
    assert not decisions.rejected(CLIP+b"repair", render_id=JOB, volume=archive)
    assert decisions.rejected(CLIP, render_id=JOB, volume=archive)
    assert decisions.rejected(CLIP)
    with pytest.raises(ValueError, match="rejected"):
        studio.assemble({"takes": [{}]}, {0:(CLIP,dict(passed=True))}, b"", b"", False)
    delete_saved_media(archive, JOB, image=False)
    assert set(archive.files) == {JOB+".deleted"}


def test_do_not_persist_unreviewed_wrong_or_deleted_originals(archive):
    for job, data, confirmed in [("../x", CLIP, True), (JOB, CLIP, False), (JOB, CLIP+b"other", True)]:
        with pytest.raises(ValueError):
            decisions.mark_rejected(job, data, confirmed=confirmed, volume=archive)
    archive.files[JOB+".deleted"] = b"1"
    with pytest.raises(ValueError):
        decisions.mark_rejected(JOB, CLIP, confirmed=True, volume=archive)
    assert archive.writes == 0 and not decisions.rejected(CLIP)


def test_decode_invalid_native_motion_before_calling_worker(monkeypatch):
    image = BytesIO()
    Image.new("RGB",(108,192)).save(image, "PNG")
    monkeypatch.setattr(studio, "modal_configured", lambda: True)
    monkeypatch.setattr(studio, "modal_function", lambda *a,**kw: pytest.fail("GPU was contacted"))
    video = b"bad-ftyp"
    sheet = dict(takes=[dict(start=0, end=2, motion="test", prompt="test")], size=(720,1280))
    driver = dict(passed=True, prepared_window=True, fps=24, width=720, height=1280, frames=48,
                  digest=sha256(video).hexdigest())
    with pytest.raises(VideoGenerationError, match="complete silent"):
        studio.submit(sheet,0,image.getvalue(),video,(driver,[]),approved=True,reviewed=True)


def test_motion_approval_does_not_transfer_to_different_move():
    video = b"approved"
    sheet = dict(duration=2, shots=[dict(move="Toprock",start=0,end=2)])
    report = dict(passed=True, digest=sha256(video).hexdigest(),
                  motion_signature=studio._motion_signature(sheet))
    assert studio.verified_driver(sheet,video,report)
    sheet["shots"][0]["move"]="Windmill"
    assert not studio.verified_driver(sheet,video,report)


def _pose(sign=1, arms=1):
    return {side + k: (.4, y, 0, 1) for side in ("left_", "right_")
            for k, y in [("hip",.5), ("knee",.5+.1*sign), ("ankle",.5+.2*sign),
                         ("shoulder", .3), ("elbow",.3+.08*arms), ("wrist",.3+.16*arms)]}


def test_body_median_cannot_mask_wrong_arms_or_reuse_last_source_frame():
    ref = [_pose()]*24
    match = studio.match_motion(ref, [_pose(arms=-1)]*24, 0, 24, 9/16)
    assert match["degrees_p90"] < 1 and match["arm_degrees_p90"] > 170
    qc = {"issues":[]}
    studio.check_motion_match(qc,match,0,24)
    assert not qc["passed"] and qc["issues"][0]["code"] == "limb_motion_mismatch"
    assert studio.match_motion(ref, ref, 1, 24, 9/16)["coverage"] == 0


def test_every_delivered_shot_uses_its_own_reference_origin_and_rechecks_rotation(monkeypatch):
    sheet = dict(duration=2, fps=24, takes=[dict(start=0,end=1),dict(start=1,end=2)],
                 shots=[dict(move="Toprock", start=0,end=1), dict(move="Windmill",power=True,start=1,end=2)])
    incoming = (dict(width=720,height=1280,fps=24), [_pose()]*24)
    outgoing = (dict(width=720,height=1280,fps=24), [_pose(-1)]*24)
    accepted = {i:(b"valid", dict(passed=True)) for i in range(2)}
    monkeypatch.setattr(studio.music,"deliver_takes",lambda *a,**kw:(b"final", {}))
    def inspect(*a,**kw):
        return dict(width=1080,height=1920,fps=24,frames=48,issues=[]), incoming[1] + outgoing[1]
    monkeypatch.setattr(studio,"inspect",inspect)
    for refs in ([incoming,outgoing],(incoming[0], incoming[1]+outgoing[1])):
        _,_,qc=studio.assemble(sheet,accepted,b"music",None,True,drivers=refs)
        assert [m["coverage"] for m in qc["take_matches"]] == [1.,1.]
        assert [i["code"] for i in qc["issues"]] == ["rotation_unconfirmed"]
        assert qc["issues"][0]["first_frame"] == 24
        assert review_summary(qc)["take_matches"][1]["end_frame"] == 48
    _,_,bad = studio.assemble(sheet,accepted,b"music",None,True,drivers=[incoming,incoming])
    assert any(i["code"]=="limb_motion_mismatch" and i["first_frame"]==24 for i in bad["issues"])
    accepted[1][1]["take_digest"] = sha256(b"replaced").hexdigest()
    with pytest.raises(ValueError, match="changed"):
        studio.assemble(sheet,accepted,b"music",None,True)


def test_flagged_frame_comparison_finds_longest_face_interval_and_true_frame(tmp_path):
    import subprocess
    from silver_screen.dance_frames import comparisons, picture

    report = dict(frames=12,fps=24,passed=False,issues=[
        dict(code="unsupported_balance",first_frame=0,end_frame=12),
        dict(code="identity_drift",first_frame=0,end_frame=1),
        dict(code="identity_drift",first_frame=6,end_frame=12)])
    chosen = comparisons(report)[0]
    assert (chosen["code"], chosen["focus"], chosen["last"]) == ("identity_drift",8,11)
    file = tmp_path/"example.mp4"
    subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=black:size=80x144:rate=24",
                    "-vf","drawbox=c=white:t=fill:enable='eq(n,8)'","-frames:v","12",
                    "-c:v","libx264","-bf","3",str(file)],check=True)
    for i in (0,7,8,9,11):
        with Image.open(BytesIO(picture(file.read_bytes(), i))) as frame:
            assert (frame.convert("L").getpixel((30,30))>230)==(i==8)
    with pytest.raises(ValueError):
        picture(file.read_bytes(),12)


def test_private_screening_and_explicit_rejection_avoid_new_jobs(archive, monkeypatch, tmp_path):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from silver_screen import dance_library, dance_frames, chispa

    Image.new("RGB",(90,160),"olive").save(tmp_path/"callout.png")
    monkeypatch.setattr(chispa,"ASSETS",tmp_path)
    monkeypatch.setattr(dance_library,"modal_configured",lambda: True)
    monkeypatch.setattr(dance_library,"_volume",lambda: archive)
    monkeypatch.setattr(decisions,"_volume",lambda: archive)
    monkeypatch.setattr(dance_library,"_picture",lambda data: "12 frames")
    monkeypatch.setattr(studio,"submit",lambda *a,**kw:pytest.fail("Unexpected generation"))
    frames=[]
    def picture(data, frame):
        assert data == CLIP
        frames.append(frame)
        return (tmp_path/"callout.png").read_bytes()
    monkeypatch.setattr(dance_frames,"picture",picture)
    def inspect(clip,seconds,**opts):
        assert clip == CLIP and opts["require_identity"] and opts["anchor"]
        span = dict(start=.25, end=.5, first_frame=6, end_frame=12)
        return dict(passed=False,frames=12,fps=24,width=90,height=160,active_fraction=.4,
                    issues=[dict(code="identity_drift", **span)], repairs=[span]), []
    monkeypatch.setattr(studio,"inspect",inspect)
    app=AppTest.from_file(Path(__file__).resolve().parents[1]/"streamlit_app.py",default_timeout=80)
    app.switch_page("pages/0_Dance_Studio.py")
    app.query_params.update({"view":"saved","take":JOB})
    app.run()
    def click(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception and not any("stopped" in e.value for e in app.error)
    assert not archive.writes
    click("Open saved clip")
    click("Inspect this take")
    click("Show this frame")
    assert frames == [8] and not archive.writes
    click("Mark original as rejected")
    assert any("Rejected for production" in e.value for e in app.error)
    assert archive.writes == 1 and archive.files[JOB+".mp4"] == CLIP
    assert not any(b.label == "Mark original as rejected" for b in app.button)
