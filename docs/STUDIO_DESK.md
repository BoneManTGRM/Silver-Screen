# Studio desk and Dance Studio

Use your private access card in Safari. In Silver Screen, choose **Studio desk** or open `/desk` in the same browser. The desk links to the writer, production tools, Dance Studio and personal archive. **Equipment and models** checks locally installed files and configuration. It cannot confirm live GPU capacity, cost or model quality.

## Recover and inspect a video

1. Open **Saved takes** and tap **Load recent clips**. Choose a clip and **Open saved clip**. The list shows up to 20 recent videos and pending submissions. Use **Render ID** for older submissions. These controls read the existing private archive.
2. **Download original MP4** preserves the returned file, including any defects. **Open private player** offers normal, half and quarter speed. For measured constant-rate clips, step through individual frames or move the slider. Set a loop start, move ahead by at least 0.12 seconds and set the end to repeat a passage.
3. In Saved takes, choose the matching identity photo and tap **Inspect this take**. A colored timeline separates failed checks from missing evidence. **Save inspection report** exports measurements and repair intervals in JSON. The first frame is zero and interval ends are exclusive. The replacement slider includes both ends.
4. Select a flagged passage and supply a matching patch with the same frame count, frame rate and size. The studio checks the edited result, including the seams. A patch that introduces problems or hides a measured identity failure cannot replace the prior take. Review the full edit at both speeds before downloading it.

## Direct the first round

Start with **Six-step test** to check the hardest shot you already have. Use an authorized full-body recording with the floor, hands and shoes visible. **Find floorwork** samples six times per second to suggest moving low poses. It may miss a good passage or include the wrong step. Select a start manually if needed. Inspection checks all 72 frames of the prepared three seconds. No render starts during selection or inspection.

Under **Create routine**, select standing and floor photos, music, performance and camera settings. **Score the routine** shows the time, moves and status of each take.

| Time | Reference action |
| --- | --- |
| 0–2 s | Toprock and challenge |
| 2–5 s | Six-step |
| 5–8 s | Coffee grinder into kick-through |
| 8–12 s | Rotational power move |
| 12–15 s | Catch the freeze, hold for the last second and smile at camera |

Choose one continuous performance, trim a longer recording or use **Separate takes**. In separate mode, use one clip or a different passage per take. Changing one reference clears that take's approval and the assembled master. The other accepted takes remain in the session. Save original files and job IDs before closing the browser. The archive can restore submitted renders, but the browser session holds the current edit and approvals.

Phone preparation accepts suitable H.264 or HEVC MOV or MP4 files, up to 120 MB and 120 seconds, with square pixels and reliable presentation times at 24–120 fps. It honors quarter-turn rotation, fits the entire picture inside 720 × 1280, strips audio and metadata, and selects distinct frames at 24 fps. It rejects gaps instead of inventing pictures. This is the motion input size. Render and delivery sizes are reported separately.

For a continuous reference, **Sync music to movement** auditions a soundtrack offset up to half a second either way. The picture runs at its original speed. Listen before applying a correction. Syncopation and camera motion can mislead the timing estimate.

## Approval and limitations

Review the movement and identity at both speeds. Submission sends the selected media to the configured worker and can cost money, including failed attempts. Keep the ID and check the existing job after an interruption. Detaching an ID does not cancel it. Switching settings requires confirmation before clearing checked work.

Face, joint, balance and motion checks are estimates. Occlusion, speed, stylized poses and low resolution can defeat tracking. A matching face does not prove continuity of braids, eyes, teeth, clothing, proportions or dance technique. The complete dance still needs at least 85% estimated activity and visual review. The frozen ending has a separate face check. See [comparison protocol](DANCE_BENCHMARK.md) and [model and tooling review](DANCE_POST_AUDIT.md).
