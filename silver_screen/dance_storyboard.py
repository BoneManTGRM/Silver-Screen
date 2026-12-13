"""Session-only photo storyboard. Never use the result for motion conditioning or QC."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import dance_music as music

_FPS = 24
_STANDING = ("Toprock", "Call-out", "Footwork", "Freeze")
_FLOOR = ("Footwork", "Freeze", "Toprock", "Call-out")


def _cuts(stills, sheet):
    """Use scored shot boundaries plus an opening audience reaction on a beat."""
    available = {name for name in _STANDING if stills.get(name)}
    if not available:
        raise ValueError("Choose at least one unlocked pose for a photo preview.")
    cuts = []
    previous = 0
    for shot in sheet["shots"]:
        move = shot["move"]
        start, end = (round(shot[k] * _FPS) for k in ("start", "end"))
        if start != previous or end <= start:
            raise ValueError("The storyboard needs contiguous scored shots.")
        order = _STANDING if move in ("Toprock", "Indian step") else _FLOOR
        if move.endswith("freeze"):
            order = ("Freeze", "Footwork", "Toprock", "Call-out")
        if move == "Call-out":
            order = ("Call-out", "Toprock", "Footwork", "Freeze")
        pose = next(name for name in order if name in available)
        if not start and pose == "Toprock" and "Call-out" in available:
            beats = [round(t * _FPS) for t in sheet["music"]["beats"]]
            candidates = [t for t in beats if 12 <= t <= end - 12]
            if candidates:
                split = min(candidates, key=lambda t: abs(t - end / 2))
                cuts.append((pose, move, split))
                start, pose = split, "Call-out"
        # Hold the same still across consecutive segments of the final freeze.
        if cuts and cuts[-1][:2] == (pose, move):
            start -= cuts.pop()[2]
        cuts.append((pose, move, end - start))
        previous = end
    if not cuts or previous != round(sheet["duration"] * _FPS) or len(cuts) > 96:
        raise ValueError("Check the scored duration and shot count.")
    return cuts


def _font(size):
    try:
        return ImageFont.truetype("DejaVuSans-Bold.ttf", size)
    except OSError:
        return ImageFont.load_default()


def _card(data, pose, move, index, count):
    # Keep the whole photograph inside the safe area even at maximum push-in.
    card = Image.new("RGB", (1080, 1920), "#111217")
    try:
        with Image.open(BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as original:
            if original.width * original.height > 30_000_000:
                raise ValueError("Choose a smaller pose image.")
            image = ImageOps.exif_transpose(original).convert("RGBA")
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Could not read the selected pose image.") from exc
    image = ImageOps.contain(image, (992, 1620), Image.Resampling.LANCZOS)
    card.paste(image, ((1080-image.width)//2, (1920-image.height)//2), image)
    pen = ImageDraw.Draw(card)
    amber = "#ffc37b"
    pen.rounded_rectangle((50, 55, 391, 125), radius=35, fill=amber)
    pen.text((220, 90), "Pose preview", font=_font(40), anchor="mm", fill="#151519")
    pen.text((1025, 90), f"Still  /  {pose}", font=_font(34), anchor="rm", fill="#eee9de")
    pen.text((54, 1825), f"Plan  /  {move}", font=_font(44), anchor="lm", fill="#eee9de")
    pen.text((1025, 1825), f"{index:02}  /  {count:02}", font=_font(34), anchor="rm", fill=amber)
    return card


def storyboard(stills: dict[str, bytes], sheet: dict, audio: bytes) -> bytes:
    """Return a labeled 540 × 960 H.264 photo edit with the original stereo score."""
    duration = sheet["duration"]
    music._validate(duration)
    cuts = _cuts(stills, sheet)
    with TemporaryDirectory(prefix="pose-preview-") as directory:
        root = Path(directory)
        track = root / "score"
        track.write_bytes(audio)
        music._decode(track, duration)
        inputs, filters = [], []
        for i, (pose, move, frames) in enumerate(cuts):
            path = root / f"card{i}.png"
            _card(stills[pose], pose, move, i+1, len(cuts)).save(path, compress_level=1)
            inputs.extend(["-threads", "1", "-i", str(path)])
            # Gentle alternating editorial pushes. Only the camera moves.
            sign = "-" if i % 2 == 0 else "+"
            zoom = f"1.015{sign}0.015*cos(PI*on/{max(frames-1,1)})"
            filters.append(
                f"[{i}:v]format=yuv444p,zoompan=z='{zoom}':x='(iw-iw/zoom)/2':"
                f"y='(ih-ih/zoom)/2':d={frames}:s=540x960:fps={_FPS}[v{i}]"
            )
        joins = "".join(f"[v{i}]" for i in range(len(cuts)))
        filters.append(f"{joins}concat=n={len(cuts)}:v=1:a=0,format=yuv420p[out]")
        output = root / "preview.mp4"
        music._run(
            "-filter_complex_threads", "1", *inputs, *music._INPUT, "-i", str(track),
            "-filter_complex", ";".join(filters), "-map", "[out]", "-map", f"{len(cuts)}:a:0",
            "-map_metadata", "-1", "-map_chapters", "-1", "-metadata", "title=Pose preview",
            "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "18",
            "-r", str(_FPS), "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
            "-t", str(duration), "-movflags", "+faststart", str(output), timeout=180,
        )
        return output.read_bytes()
