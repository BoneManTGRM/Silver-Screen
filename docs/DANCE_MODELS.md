# Dance Studio model selection and acceptance

Reviewed on 13 December 2026 against Silver Screen production base `023547e`. This is an integration assessment. No visual quality ranking can be inferred without controlled renders.

## Why Wan-Animate-2 Distilled

The existing RunPod and Modal workers pin [ComfyUI 0228a9d](https://github.com/Comfy-Org/ComfyUI/tree/0228a9d73cd7c2daf8f61fe13d56b12efe307171) and disable custom nodes. Its [Wan nodes](https://github.com/Comfy-Org/ComfyUI/blob/0228a9d73cd7c2daf8f61fe13d56b12efe307171/comfy_extras/nodes_wan.py) include both generations of Animate as experimental. Its [quantization loader](https://github.com/Comfy-Org/ComfyUI/blob/0228a9d73cd7c2daf8f61fe13d56b12efe307171/comfy/ops.py) understands INT8 ConvRot. That makes the following options materially different for this production.

| Candidate | Control and fit |
| --- | --- |
| Existing Wan 2.2 TI2V 5B and I2V A14B | The [bundled workflows](../deploy/runpod/workflows) accept a still. A first or last image cannot define the foot placements or angular trajectory during a windmill. Keep these for ordinary clips. |
| [Wan-Animate-2](https://huggingface.co/Wan-AI/Wan2.2-Animate-2-14B) | Transfers motion from RGB video to an image. Avoids conditioning exclusively on a brittle joint extraction during inversions. The [official distilled ComfyUI template](https://github.com/Comfy-Org/workflow_templates/blob/9c8a4c6118b70478780197f17be9685503c6d5c5/templates/video_wan_animate2_distilled.json) supplies a ten-step configuration with no custom nodes. Use this first. Compare base vs distilled on identical reference clips if GPU time is approved. |
| [Wan 2.2 Animate, original](https://github.com/Wan-Video/Wan2.2/blob/main/wan/modules/animate/preprocess/UserGuider.md) | Accepts separate pose and face videos, useful for explicit retargeting. Upstream recommends retargeting when proportions differ, warns about deformation in replacement mode and requires front-facing extended calibration poses for basic retargeting. A fallback candidate if the driving performer’s limb proportions transfer to Chispa. Requires different weights and preprocessing. |
| [Wan-VACE](https://github.com/ali-vilab/VACE) | Masked video editing could help a local background defect. Reconstructing a moving support limb in isolation risks disconnecting it from the torso or floor. Replace the affected take when mechanics fail. |
| [Seedance 2.5](https://docs.byteplus.com/en/docs/ModelArk/seedance-2-5) | Silver Screen’s [adapter](../silver_screen/seedance.py) sends image and text inputs and requires at least four seconds. It does not implement this driving-video workflow. No paid fallback. |

The [graph](../silver_screen/dance_motion.py) gives the performer and motion separate text and CLIP Vision inputs. The node named `WanAnimate2ToVideo` receives the **actual decoded RGB frame sequence** on `pose_video`, despite that input's name. Tracked joints are used for inspection and reference comparison. This path does not solve a 3D rig or simulate joint forces. Avoid a driver whose silhouette or reach would require Chispa to change proportions to reach the floor.

The graph requests a temporal length of 4n + 1, trims the reference latent and cuts padding before encoding. The upstream distilled template uses 81-frame segments. Longer single shots such as 96 frames for a four-second rotation at 24 fps increase memory pressure and require a separate quality check. Changing playback fps does not improve the captured movement.

## Private rollout

1. Keep the existing Railway [authenticated entry point](../deploy/railway/studio.py) and [proxy](../deploy/railway/Caddyfile). The web process unlocks the encrypted cast outside the repository. A bare Streamlit launch does not unlock it. Keep the key off the GPU worker. The selected image and driver clip arrive there in readable form during inference, so use only a trusted private renderer.
2. Use a matching revision of the studio and [Modal worker](../deploy/modal/worker.py). An old worker that accepts only ordinary Wan requests cannot handle a dance take. The dance branch uses the existing GPU function. A cold download and GPU initialization can consume billable time even if a take fails. Do not start a take without budget approval.
3. For a direct renderer, use loopback or authenticated HTTPS via `SILVER_SCREEN_COMFYUI_URL` and `SILVER_SCREEN_COMFYUI_TOKEN`. Keep the server, input files, history, previews and outputs private. Apply a retention policy on the server. Stock RunPod setup needs the three extra files below. No browser or phone should contact ComfyUI directly.
4. Use [the pinned manifest](../silver_screen/dance_weights.py) for paths and SHA-256 digests from [Comfy-Org](https://huggingface.co/Comfy-Org/Wan-Animate-2/tree/e7181fe1896b7f2ce34120d1a3663413548240d7). The distilled model, CLIP Vision and VAE add **18,171,201,202 bytes** on disk. The existing `text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors` matches the published digest `c3355d30191f1f066b26d93fba017ae9809dce6c627dda5f6a66eaa651204f68`. Disk sizes do not predict VRAM. The upstream model card's multi-GPU results cannot establish that one L40S or H100 will fit this quantized workflow.

## First-take acceptance

Use a rights-cleared, continuous, constant-frame-rate recording of one skilled adult doing the requested routine to the exact music. Prefer a locked portrait camera, visible floor, clear hands and shoes, and enough margin for full rotations. Verify the driver at normal and quarter speed before any render. A generic dance sample cannot establish that the power move or six-step is correct.

For a 15-second 24 fps delivery, account for all 360 decoded frames. At least 306 must show genuine dancing. The closing hold is intentional. Check the six foot placements, shoe direction, hand-to-floor transfers, shoulder roll during the windmill, catch, eye contact and closing smile. Compare each cut for remaining angular momentum, stance, lighting, braids and wardrobe. Reject ambiguous or defective takes and inspect the replacement plus both joins. Never interpolate a failed body pose. Keep generated and final dimensions and cadence separate in the report. A 720 × 1280 source scaled to 1080 × 1920 is an upscale.

Record the model revision, seed, measured native frame count, dimensions, frame rate, rejected timestamps, reason, visual review and final encode properties privately. Avoid publishing reference frames, clips, identifying landmarks or raw prompts in issue reports.

## Using Dance Studio on a phone

Open **Create → Dance Studio** or the authenticated `/dance` route. Choose a private pose from the unlocked pack or a session-only still. Use **Score the routine** to generate the beat, five-take cue sheet and 360 performance samples for the default round. Save the WAV and use it to rehearse the full driver. Keep the camera steady. For the reference, use constant-frame-rate MP4 or MOV at 24 fps or above. Keep the shot timings, attitude and final eye contact in the recording itself. Facial curves are for export to a compatible rig. The video model receives motion video and timed language, not those curves.

### Choosing the two photographs

For **Create routine**, start with **Standing + floor · private photos** and compare the two thumbnails to your originals. This option reads Call-out and Footwork from the authenticated cast. To use two specific files, select **Standing + floor · session uploads**. Choose the standing hand-by-ear photo in the first field and the low extended-sneaker photo in the second. Changing either photo requires a new score and take review. Photos are excluded from the downloadable timing sheet.

Wan-Animate-2 takes one identity photo per shot. The first move selects the photo. Toprock and Indian step use the standing photo. Floorwork, power moves and freezes use the floor photo. A local face check verifies each selected Chispa input against its compressed worker copy before authorizing a request. It cannot prove that the two originals depict the same person. Verify both thumbnails before rendering.

Review checks each take against its selected photo again. A cut with no usable comparison blocks acceptance. The signature ending requires a match during its last half-second. Check eye contact and the smile yourself. Low light, profile views and spins can cause false rejections. A face match alone cannot establish photographic realism or correct motion.

### What each preview shows

* In **Create routine**, select an unlocked private pose and tap **Score the routine → Preview still photos with music**. The phone can play and save a 540 × 960 MP4 with the private stills cut to the score. The label at the top names the photo. The bottom label names the planned move. Several moves can share a photo. This preview cannot demonstrate movement or qualify a take for delivery.
* **Camera guide only · no dancer** shows a stage and framing. It contains no character. The optional tracked rehearsal after reference inspection draws the measured skeleton.
* Use the take controls for motion transfer. Only a reviewed, assembled performance belongs in the final video. Keep downloaded previews private just like the source photos.

### Reviewing a take

**Create routine** checks the entire driver before showing the per-take controls. A power move needs evidence of a coherent low revolution. Review at both speeds and confirm technique, timing and rights. An authorized operator can import a matching native take or approve one GPU call. Save the job ID before leaving the page. After reconnecting, restore the same inputs, select the same take and use **Resume an existing render ID**. Recovered footage must still pass inspection. Keep copies of the inputs and accepted take IDs. The active edit, approvals and uploads live in the browser session's server memory and can be lost on restart. A completed Modal job uses the existing private clip archive.

**Inspect and repair** also works without a driver or a GPU. Choose the flagged interval, adjust its inclusive frame boundaries, and upload a same-size, same-cadence replacement with exactly that many frames. Only an edit that removes defects without adding new ones replaces the working copy. The video is re-encoded with the original audio stream. Review the final cut before saving. This path can check visible consistency but cannot identify a named step from footage alone.

Motion estimates combine joint displacement and camera-compensated optical flow. The beat report lists nearby joint accelerations within 200 ms. A negative offset is early. A missing hit can be intentional. The 85% gate is a screen for motion, not a certification of dance. The monocular support, momentum, angular movement and limb-length measurements are estimates. Occlusion can make them unreliable. They do not simulate muscle, cloth or hair dynamics. Check fingers, leg crossings, braid inertia, tooth, eye colors, skin detail and contact shadows at both speeds. There is no automatic approval or social upload.

### Additional workflows

**Rehearse the camera in 3D** follows the selected music in the browser. The stage shows a framing guide until you use **Rehearse tracked movement on stage** with a driver. Missing joints remain blank. The graphics ZIP intentionally drops audio and driver landmarks. It contains a self-contained Three.js viewer and [optional local title compositions](../silver_screen/stage/README.md). The camera preview uses estimated coordinates. Clothing, lighting and camera directions can diverge from the rendered pixels.

**Freestyle** prepares the soundtrack for the experimental Wan-Dancer workflow. Choose 5, 10 or 15 nominal seconds. At 30 fps the expected lengths are 149, 298 and 447 frames, respectively. The rehearsal follows the nominal music window. Final mixing trims to the picture length. Use the separate Create routine workflow for an exact 15-second performance. The Dancer graph passed CPU schema validation at all three sizes and three durations with placeholder files on the pinned ComfyUI. Loading weights, sampling and single-GPU fit remain unverified. Check [resources and licensing](DANCE_COMPATIBILITY.md) before considering a paid trial.

**Compare** uses the verified reference, character, music window, size and seed to [evaluate native clips](DANCE_BENCHMARK.md). Import existing clips or explicitly approve one job at a time. Motion control differs by model. A recovered or imported file cannot prove which settings produced it. Save IDs, inspect coverage and review the same soundtrack against each native take. GPU elapsed time and sampled device usage, where available, exclude the queue and can miss peaks.

**Captions** takes a finished 9:16 upload. Whisper tiny transcribes locally on the application server CPU. Review words and timings, then download SRT or WebVTT. Burn-in uses FFmpeg with libass and requires another inspection and review to save. The deployment [build script](../scripts/build_dance_whisper.sh) checks SHA-256 for the MIT-licensed whisper.cpp source and multilingual model and copies both licenses. Allow about 77 MB model storage. The CPU speech check used about 166 MiB peak RSS for the CLI on an English sample. Longer audio, concurrent processing and other builds can use more. No external speech API is called.
