"""Chispa's acting cues and editable breaking phrases.

Sample the whole take once, then slice by time for individual shots. Facial
weights use MediaPipe Face Landmarker names and [0, 1] ranges. These curves
are rig targets, not measured motion or evidence that a video model followed
them. They never modify the supporting limbs or retime the reference video.
"""

from __future__ import annotations

import math
from itertools import cycle

from .star_profile import starter_payload


def chispa_prompt() -> str:
    """Reuse the authenticated cast's public description without reading images."""
    cast = starter_payload("chispa")
    return (
        "Live-action photographic footage of the same adult woman in the reference photo. "
        "Keep her face, stature, limb proportions and real skin texture through rotations. "
        f"{cast['lead_name']}. {cast['lead_appearance']}. {cast['wardrobe']}. "
        f"{cast['identity_invariants']}. Preserve the cheek stars and the tracksuit fit."
    )


# Each recipe is an independent facial pose. Expand bilateral actions at authoring
# time, leaving left and right independently addressable for the animator.
def _pose(direction: str, **weights: float) -> tuple[str, dict[str, float]]:
    channels = {}
    for name, weight in weights.items():
        if name.endswith("Both"):
            for side in ("Left", "Right"):
                channels[name[:-4] + side] = weight
        else:
            channels[name] = weight
    return direction, channels


_POSES = {
    "Mischievous smile": _pose("One corner curls first, cheeks rise and teeth catch the light.",
                               mouthSmileLeft=.84, mouthSmileRight=.53, cheekSquintBoth=.39,
                               browOuterUpLeft=.28, mouthUpperUpBoth=.23, jawOpen=.15),
    "Battle stare": _pose("Narrow the eyes and set the lips in a direct challenge.",
                          browDownBoth=.45, eyeSquintBoth=.29, mouthPressBoth=.46),
    "Playful arrogance": _pose("Cock the right brow and pinch the opposite dimple.",
                                browOuterUpRight=.7, mouthDimpleLeft=.62, mouthSmileLeft=.37),
    "Genuine laughter": _pose("Laugh on two short exhales, eyes crinkling and jaw bouncing.",
                               cheekSquintBoth=.76, mouthSmileBoth=.83, jawOpen=.58, eyeSquintBoth=.42),
    "Concentration": _pose("Draw the brows together and soften the jaw.",
                            browDownBoth=.32, mouthPressBoth=.18, eyeSquintBoth=.14),
    "Surprise": _pose("Brows jump, eyes widen and lips part into a small O.",
                       browInnerUp=.73, browOuterUpBoth=.64, eyeWideBoth=.62, jawOpen=.43, mouthFunnel=.32),
    "Side-eye": _pose("Flick both eyes left under one arched brow, then return.",
                      eyeLookOutLeft=.67, eyeLookInRight=.67, browOuterUpLeft=.54, mouthPucker=.25),
    "Wink": _pose("Wink the left eye once and settle into a knowing grin.",
                  eyeBlinkLeft=1, cheekSquintLeft=.52, mouthSmileLeft=.63, mouthSmileRight=.36),
    "Steady exhale": _pose("Relax the lower lip and breathe through parted lips.",
                            mouthFunnel=.37, jawOpen=.24, mouthLowerDownBoth=.13),
    "Power effort": _pose("Brace the jaw and exhale through a tight gap.",
                           browDownBoth=.49, noseSneerBoth=.15, mouthStretchBoth=.24, jawOpen=.16),
    "Victory beam": _pose("Flash a broad upper row of teeth with lifted cheeks.",
                          cheekSquintBoth=.64, mouthSmileBoth=.94, mouthUpperUpBoth=.3, jawOpen=.3),
    "Deadpan": _pose("Flatten the smile and keep both brows level.",
                      mouthPressBoth=.12, browDownBoth=.09),
    "Mock disbelief": _pose("Raise one brow high and pull the other side of the mouth down.",
                             browOuterUpLeft=.84, browDownRight=.3, mouthFrownRight=.42),
    "Proud calm": _pose("Settle into a closed smile with relaxed brows.",
                         mouthSmileBoth=.28, mouthClose=.25, cheekSquintBoth=.16),
    "Crowd whistle": _pose("Purse the lips into a bright whistle toward the crowd.",
                            mouthPucker=.79, mouthFunnel=.28, browOuterUpBoth=.32),
    "Suppressed laugh": _pose("Catch the laugh behind pressed lips as the cheeks fill.",
                               cheekPuff=.37, mouthPressBoth=.59, cheekSquintBoth=.52),
    "Curiosity": _pose("Lift the inner brows and let the lips fall slightly apart.",
                       browInnerUp=.46, jawOpen=.14, eyeWideBoth=.23),
    "Bring it": _pose("Give a one-sided nose wrinkle and a quick chin challenge.",
                      noseSneerRight=.53, browDownLeft=.46, mouthUpperUpRight=.41),
    "Beat count": _pose("Shape a quiet count with a slight lip tuck.",
                        mouthRollLower=.39, mouthFunnel=.16, jawOpen=.09),
    "Mock pout": _pose("Push the lower lip forward under raised inner brows.",
                       mouthShrugLower=.58, mouthFrownBoth=.54, browInnerUp=.47),
    "Crowd roar": _pose("Open the mouth on a short shout with eyes wide.",
                        jawOpen=.78, mouthStretchBoth=.47, eyeWideBoth=.38, browOuterUpBoth=.43),
    "Relief": _pose("Loosen the jaw and soften into a tired smile.",
                    jawOpen=.31, mouthSmileBoth=.32, browInnerUp=.24, eyeSquintBoth=.3),
    "Teasing scrunch": _pose("Scrunch the nose with a tight grin.",
                             noseSneerBoth=.54, mouthSmileBoth=.49, cheekSquintBoth=.46),
    "Doubt": _pose("Shift the lips right and squeeze the left eyelids.",
                   mouthRight=.52, eyeSquintLeft=.45, browInnerUp=.19),
    "Sneaky delight": _pose("Widen the eyes above a tiny closed-lip smile.",
                            eyeWideBoth=.48, mouthDimpleBoth=.34, mouthSmileBoth=.22),
    "All business": _pose("Tuck the lower lip briefly beneath a firm brow.",
                          mouthRollLower=.49, browDownBoth=.56, mouthPressBoth=.28),
    "Warm thanks": _pose("Raise the cheeks softly and draw the inner brows upward.",
                         mouthSmileBoth=.59, cheekSquintBoth=.31, browInnerUp=.29),
    "Goofy puff": _pose("Inflate both cheeks and raise the brows in time.",
                        cheekPuff=.73, mouthClose=.64, browOuterUpBoth=.59),
    "Cool dismissal": _pose("Push one lip corner sideways and lower the right brow.",
                            mouthLeft=.46, mouthDimpleLeft=.38, browDownRight=.29),
    "Breathless awe": _pose("Open the jaw softly and round the lips in awe.",
                            jawOpen=.39, mouthFunnel=.55, browInnerUp=.32, eyeWideBoth=.25),
    "Quiet resolve": _pose("Draw both corners in and press the top lip down.",
                           mouthPressBoth=.33, mouthRollUpper=.22, eyeSquintBoth=.26),
    "Half laugh": _pose("Let out a short asymmetric chuckle.",
                        mouthSmileRight=.8, mouthSmileLeft=.44, cheekSquintRight=.52, jawOpen=.33),
}
EXPRESSIONS = {name: direction for name, (direction, _) in _POSES.items()}


