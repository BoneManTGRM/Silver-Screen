"""One approved, operator-initiated five-second pilot. Never run by app startup.

An existing private volume holds a no-overwrite claim *before* submission. An
uncertain submission exhausts the claim. Review uses the same ID, never a retry.
"""
import argparse
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time

from . import chispa, dance_studio as studio, dance_trials as trials, modal_renderer, private_cast
from .modal_clip_archive import CLIPS_VOLUME, MODAL_RENDER_ID


def score():
    audio = studio.music.original_breakbeat(5, 120)
    sheet = studio.plan(
        audio, 5, 120, ["Toprock", "Six-step"], "Mischievous smile", .89,
        "Breaking · battle", "Pro", "Locked wide portrait shot with room for the entire dancer and her shoes",
        "Amber theater spot, dim audience, vintage projector and polished wooden floor matching the reference photo",
        "Preview", True, "Match the original cream striped tracksuit, navy trousers with gold stripes and worn red sneakers",
        "Cinema", 30,
    )
    return sheet, audio


def submit_once(volume, anchor, sheet, audio, *, request, expires, approved):
    if not approved or not re.fullmatch(r"[a-f0-9]{32}", request) or not 0 < expires - time.time() <= 1200:
        raise ValueError("Missing or expired single-render approval.")
    if not studio.modal_configured() or not studio.photo_ready(anchor):
        raise ValueError("Private worker and verified standing photo required.")
    # Force=False is essential even after crashes and overlapping deploys.
    with volume.batch_upload(force=False) as upload:
        upload.put_file(BytesIO(b"reserved\n"), f"/pilot-{request}.claim")
    if time.time() >= expires:
        raise ValueError("Approval expired before submission.")
    print("Dance pilot reserved one attempt.", flush=True)
    job = trials.submit_trial(trials.DANCER, sheet, 0, 720, anchor, audio, approved=approved,
                              reviewed=True, duration=5, freestyle=True)
    if not MODAL_RENDER_ID.fullmatch(job):
        raise ValueError("Unrecognized job identifier.")
    print("Dance pilot submitted", job, flush=True)
    try:
        modal_renderer.remember_modal_render(job, 5)
    except Exception:
        print("Dance pilot receipt pending. Use the existing job ID.", flush=True)
    return job


def check_clip(data, sheet, anchor):
    with TemporaryDirectory() as folder:
        path = Path(folder, "pilot.mp4")
        path.write_bytes(data)
        probe = subprocess.run([
            "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-i", str(path),
            "-show_entries", "stream=codec_name,channels,sample_rate,width,height,nb_frames,avg_frame_rate,duration",
            "-of", "json",
        ], check=True, timeout=60, capture_output=True)
        print("Dance pilot streams", json.loads(probe.stdout)["streams"], flush=True)
    report = trials.check_freestyle(data, sheet, 5, anchor)
    counts = Counter(i["code"] for i in report["issues"])
    review = report["identity_review"]
    print("Dance pilot inspection", json.dumps({
        "frames": report["frames"], "active": round(report["active_fraction"], 3),
        "face_checked": review["compared_frames"], "face_matches": review["matched_frames"],
        "closing_matches": review["closing_matched_frames"], "passed": report["passed"],
        "issue_intervals": dict(counts.most_common(16)),
    }), flush=True)


def observe(job, sheet, anchor):
    if not MODAL_RENDER_ID.fullmatch(job):
        raise ValueError("Invalid job ID.")
    client = modal_renderer.ModalComfyUIClient()
    start = time.monotonic()
    for poll in range(245):
        result = client.get_prediction(job, prefer_saved=(poll == 0))
        if result["status"] == "succeeded":
            data = client.read_output(result)
            stats = result.get("render_stats", {})
            print("Dance pilot completed", job, "archived", bool(result.get("archived")),
                  {k: stats[k] for k in ("gpus", "gpu_worker_seconds", "observed_peak_mib") if k in stats},
                  flush=True)
            check_clip(data, sheet, anchor)
            return
        if result["status"] == "failed":
            detail = result.get("error", "").lower()
            category = next((token for token in ("out of memory", "disk space", "time limit", "failed verification",
                            "could not start", "functiontimeout", "notfound", "could not accept",
                            "rejected", "lacks", "timeout", "calledprocesserror", "runtimeerror")
                            if token in detail), "worker failure")
            print("Dance pilot unsuccessful", job, category, flush=True)
            return
        if poll % 5 == 0:
            print("Dance pilot processing", int(time.monotonic() - start), "seconds.", flush=True)
        time.sleep(12)
    print("Dance pilot pending. Review by ID only.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--review-id")
    group.add_argument("--approve-one", metavar="REQUEST_ID")
    parser.add_argument("--expires", type=int, default=0)
    args = parser.parse_args()
    if args.approve_one and time.time() >= args.expires:
        print("Dance pilot skipped expired request.", flush=True)
        return
    import modal
    with private_cast.unlock() as folder:
        anchor = (Path(folder) / chispa.MOVES["Call-out"][0]).read_bytes()
    sheet, audio = score()
    job = args.review_id
    if not job:
        job = submit_once(modal.Volume.from_name(CLIPS_VOLUME), anchor, sheet, audio,
                          request=args.approve_one, expires=args.expires, approved=bool(args.approve_one))
    observe(job, sheet, anchor)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Keep credentials, private media and upstream responses out of operator logs.
        print("Dance pilot stopped", type(exc).__name__, "No automatic resubmission.", flush=True)
        raise SystemExit(1) from None
