// Supply licensed local tools explicitly. These adapters import nothing.
export function atFrame(plan, frame) {
  const index = Math.max(0, Math.min(plan.frames.length - 1, Math.floor(frame)));
  return plan.frames[index];
}

// Call from a React component in a Remotion project aligned to the plan's fps.
export function useCamera(plan, useCurrentFrame) {
  return atFrame(plan, useCurrentFrame());
}

// Subscribe a renderer or a same-origin preview's seekStageFrame to this timeline.
export function cameraTimeline(plan, gsap, seekStageFrame) {
  const clock = {frame: 0};
  return gsap.timeline({paused: true}).to(clock, {
    duration: plan.duration,
    frame: plan.frames.length,
    ease: "none",
    onUpdate: () => seekStageFrame(Math.min(Math.floor(clock.frame), plan.frames.length - 1))
  });
}

// Register in a HyperFrames composition with the matching data-composition-id.
export function registerHyperFrames(id, plan, gsap, seekStageFrame) {
  const timelines = window.__timelines ||= {};
  timelines[id] = cameraTimeline(plan, gsap, seekStageFrame);
  return timelines[id];
}
