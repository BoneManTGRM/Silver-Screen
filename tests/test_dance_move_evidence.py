"""Deterministic movement cues. Passing these screens cannot certify technique."""
import math

import pytest

from silver_screen.dance_motion import check_holds, footwork_evidence, rotation_evidence

ASPECT = 9/16


def low_pose(i, *, sway=0., only_one=False, common=False):
    motion = math.cos(math.tau * i/24)
    frame = {}
    for side, sign in (("left_", 1), ("right_", -1)):
        x = .5 + .06 * sign
        delta = (.18 * motion) * (1 if common else sign)
        frame[side+"hip"] = (x+sway, .6, 0., 1.)
        frame[side+"shoulder"] = (x+sway, .38, 0., 1.)
        frame[side+"wrist"] = (x+.1*sign, .8, 0., 1.)
        frame[side+"knee"] = (x+.1*sign, .65, 0., 1.)
        frame[side+"ankle"] = (x+(0 if only_one and sign < 0 else delta), .79, 0., 1.)
    return frame


def test_threading_steps_require_repeatable_crossings_of_both_shoes():
    single = [low_pose(i/2) for i in range(24)]
    assert footwork_evidence(single, ASPECT, move="Three-step")["confirmed"]
    first = footwork_evidence(single, ASPECT, move="Six-step")
    assert not first["confirmed"] and first["crossing_changes"] == 1
    for sequence in (range(72), range(71, -1, -1)):
        result = footwork_evidence([low_pose(i) for i in sequence], ASPECT, move="Six-step")
        assert result["confirmed"] and result["crossing_changes"] == 6


