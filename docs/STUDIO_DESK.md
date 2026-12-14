# Studio desk and Dance Studio

Use your private access card in Safari. In Silver Screen, choose **Studio desk** or open `/desk` in the same browser. The desk links to the writer, production tools, Dance Studio and personal archive. **Equipment and models** checks locally installed files and configuration. It cannot confirm live GPU capacity, cost or model quality.

## Recover and inspect a video

1. Open **Saved takes** and tap **Load recent clips**. Choose a clip and **Open saved clip**. The list shows up to 20 recent videos and pending submissions. Use **Render ID** for older submissions. These controls read the existing private archive.
2. **Download original MP4** preserves the returned file, including any defects. **Open private player** offers normal, half and quarter speed. For measured constant-rate clips, step through individual frames or move the slider. Set a loop start, move ahead by at least 0.12 seconds and set the end to repeat a passage.
3. In Saved takes, choose the matching identity photo and tap **Inspect this take**. A colored timeline separates failed checks from missing evidence. **Save inspection report** exports measurements and repair intervals in JSON. The first frame is zero and interval ends are exclusive. The replacement slider uses zero-based numbers and includes both ends. **Compare flagged frames** uses the player’s one-based display. Select a problem and choose **Show this frame** to compare that picture with the identity photo. When inspecting a generated motion take, the comparison also shows the corresponding reference picture.
4. **Mark original as rejected** records the owner’s decision for an inspected, failed clip. The private archive stores a 32-byte checksum alongside the saved video. Reopening that render shows the rejection. Rejected originals stay downloadable for diagnosis. They cannot be accepted as production takes. A replacement gets a new inspection. The marker describes those exact bytes. An unmarked file or a re-encode still needs full review.
5. Select a flagged passage and supply a matching patch with the same frame count, frame rate and size. The studio checks the edited result, including the seams. A patch that introduces problems or hides a measured identity failure cannot replace the prior take. Review the full edit at both speeds before downloading it.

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

Phone preparation accepts suitable H.264 or HEVC MOV or MP4 files, up to 120 MB and 120 seconds, with square pixels and reliable presentation times at nominal 24–120 fps, including 23.976. For HLG and PQ recordings, FFmpeg maps HDR into SDR BT.709 for motion analysis and conditioning. A build without the required filters asks for an SDR export. It honors quarter-turn rotation, fits the entire picture inside 720 × 1280, strips audio and metadata, and selects distinct frames at 24 fps. It rejects gaps instead of inventing pictures. This is the motion input size. Render and delivery sizes are reported separately.

For separate takes, **Listen to this take with music** plays the matching part of the full score, and you can save that cue for rehearsal. For a continuous reference, **Sync music to movement** auditions a soundtrack offset up to half a second either way. The picture runs at its original speed. Listen before applying a correction. Syncopation and camera motion can mislead the timing estimate.

## Inspection and export

The studio decodes the exact silent 720 × 1280 reference window before submitting a motion job. A changed move or time range needs its own check. The worker verifies native format separately from the delivery size. Longer Wan Animate 2 shots continue from the overlap at the 81-frame boundary. The continuation must retain the expected frame count.

The six-step screen looks for visible hand support, moving legs and sustained changes of shoe order. Kicks need an extended leg and changing separation. A coffee grinder also needs a sweep. Power moves require evidence of low, consistent rotation. An explicit freeze hold is screened separately from the catch. Apparent head orientation guides face comparison without changing the movie. An upside-down or occluded face can still evade recognition.

An accepted shot is bound to the inspected bytes. The studio verifies frame counts before joining, ignores scratch audio on individual takes, and mixes one soundtrack at 48 kHz. It checks loudness and peak level after AAC encoding. On the full master it compares the delivered arm and leg directions with each reference and checks the rotation and hold again. External scores, timing estimates and frame comparisons are aids to review. They do not guarantee anatomical correctness.

## Approval and limitations

Review the movement and identity at both speeds. Submission sends the selected media to the configured worker and can cost money, including failed attempts. Keep the ID and check the existing job after an interruption. Detaching an ID does not cancel it. Switching settings requires confirmation before clearing checked work.

Face, joint, balance and motion checks are estimates. Occlusion, speed, stylized poses and low resolution can defeat tracking. A matching face does not prove continuity of braids, eyes, teeth, clothing, proportions or dance technique. The complete dance still needs at least 85% estimated activity and visual review. The frozen ending has a separate face check. See [comparison protocol](DANCE_BENCHMARK.md) and [model and tooling review](DANCE_POST_AUDIT.md).
