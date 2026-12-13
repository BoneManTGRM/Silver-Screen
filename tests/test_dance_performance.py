import json

import pytest

from silver_screen.dance_motion import MOVES, choreography
from silver_screen.dance_performance import (
    COMBINATIONS, EXPRESSIONS, chispa_prompt, performance_prompt, performance_track,
)


def test_cast_description_has_no_image_dependency(monkeypatch):
    monkeypatch.setattr("silver_screen.chispa.ASSETS", None)
    prompt = chispa_prompt()
    for invariant in ("Lucía", "28-year-old", "adult", "short limbs", "mismatched eyes",
                      "freckles", "gold canine", "looped braids", "white streak", "red sneakers",
                      "navy track pants", "Cream track jacket", "cheek stars"):
        assert invariant in prompt


def test_phrases_are_unique_and_executable_by_motion_engine():
    assert len(set(COMBINATIONS.values())) == len(COMBINATIONS) >= 50
    assert set().union(*COMBINATIONS.values()) == MOVES.keys()
    for moves in COMBINATIONS.values():
        shots = choreography(moves=moves)
        assert [s["move"] for s in shots] == list(moves)
        assert performance_track(shots=shots, fps=16)[-1]["gaze"] == "lens"


def test_independent_expression_animation_presets():
    distinct = set()
    for name in EXPRESSIONS:
        track = performance_track(3, name, fps=24)
        assert track[-1]["expression"] == name
        assert all(0 <= w <= 1 for frame in track for w in frame["blendshapes"].values())
        distinct.add(json.dumps([f["blendshapes"] for f in track[-24:]], sort_keys=True))
    assert len(distinct) == len(EXPRESSIONS) >= 30


def test_default_take_keeps_acting_continuous_across_cuts():
    track = performance_track()
    assert len(track) == 360
    assert [f["time"] for f in track] == [i / 24 for i in range(360)]
    assert [track[t * 24]["expression"] for t in (0, 1, 2, 5, 7, 8, 12, 14)] == [
        "Battle stare", "Playful arrogance", "Concentration", "Steady exhale",
        "Bring it", "Power effort", "Quiet resolve", "Mischievous smile",
    ]
    for t in (2, 5, 8, 12, 14):
        before, after = (f["blendshapes"] for f in track[t * 24 - 1:t * 24 + 1])
        assert all(abs(before.get(k, 0) - after.get(k, 0)) < .03 for k in before.keys() | after.keys())
    assert all(f["gaze"] == "lens" and "eyeBlinkLeft" not in f["blendshapes"] for f in track[-24:])
    assert "mouthSmileRight" not in track[-23]["blendshapes"]
    assert track[-23]["blendshapes"]["mouthSmileLeft"] > 0
    assert track[-1]["blendshapes"]["mouthSmileLeft"] > track[-1]["blendshapes"]["mouthSmileRight"] > .5


def test_breath_blinks_wink_and_exertion():
    track = performance_track(expression="Wink", fps=60)
    assert max(f["breath"] for f in track) > .98 and min(f["breath"] for f in track) < .02
    assert track[11 * 60]["exertion"] > track[3 * 60]["exertion"] > performance_track(energy=.25)[72]["exertion"]
    blinks = [f for f in track if f["blendshapes"].get("eyeBlinkRight", 0) >= .95]
    assert blinks and all(f["blendshapes"]["eyeBlinkLeft"] >= .95 for f in blinks)
    assert any(f["blendshapes"].get("eyeBlinkLeft") == 1 for f in track[-60:])
    assert "eyeBlinkLeft" not in track[-1]["blendshapes"]


def test_follow_custom_driver_and_never_turn_during_a_spin():
    shots = choreography(8, ["Six-step", "Flare"], beats=[3.9])
    track = performance_track(8, shots=shots, fps=20)
    assert track[77]["expression"] == "Concentration"
    assert all(f["gaze"] == "follow rotation" for f in track[78:])
    assert "Power effort" not in performance_prompt(0, 3.9, 8, shots=shots)
    assert "lens" not in performance_prompt(3.9, 8, 8, shots=shots)
    assert "2.00s Mischievous smile" in performance_prompt(12, 15)
    assert "gold canine" not in performance_prompt(14, 15)
    assert "Wink" in performance_prompt(14, 15, expression="Wink")


@pytest.mark.parametrize("options", [
    {"energy": float("nan")}, {"expression": "unknown"}, {"fps": 0}, {"duration": -4},
    {"shots": []}, {"shots": choreography()[1:]},
])
def test_reject_invalid_inputs(options):
    with pytest.raises(ValueError):
        performance_track(**options)