@pytest.mark.parametrize("kind", ["hips", "single_leg", "together", "jump", "gap"])
def test_travel_alone_cannot_establish_a_six_step(kind):
    frames = {
        "hips": [low_pose(0, sway=.18 * math.sin(i/7)) for i in range(72)],
        "single_leg": [low_pose(i, only_one=True) for i in range(72)],
        "together": [low_pose(i, common=True) for i in range(72)],
        "jump": [low_pose(0 if i//8 % 2 else 12) for i in range(72)],
        "gap": ([low_pose(0)]*12 + [{}]*4 + [low_pose(12)]*12 + [{}]*4)*2,
    }[kind]
    assert footwork_evidence(frames, ASPECT)["confirmed"]
    result = footwork_evidence(frames, ASPECT, move="Six-step")
    assert not result["confirmed"]
    if kind == "single_leg":
        assert result["weaker_ankle_travel"] == 0
    else:
        assert result["crossing_changes"] == 0


def test_no_projected_support_in_handstand_or_with_infinite_confidence():
    for invalid in ((.5, .25, 0, 1), (.5, .79, 0, float("inf"))):
        points = [dict(low_pose(i), left_ankle=invalid, right_ankle=invalid) for i in range(24)]
        assert footwork_evidence(points, ASPECT)["supported_frames"] == 0


def revolve(i, *, upright=False, one_high=False, second=None):
    out = {}
    for side, sign in (("left_", 1), ("right_", -1)):
        for part, length, y in (("hip", .09, .52), ("shoulder", .15, .25 if upright else .52),
                                ("ankle", .34, .35 if one_high and sign > 0 else .8)):
            t = i if second is None or part == "hip" else second if part == "shoulder" else 0
            angle = t * math.tau/24
            offset = .3 if part == "shoulder" and not upright else 0.
            out[side+part] = (.5+sign*length*math.cos(angle) - offset*math.sin(angle),
                              y, sign*length*math.sin(angle) + offset*math.cos(angle), .95)
    return out


def test_upright_turn_cannot_borrow_floor_time_or_rely_on_one_high_kick():
    assert rotation_evidence([revolve(i) for i in range(25)], ASPECT)
    standing = [revolve(i, upright=True) for i in range(25)]
    assert not rotation_evidence([revolve(0)]*60 + standing, ASPECT)
    assert not rotation_evidence([revolve(i, upright=True, one_high=True) for i in range(25)], ASPECT)


def test_rotation_requires_concurrent_winding():
    # Each axis winds once. No two actually turn together.
    sequence = [revolve(min(i, 24), second=max(0, i - 24)) for i in range(49)]
    assert not rotation_evidence(sequence, ASPECT)


def freeze(i, *, move="Baby freeze", drift=False):
    inverted = move in ("Handstand freeze", "Elbow freeze")
    result = {}
    for side, sign in (("left_", 1), ("right_", -1)):
        x = .5+.07*sign
        result[side+"shoulder"] = (x, .62 if inverted else .4, 0., 1.)
        result[side+"hip"] = (x, .43 if inverted else .6, 0., 1.)
        result[side+"wrist"] = (x, .80, 0., 1.)
        result[side+"elbow"] = (x, .79 if move == "Elbow freeze" else .64, 0., 1.)
        y = .78 if move == "Chair freeze" and sign == 1 else .25 if inverted else .54
        result[side+"ankle"] = (x+(.25*i/24 if drift and sign == 1 else 0), y, 0., 1.)
    return result


def hold(frames, move="Baby freeze"):
    sheet = dict(duration=15, shots=[
        dict(move=move, active=True, start=12., end=14.),
        dict(move=move, active=False, start=14., end=15.),
    ])
    report = dict(width=720, height=1280, fps=24, passed=True, issues=[])
    check_holds(report, [{}]*48 + frames, sheet, start=12.)
    return report


@pytest.mark.parametrize("move", ["Baby freeze", "Elbow freeze", "Chair freeze", "Handstand freeze"])
def test_stable_supported_pose_allows_a_slow_camera_push_and_one_dropped_observation(move):
    frames = []
    for i in range(24):
        zoom = 1 + .1*i/24
        f = {k: ((x-.5)*zoom+.5+.1*i/24, (y-.5)*zoom+.5, z, v)
             for k, (x,y,z,v) in freeze(i, move=move).items()}
        frames.append(f if i != 15 else {})
    result = hold(frames, move)
    assert result["passed"] and result["holds"][0]["drift_torsos"] == 0.
    assert result["holds"][0]["supported_frames"] == 23


@pytest.mark.parametrize("why", ["unsupported", "lost", "switching", "drift"])
def test_hold_rejection_is_local_to_the_last_second(why):
    frames = []
    for i in range(24):
        f = freeze(i, drift=why == "drift")
        if why == "unsupported":
            for side in ("left_", "right_"):
                f[side+"wrist"] = (.5, .45, 0., 1.)
        if why == "switching":
            del f["left_wrist" if i < 12 else "right_wrist"]
        frames.append({} if why == "lost" and i < 12 else f)
    result = hold(frames)
    assert not result["passed"]
    issue, = result["issues"]
    assert issue["code"] == ("freeze_unstable" if why == "drift" else "freeze_unconfirmed")
    assert (issue["first_frame"], issue["end_frame"], issue["start"], issue["end"]) == (48,72,2,3)


def sweep(i, *, tuck=False, half=False):
    f = low_pose(6)
    reach = .28*math.cos(math.tau * i/36)
    if half:
        reach = max(0., reach)
    f["left_ankle"] = (.56 + reach, .74, 0., 1.)
    f["left_knee"] = (.56 + reach*.5, .28 if tuck else .67, 0., 1.)
    f["right_knee"] = (.44, .43, 0., 1.)
    return f


def test_grinder_requires_the_same_extended_leg_on_both_sides():
    full = [sweep(i) for i in range(36)]
    cue = footwork_evidence(full, ASPECT, move="Coffee grinder")
    assert cue["confirmed"] and cue["sweep_sides"] == 2
    half = [sweep(i, half=True) for i in range(36)]
    assert footwork_evidence(half, ASPECT, move="Kick-through")["confirmed"]
    assert not footwork_evidence(half, ASPECT, move="Coffee grinder")["confirmed"]


@pytest.mark.parametrize("move", ["Kick-through", "CC kick", "Coffee grinder"])
def test_kick_needs_extension_and_relative_shoe_travel(move):
    no_extension = [sweep(i, tuck=i != 15) for i in range(36)]
    fixed_shoes = [low_pose(0, sway=.18 * math.sin(i/7)) for i in range(72)]
    for sequence in [no_extension, fixed_shoes]:
        assert footwork_evidence(sequence, ASPECT)["confirmed"]
        assert not footwork_evidence(sequence, ASPECT, move=move)["confirmed"]
