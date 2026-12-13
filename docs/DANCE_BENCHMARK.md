# Comparing private breaking takes

The [benchmark](../silver_screen/dance_benchmark.py) inspects existing clips on CPU. It makes no render requests. **No three-model quality result is available.** A graph that validates, a detector test or a sample dance clip cannot establish how a model will perform a windmill.

## What to compare

| Approach | Input that drives movement | Expected production cadence | Limit |
| --- | --- | --- | --- |
| [Wan-Animate-2](https://huggingface.co/Wan-AI/Wan2.2-Animate-2-14B) | RGB dancer video and adult identity still | 24 fps | Can transfer reference mistakes and body proportions |
| [Wan-Dancer](https://huggingface.co/Wan-AI/Wan-Dancer-14B) | Music, style and identity still | 30 fps, 149 frames per five seconds | Freestyle movement can match the beat and miss the required footwork |
| [Wan 2.2 I2V A14B](https://huggingface.co/Wan-AI/Wan2.2-I2V-A14B) | Still and timed text | 16 fps | No direct motion or waveform input in the existing baseline |

All three upstream model cards declare Apache-2.0. The pinned ComfyUI includes [Animate and I2V](https://github.com/Comfy-Org/ComfyUI/blob/0228a9d73cd7c2daf8f61fe13d56b12efe307171/comfy_extras/nodes_wan.py) and [Dancer audio and video nodes](https://github.com/Comfy-Org/ComfyUI/blob/0228a9d73cd7c2daf8f61fe13d56b12efe307171/comfy_extras/nodes_wandancer.py). The comparison adds no dependencies, remote endpoints or licenses. Local QC consumes CPU time and can provision the existing integrity-checked tracking weights. GPU generation, cold downloads, failed attempts and worker time can incur charges. See [compatibility and terms](DANCE_POST_AUDIT.md) and obtain approval before each paid test.

## Pairing protocol

Use the same authorized anchor, reviewed full reference, soundtrack, difficulty, lighting, camera, direction, target size and seed for each approach. Record actual model revision, settings, clock time, charge and every failure separately. Match the conditioning each model supports. Use the native clip before enhancement, retiming, grading or assembly. Save the originals and results privately. A clip cannot authenticate its generation settings.

For the default 15-second sheet, run independent five-second comparisons at 0, 5 and 8 seconds. Check the challenge and six-step, grinder through kick-through into rotation, then the full rotation and catch. These windows overlap. Do not pool their counts. A separate window starting at 10 seconds covers the final smile. Repeat the paired set at additional seeds before making a model choice. Blind the names and inspect every candidate at real speed and quarter speed, including all fingers, contacts, eyes, braids and garment edges. A poor motion match on a freestyle take measures departure from the choreography, even when the movement looks convincing.

The Python entry point accepts the same bytes and in-memory driver used by Dance Studio.

```python
from silver_screen import dance_studio
from silver_screen.dance_benchmark import APPROACHES, benchmark

driver = dance_studio.inspect_driver(reference_mp4, sheet)
clips = dict(zip(APPROACHES, [animate_mp4, dancer_mp4, i2v_mp4]))
comparison = benchmark(sheet, 8, authorized_anchor_png, driver, clips)
```

- `comparable` requires a passed full driver, all three distinct submissions, usable tracking tools and window durations within one native frame. Byte-identical uploads are excluded. Re-encodes of a single output still require provenance checks. Candidate failures stay visible, including failure to detect a body.
- `identical_format` checks equal frame counts, resolutions and frame rates across all candidates. The individual cadence and requested-size columns show departures from the configured pipelines. An alternate format can still support a timed comparison. Differences in detail, motion sampling and detection reliability remain confounders.
- QC inspects every frame. A pose at output frame *i* is compared to the nearest reference frame at *start + i / output fps*. Each stream uses its own aspect ratio. Motion and beat alignment exclude any trailing frame at or beyond the window end. No synthetic motion frames enter the test.
- `pose_p90_degrees` is the 90th percentile of each frame's median projected bone-direction error. At least five visible directions are needed per frame. The comparison flags coverage below 80% or error above 45°. A missing value means no usable evidence.
- `rotation` applies only when the entire scored power move is visible in the window. It screens a floor-level revolution. It cannot identify the specific technique. `face_frames` and `all_segments` report coverage of face matching and reference-calibrated segment comparisons.
- `flagged_frames` is a union of frame-local defects. Global mismatches remain in `flags`. `activity` estimates movement between frames. The 85% requirement applies to the assembled performance. A deliberate freeze can score low in isolation.
- `detected_hits` counts scored beats with a nearby joint acceleration peak within 200 ms. Median absolute timing error uses those hits only. Read both values together. Intentional syncopation and smooth rotations can produce no peak. The report makes no winner selection.

## Verification

The [deterministic tests](../tests/test_dance_benchmark.py) pair simulated pose tracks at 24, 30 and 16 fps over seconds 8–13. They exercise 120, 149 and 81 frames, a different aspect ratio, time alignment, a missing revolution, duplicate uploads and incomplete comparisons. Their simulated landmarks do not measure any model.

### Local CPU control experiment

The input was the first second of the Comfy-Org [street dance test clip](https://github.com/Comfy-Org/workflow_templates/blob/main/input/drive_doll_street_dance.mp4), original SHA-256 `203476b43b39d5c965c47bb9e5ac54de31236a97bab34cba537e4efe2fdcfe1e`. The sample and its frames stay outside the repository. These controls test sensitivity to injected defects. They contain no Chispa image or model output from Silver Screen.

To reproduce locally with authorized access, encode the first 24 frames at their original 24 fps using FFmpeg libx264, CRF 16, two encoder threads, no audio. Scale the driver to 360 × 640 and use its first frame as the shared PNG anchor. For the three controls, scale the source to 288 × 512. Keep one control unchanged after scaling. For the second, apply `eq=brightness=0.4:enable='eq(n,10)'`. For the third, use `trim=end_frame=12,tpad=stop_mode=clone:stop=12` to introduce a half-second stall. Run `inspect_driver` followed by `benchmark` for this single second with a 120 BPM test grid at 0 and 0.5 seconds and no power-move requirement. Map the three slots to the controls in order. This artificial grid tests measurement plumbing only.

All 96 frames were inspected locally with FFmpeg, MediaPipe and OpenCV on December 13, 2026. The same-size controls produced these measurements.

| Control | Estimated active intervals | Frames flagged | Pose error p90 | Full segment coverage | Hits within 200 ms | Median absolute offset |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Scale and encode | 13/23 | 6/24 | 1.86° | 21/24 | 1/2 | 0 ms |
| One-frame flash | 14/23 | 10/24 | 2.97° | 19/24 | 1/2 | 42 ms |
| Half-second stall | 1/23 | 12/24 | 18.46° | 24/24 | 1/2 | 125 ms |

**The driver failed inspection.** These controls exercise diagnostics only. The flash triggered lighting and flicker alerts. It also triggered an extra-body warning despite having the same subjects as the first control. The initial detector missed the stall because the still frames were easy to track. After adding detection for repeated textured frames, the same test identified all 12 repeated frames. The other two counts stayed unchanged. This heuristic looks for at least a quarter second of near-identical pictures within a take. It can miss moving noise over frozen footage or flag a very still pose. Inspect these ranges visually. Face-model coverage was zero across the controls, so identity is unverified. This short exercise gives no evidence of power-move quality, performer consistency, GPU cost or a winning generation method.
