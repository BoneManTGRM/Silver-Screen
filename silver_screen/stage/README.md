# Camera rehearsal

Open stage.html offline. Play and scrub the 9:16 rehearsal or call
`window.seekStageFrame(24)` to jump to frame 24. The 1.5 m gauge and 1 m
radius show framing, independent of any dancer's measurements. The viewer
contains timing and move labels only. It has no audio or performer media.
Camera choices here are visualization aids. The generation model receives
directions and reference footage and can deviate from this path.

The timeline uses metres, Y up, seconds and zero-based frame indices. Use
`position`, `target` and `verticalFov` (degrees) to match the projection at
the specified frame rate and aspect ratio. Light values are normalized accents.

## Optional handoff

The project includes two title compositions. Each draws the scored move, beat
and accent bar on a transparent 1080 × 1920 surface. Both require local tools.
Keep the rehearsal labels separate from the clean performance during QC.

* Use Composition.jsx with an existing licensed Remotion toolchain. For example,
  run `remotion render Composition.jsx DanceCues cues.mov --codec=prores --prores-profile=4444 --pixel-format=yuva444p10le`
  in this folder. The composition reads timeline.json.
* For HyperFrames, put a licensed local GSAP build beside index.html as
  gsap.min.js. This HTML has the timeline embedded. Preview it from this
  directory with `hyperframes preview` in a compatible toolchain. Use the
  frame rate in timeline.json when rendering.

The adapters in adapters.mjs require an existing local toolchain. No package
installation, purchase or remote rendering happens on export. These are
example integrations. Verify the result in your own editor before delivery.

* In a React [Remotion](https://www.remotion.dev/docs/use-current-frame)
  composition, import the JSON as plan and call `useCamera(plan, useCurrentFrame)`.
  Use the result to position your own camera. Match composition fps to plan.fps
  and durationInFrames to plan.frames.length. Local rendering requires Node,
  Chromium and encoding resources. [Licensing](https://www.remotion.dev/license)
  is free for eligible individuals and teams up to three. Check eligibility.
  The automation company plan lists $0.01/render with a $100 monthly minimum.
* Pass a local [GSAP](https://gsap.com/standard-license/) instance to
  `cameraTimeline(plan, gsap, draw)`. The paused timeline calls your draw
  function with a frame index when played or sought with events enabled.
  The standard license is free for permitted uses and restricts competing
  visual animation builders. GSAP is a browser animation library without a
  video encoder. No GSAP library is distributed here.
* For [HyperFrames](https://github.com/heygen-com/hyperframes), use a local
  HTML composition with data-composition-id="stage" and duration matching
  the plan. Call `registerHyperFrames("stage", plan, gsap, draw)` during
  setup and draw frame zero. The adapter registers a paused GSAP timeline.
  The Apache-2.0 CLI 0.10.40 requires Node 22.19+, Chrome and FFmpeg for local
  rendering. The deployment's Python image does not include this toolchain.

## Bundled runtime

[Three.js](https://github.com/mrdoob/three.js) 0.187.0, MIT. The license is
embedded in stage.html. The CPU projects three-dimensional points through
PerspectiveCamera onto a 540 × 960 Canvas 2D surface. WebGL and a server GPU
are unnecessary. Preview speed depends on the device.

To reproduce three.min.js.txt in a scratch directory with npm, install
`three@0.187.0` and `esbuild@0.27.7`. Create three-stage.js with these re-exports.

```js
export {PerspectiveCamera} from 'three/src/cameras/PerspectiveCamera.js';
export {Vector3} from 'three/src/math/Vector3.js';
```

Run `node_modules/.bin/esbuild three-stage.js --bundle --minify --global-name=THREE --outfile=three.min.js.txt`.
Preserve the upstream LICENSE alongside the bundle as THREE-LICENSE.