# Phrases use the same move keys as dance_motion. A phrase supplies the order,
# never proof of a safe transition. Every power entry still needs motion review.
COMBINATIONS = {
    "Red lace challenge": ("Toprock", "Six-step", "Coffee grinder", "Kick-through", "Backspin", "Baby freeze"),
    "Spark shuffle": ("Indian step", "Toprock", "Indian step", "Three-step", "Baby freeze"),
    "Gold flash": ("Toprock", "Indian step", "Six-step", "CC kick", "Chair freeze"),
    "Corner to corner": ("Indian step", "Three-step", "CC kick", "Six-step", "Baby freeze"),
    "Counterpoint": ("Toprock", "Six-step", "Three-step", "Six-step", "Elbow freeze"),
    "Heel echo": ("Indian step", "Six-step", "Kick-through", "CC kick", "Kick-through", "Chair freeze"),
    "Pocket change": ("Toprock", "Three-step", "Coffee grinder", "Three-step", "Baby freeze"),
    "Cut the circle": ("Indian step", "Six-step", "Coffee grinder", "Six-step", "Chair freeze"),
    "Crowd response": ("Toprock", "Indian step", "Toprock", "Three-step", "Chair freeze"),
    "Low rider": ("Toprock", "Six-step", "Kick-through", "Three-step", "Elbow freeze"),
    "Brush and hook": ("Three-step", "CC kick", "Coffee grinder", "Baby freeze"),
    "Double espresso": ("Six-step", "Coffee grinder", "Three-step", "Coffee grinder", "Chair freeze"),
    "Short circuit": ("Three-step", "Kick-through", "Three-step", "CC kick", "Elbow freeze"),
    "Red sneaker relay": ("Six-step", "CC kick", "Kick-through", "CC kick", "Baby freeze"),
    "Needle skip": ("Three-step", "Six-step", "Three-step", "Kick-through", "Chair freeze"),
    "Split count": ("Six-step", "Three-step", "CC kick", "Chair freeze"),
    "Thread the beat": ("Three-step", "Coffee grinder", "Kick-through", "Elbow freeze"),
    "Double cross": ("Six-step", "Kick-through", "Six-step", "Kick-through", "Baby freeze"),
    "Down low": ("Three-step", "CC kick", "Six-step", "Elbow freeze"),
    "Quick reply": ("Six-step", "Coffee grinder", "CC kick", "Three-step", "Baby freeze"),
    "Vinyl spin": ("Toprock", "Six-step", "Backspin", "Baby freeze"),
    "Rewind": ("Indian step", "Three-step", "Backspin", "Six-step", "Chair freeze"),
    "Carousel": ("Six-step", "Coffee grinder", "Backspin", "Elbow freeze"),
    "Turntable": ("Three-step", "Kick-through", "Backspin", "Baby freeze"),
    "Floor record": ("Indian step", "Six-step", "CC kick", "Backspin", "Chair freeze"),
    "Deep groove": ("Toprock", "Three-step", "Backspin", "Three-step", "Elbow freeze"),
    "Loop return": ("Six-step", "Backspin", "Six-step", "Backspin", "Baby freeze"),
    "Spin and slice": ("Three-step", "Backspin", "Six-step", "CC kick", "Baby freeze"),
    "Round trip": ("Toprock", "Six-step", "Kick-through", "Backspin", "Three-step", "Chair freeze"),
    "Last revolution": ("Indian step", "Six-step", "Backspin", "Elbow freeze"),
    "Storm front": ("Toprock", "Three-step", "Windmill", "Baby freeze"),
    "Gale force": ("Indian step", "Six-step", "Windmill", "Backspin", "Baby freeze"),
    "Clock hands": ("Six-step", "Kick-through", "Windmill", "Elbow freeze"),
    "Double rotor": ("Three-step", "Windmill", "Backspin", "Six-step", "Chair freeze"),
    "Low pressure": ("Six-step", "Coffee grinder", "Windmill", "Baby freeze"),
    "Tailwind": ("Toprock", "Six-step", "CC kick", "Windmill", "Elbow freeze"),
    "Power cut": ("Indian step", "Three-step", "Windmill", "Elbow freeze"),
    "Crosswind": ("Three-step", "Kick-through", "Windmill", "Backspin", "Chair freeze"),
    "Vortex": ("Toprock", "Six-step", "Windmill", "Backspin", "Elbow freeze"),
    "First light": ("Indian step", "Three-step", "Flare", "Baby freeze"),
    "Sun flare": ("Toprock", "Six-step", "Flare", "Handstand freeze"),
    "Halo": ("Three-step", "Flare", "Windmill", "Baby freeze"),
    "High voltage": ("Indian step", "Six-step", "Flare", "Elbow freeze"),
    "Skyline": ("Toprock", "Three-step", "Flare", "Elbow freeze", "Handstand freeze"),
    "Arc light": ("Six-step", "Flare", "Windmill", "Backspin", "Baby freeze"),
    "Flashbulb": ("Toprock", "Indian step", "Three-step", "Flare", "Handstand freeze"),
    "Final word": ("Six-step", "CC kick", "Three-step", "Elbow freeze", "Handstand freeze"),
    "Lift off": ("Toprock", "Six-step", "Elbow freeze", "Handstand freeze"),
    "In orbit": ("Indian step", "Three-step", "Flare", "Windmill", "Elbow freeze"),
    "Chispa special": ("Toprock", "Indian step", "Six-step", "Flare", "Windmill", "Baby freeze"),
}


