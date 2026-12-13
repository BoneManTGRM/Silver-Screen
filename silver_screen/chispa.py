"""Full-body starting frames, beat maps and editable performance directions."""

from pathlib import Path

# Only the authenticated studio resolves these paths. The character key is
# not needed locally for development or tests using synthetic fixtures.
ASSETS: Path | None = None
MOVES = {
    "Toprock": ("toprock.png", "Bounce, cross, open and hit the last count standing."),
    "Footwork": ("footwork.png", "Stay low. Balance on one hand and trace the floor with a heel."),
    "Freeze": ("freeze.png", "Both palms down, one sole flat and the far heel forward."),
    "Call-out": ("callout.png", "Cup one ear, catch the crowd’s reaction and step out."),
}
ROUNDS = {
    "Toprock": {
        "Cross-step": "Bounce twice. Cross the right sneaker diagonally in front and step back. Repeat left, counter-rotate the shoulders, then snap back to a wide stance.",
        "Kick step": "Rock back onto the left shoe. Flick the right heel forward, place it under the hip, then repeat on the other side. Pop one shoulder and land with both soles down.",
        "Side rock": "Pulse down through the knees. Step wide to the right, brush the left toes inward and rebound to the left. Swing the forearms low in opposition. Stop with weight centered.",
    },
    "Footwork": {
        "Heel sweep": "Stay in the low squat with the right palm and right foot fixed. Draw a short arc on the floor with the extended left heel. Tuck it alongside the planted shoe and kick it out again.",
        "Toe flick": "Hold the low support. Flex the extended ankle, tap the heel twice and pull that knee toward the chest. Push the same heel forward and open the free arm for balance.",
        "Kick-through": "Keep the right palm flat and right foot grounded. Thread the extended foot slightly across the body, pivot gently on the supporting sole, then unwind into the opening squat.",
    },
    "Freeze": {
        "Kick and hold": "Keep both palms flat behind her hips and the near foot planted. Draw the far knee in, then extend that heel forward again, toes up. Lift the hips slightly and hold the reverse tabletop.",
        "Double tap": "Support the body through both palms and the near foot. Lower the extended heel for two light taps on the wood, then lift the same heel back to hip level and hold.",
        "Slow burn": "Both palms stay planted. Keep the nearer sole flat and knee over its ankle. Lower the hips a few inches then press them up slowly. The far leg reaches straight forward throughout.",
    },
    "Call-out": {
        "I can’t hear you": "Cup the ear and lean toward the spectators. Bounce once with ankles crossed. Let the hand fall, uncross the feet, spring sideways and stop square to camera.",
        "Crowd check": "Keep the palm behind the ear and glance left. Rock the weight onto the front foot, rebound, release the ear and invite a response with a small open-palm gesture.",
        "Step back": "Slip the raised hand down to the shoulder. Open the crossed stance with two springy backward steps and lift the chin on the last beat.",
    },
}
EXPRESSIONS = {
    "Crooked grin": "One corner of her mouth lifts first, then the gold canine catches the light.",
    "Side-eye": "Her eyes slide toward the crowd. One brow arches above the other as she purses her lips.",
    "Big laugh": "Her eyes crease, cheeks lift and her jaw drops into a brief, genuine laugh.",
    "Battle stare": "Her mouth closes, chin tips down and both eyes lock on the lens.",
    "Double take": "She glances away, quickly looks back and widens her eyes as both brows rise.",
    "Wink": "She closes and reopens one eye, then settles into a small knowing smile.",
    "Deadpan": "She lets the brows settle, holds a perfectly straight face and blinks once.",
    "Victory smile": "She exhales, relaxes her jaw and beams at the crowd with both cheeks lifted.",
}
FINISH = {"Toprock": "Crooked grin", "Footwork": "Big laugh", "Freeze": "Battle stare", "Call-out": "Side-eye"}


def available_moves() -> dict[str, Path]:
    if ASSETS is None:
        return {}
    return {label: ASSETS / name for label, (name, _) in MOVES.items() if (ASSETS / name).is_file()}


def motion_prompt(move: str, routine: str | None = None, expression: str | None = None) -> str:
    action = ROUNDS[move][routine or next(iter(ROUNDS[move]))]
    reaction = EXPRESSIONS[expression or FINISH[move]]
    return (
        "A vertical video of Lucía “Chispa” Reyes, an adult Mexican B-girl with dwarfism. "
        "Match her short limbs and compact build, freckles, cheek stars, mismatched eyes, "
        "looped braids with one white streak, cream jacket, navy pants and red sneakers. "
        f"Eight counts at 96 BPM. {action} "
        f"Hit the pose on count seven. {reaction} Let the braids settle on eight. "
        "Steady full-body framing, both hands and shoes visible. Keep the elbows naturally aligned, "
        "knees tracking over the toes and the supporting limbs grounded. Keep her face consistent."
    )