def _ease(x: float) -> float:
    x = min(1., max(0., x))
    return x * x * (3. - 2. * x)


def _cues(duration, expression, energy, shots):
    """Map each move to facial acting, eye line, signature gesture and load."""
    if expression not in EXPRESSIONS or not 0 <= energy <= 1 or not 1 <= duration <= 120:
        raise ValueError("Choose a known expression, energy in [0, 1] and a 1–120 second take.")
    if shots is None:
        from .dance_motion import choreography
        shots = choreography(duration) if duration >= 7 else choreography(duration, ["Toprock"])
    if not shots or not math.isclose(shots[-1]["end"], duration):
        raise ValueError("Provide the complete choreography for this take.")

    cues = []
    last = 0.
    for shot in shots:
        start, end, move = shot["start"], shot["end"], shot["move"]
        if not math.isclose(start, last) or not start < end:
            raise ValueError("The performance requires contiguous shots.")
        last = end
        if shot["power"]:
            acting = ("Power effort", "follow rotation", "brace and breathe", .98)
        elif move in {"Toprock", "Indian step"}:
            if start == 0 and end >= 1.25:
                split = min(.85, end / 2)
                cues.append((start, split, "Battle stare", "lens", "chin challenge", .57))
                start = split
            acting = ("Playful arrogance", "crowd", "signature brow lift", .64)
        elif move.endswith("freeze"):
            acting = ("Quiet resolve", "support point", "settle the chin", .76)
        elif move == "Kick-through":
            acting = ("Bring it", "travel direction", "nose wrinkle", .81)
        elif move == "Coffee grinder":
            acting = ("Steady exhale", "sweep path", "release the jaw", .78)
        else:
            acting = ("Concentration", "next foothold", "eyes lead the step", .73)
        # Keep the eyes with the driver through a power move. Do not force a
        # head turn or a smile while the performer is upside down in a spin.
        if end == duration and not shot["power"]:
            finish = max(start, end - 1.) if shot["active"] else start
            if start < finish:
                cues.append((start, finish, *acting))
            start = finish
            acting = (expression, "lens", "hold eye contact", .58)
        cues.append((start, end, *acting))
    return cues


def performance_prompt(start: float, end: float, duration: float = 15,
                       expression: str = "Mischievous smile", energy: float = .9, *, shots=None) -> str:
    """Only include cues that intersect this half-open shot interval."""
    if not 0 <= start < end <= duration:
        raise ValueError("Shot outside the take.")
    cues = _cues(duration, expression, energy, shots)
    phrases = [
        f"{max(a - start, 0):.2f}s {face} ({gesture}, gaze {gaze}). {EXPRESSIONS[face]}"
        for a, b, face, gaze, gesture, _ in cues if a < end and b > start
    ]
    breath = "strong rhythmic" if energy >= .7 else "controlled"
    return "Ease between cues. " + " ".join(phrases) + f" Keep natural blinks and {breath} breathing."


def performance_track(duration: float = 15, expression: str = "Mischievous smile",
                      energy: float = .9, fps: int = 24, *, shots=None) -> list[dict]:
    """Sample one continuous take. Breath is normalized chest expansion.

    The return value contains sparse blendshapes (missing means neutral).
    Blinks and micro-movements use seconds, independent of the sampling rate.
    """
    if not isinstance(fps, int) or not 1 <= fps <= 120:
        raise ValueError("Use an integer frame rate from 1 to 120.")
    cues = _cues(duration, expression, energy, shots)
    frames = []
    effort = .2
    phase = 0.
    blink = 1.57
    intervals = cycle((3.23, 2.74, 4.88, 3.53, 4.07))
    index = 0
    previous = {}
    for i in range(round(duration * fps)):
        t = i / fps
        if t > blink + .14:
            blink += next(intervals)
        while index + 1 < len(cues) and t >= cues[index][1]:
            previous = _POSES[cues[index][2]][1]
            index += 1
        a, b, face, gaze, gesture, load = cues[index]
        effort += (load * energy - effort) * (1 - math.exp(-1 / (fps * .8)))
        phase += math.tau * (.22 + .42 * effort) / fps
        breath = .5 - .5 * math.cos(phase)
        local = t - a
        onset = min(.34, (b - a) * .48)
        target = _POSES[face][1]
        weights = {}
        for name in sorted(previous.keys() | target.keys()):
            offset = .09 if face == "Mischievous smile" and name == "mouthSmileRight" else 0
            blend = _ease((local - offset) / onset) if index else 1.
            weights[name] = previous.get(name, 0.) * (1 - blend) + target.get(name, 0.) * blend

        if face in ("Wink", "Side-eye"):
            progress = local / (b - a)
            for name in ("eyeBlinkLeft", "eyeLookOutLeft", "eyeLookInRight"):
                if name in target:
                    weights[name] *= 1 - _ease((progress - .49) / .25)
        if face == "Genuine laughter":
            weights["jawOpen"] *= .77 + .23 * math.cos(math.tau * local * 3)
        weights["jawOpen"] = weights.get("jawOpen", 0.) + .06 * effort * (1 - breath)
        weights["browInnerUp"] = weights.get("browInnerUp", 0.) + .017 * math.sin(4 * t) ** 2
        # Faster closure than reopening. Leave the final beat clear for eye contact.
        lid = _ease((t - blink + .085) / .075) * (1 - _ease((t - blink - .012) / .126))
        if blink + .14 < duration - 1:
            for side in ("Left", "Right"):
                name = "eyeBlink" + side
                weights[name] = max(weights.get(name, 0.), lid)
        frames.append({
            "time": t, "expression": face, "gaze": gaze, "gesture": gesture,
            "blendshapes": {k: round(v, 5) for k, v in weights.items() if v > .00001},
            "exertion": round(effort, 5), "breath": round(breath, 5),
        })
    return frames
