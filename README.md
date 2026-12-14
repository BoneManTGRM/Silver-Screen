# Silver-Screen

**A Reparodynamics production system using TGRM, RYE, and MSIL**

Silver-Screen turns a story brief into a deterministic screenplay package and a resumable AI-film production. It plans a target runtime as an ordered shot queue, submits real model-backed video generations, persists prediction IDs, verifies MP4 outputs, repairs only failed shots, chains accepted final frames for continuity, and assembles verified footage chapter by chapter.

Founder: **Cody Ryan Jenkins** ([BoneManTGRM](https://github.com/BoneManTGRM), [@Reparodynamics](https://x.com/Reparodynamics))

[Studio desk and Dance Studio](docs/STUDIO_DESK.md) covers phone recordings, saved renders, take-by-take direction, inspection and repair.

## What is operational

- Validated, normalized production briefs with deterministic seeds.
- Story bible, cast, acts, chapters, scenes, shots, continuity anchors, and screenplay blueprint.
- Narrative TGRM with energy budgets, verification, rollback, stop reasons, and scar memory.
- Actual AI-generated video through Replicate official model endpoints.
- Target-runtime planning rather than a fixed eight-clip ceiling.
- Durable shot queues and immediate provider-prediction checkpoints.
- Resume support without regenerating already verified clips.
- Shot-level TGRM repair for provider, download, container, duration, and assembly failures.
- Final-frame continuity chaining between accepted clips.
- Provider-call and estimated-spend gates.
- Video RYE, video MSIL, continuity coverage, failure rate, repair oscillation, and stop reasons.
- Verified partial assemblies, chapter reels, and final MP4 assembly.
- Streamlit controls plus headless CLI run, status, resume, health, and history operations.
- Docker, Compose, non-root execution, durable storage, tests, CI, CodeQL, and dependency review.

## How long-running generation works

Video models create short clips. Silver-Screen creates a longer film by applying the Reparodynamics loop to an ordered queue:

```text
PLAN
  Convert the target runtime into ordered shot segments.

GENERATE
  Submit the next incomplete shot and immediately persist its prediction ID.

DETECT
  Identify provider failure, timeout, missing output, invalid MP4, short duration,
  continuity gaps, exhausted retries, assembly failure, or a budget gate.

MINIMAL CORRECTION
  Repair only the affected shot through a bounded retry, prompt simplification,
  seed change, audio change, redownload, or verified-container regeneration.

VERIFY
  Accept only a durable MP4 with a valid container and usable duration.

STABILIZE
  Atomically save the queue, runtime metrics, artifacts, provider state, and events.

REINFORCE
  Record successful repair strategies and seeds in video scar memory.

CONTINUE
  Advance to the next incomplete shot until the runtime target or an explicit gate.
```

A normal bounded batch ends as `partial`, not failed. Continue the same run from the UI or CLI. A budget or retry gate ends as `blocked` while preserving all accepted footage.

## Required provider configuration

Add the token to deployment secrets, not source control:

```text
REPLICATE_API_TOKEN=r8_your_private_token
```

Default model and video settings:

```text
SILVER_SCREEN_VIDEO_MODEL=google/veo-3.1-fast
SILVER_SCREEN_VIDEO_DURATION=8
SILVER_SCREEN_VIDEO_RESOLUTION=720p
SILVER_SCREEN_VIDEO_ASPECT_RATIO=16:9
SILVER_SCREEN_VIDEO_AUDIO=1
```

Long-production settings:

```text
SILVER_SCREEN_TARGET_RUNTIME_SECONDS=60
SILVER_SCREEN_VIDEO_MAX_SHOTS=128
SILVER_SCREEN_VIDEO_BATCH_SIZE=4
SILVER_SCREEN_VIDEO_MAX_RETRIES=2
SILVER_SCREEN_VIDEO_MAX_PROVIDER_CALLS=0
SILVER_SCREEN_VIDEO_MAX_SPEND_USD=0
SILVER_SCREEN_VIDEO_COST_PER_SECOND_USD=0
SILVER_SCREEN_VIDEO_CONTINUITY=1
SILVER_SCREEN_VIDEO_CHAPTER_SIZE=12
```

Zero spend values disable estimated-spend gating. Silver-Screen does not hard-code or guess provider pricing; supply a current cost-per-generated-second value when using the spend gate.

## Quick start

### Offline on iPhone

The [native Silver Screen iPhone app](ios/README.md) is a separate build with its own on-device renderer.

Use [Silver Screen Offline](deploy/iphone/README.md) in Draw Things to render
images and short clips on your phone after downloading a compatible local model.

### Direct Create

Open **Direct Create** to generate a PNG image with FLUX.1 Schnell or a short MP4 clip
with Veo 3.1 Fast. The app sends the prompt as entered and lets you preview and download
the result. On Replicate, each generation uses a paid prediction and follows the
model's content rules.

For longer movies, open **Shot Director**, enter your clip-specific prompt overrides,
and enable **Use clip overrides as the entire prompt**. Shots with an override use its
wording and omit the studio's preset negative prompt. Preview the shot ledger before
rendering. Continuity frames and audio still use the production settings.

### Use your own ComfyUI server

To run both apps together, follow the [single-pod RunPod setup](deploy/runpod/README.md).

Run ComfyUI on a private GPU you control. For images, start with a
[FLUX.1 Schnell workflow](https://docs.comfy.org/tutorials/flux/flux-1-text-to-image).
For video, start with [Wan 2.2](https://docs.comfy.org/tutorials/video/wan/wan2_2).
Install the model weights on the ComfyUI server and run each workflow there once.
Use a private network or authenticated HTTPS endpoint between Silver Screen and
ComfyUI. A proxy that accepts a bearer token can use `SILVER_SCREEN_COMFYUI_TOKEN`.

Export each workflow in **API format**. In the JSON, use these marker strings as
entire values inside node `inputs`. Silver Screen replaces them with the correct
types at submission.

| Marker | Where it goes |
| --- | --- |
| `__PROMPT__` | Positive text encoder in every workflow |
| `__SEED__` | Sampler seed or noise seed, optional |
| `__FRAMES__` | Video latent length input in each video workflow |
| `__FPS__` | Video assembly frame rate, optional if the workflow already uses the configured rate |
| `__IMAGE__` | Load Image filename in the optional image-to-video workflow |

Use **Save Image** for PNGs and **Save Video** with MP4/H.264 for video. Set
`SILVER_SCREEN_COMFYUI_FPS` to the workflow frame rate (24 by default). The video
adapter submits `seconds × FPS + 1` frames for Wan's frame-count alignment.

Set these variables in the Silver Screen deployment. Each workflow variable
accepts the JSON itself or a file path visible to the Silver Screen server.
Model weights stay on the ComfyUI server.

```text
SILVER_SCREEN_COMFYUI_URL=https://your-private-comfyui-endpoint
SILVER_SCREEN_COMFYUI_IMAGE_WORKFLOW=/workflows/flux-schnell.json
SILVER_SCREEN_COMFYUI_VIDEO_WORKFLOW=/workflows/wan-text-to-video.json
SILVER_SCREEN_COMFYUI_REFERENCE_WORKFLOW=/workflows/wan-image-to-video.json
SILVER_SCREEN_VIDEO_BACKEND=comfyui
```

Choose **ComfyUI** in **Direct Create** for images and short clips. Setting
`SILVER_SCREEN_VIDEO_BACKEND=comfyui` also routes new movie runs through ComfyUI.
Existing movie runs keep their original backend. The optional reference workflow
enables starting images and frame-to-frame continuity. The selected workflow
controls negative prompts, dimensions, and native audio. Wan text-to-video clips
can be finished with dialogue and audio in Silver Screen. Keep the same server
and its job history and outputs available while a ComfyUI production is in progress.

### Streamlit studio

```bash
python -m pip install -r requirements.txt
streamlit run streamlit_app.py
```

### Seedance 2.5

Activate Dreamina Seedance 2.5 in [BytePlus ModelArk](https://docs.byteplus.com/en/docs/ModelArk/seedance-2-5)
and set `ARK_API_KEY` as a server-side secret on the Silver Screen service.
Select **Video clip → Seedance 2.5** in Direct Create for a 4- to 30-second
render, or choose **Seedance 2.5 · BytePlus** in the episode render settings.
Both support 720p and 1080p in widescreen or vertical framing. Direct Create
can generate synchronized audio. Episodes use the series dialogue workflow.

For a real-person lead, use an authorized image asset ID from
[ModelArk's portrait library](https://docs.byteplus.com/en/docs/modelark/upload-real-person-portrait-assets).
Other starting frames can be uploaded as images. With a portrait asset
selected, the uploaded frame guides the shot's composition.

Direct Create keeps the task ID in the page link and saves the completed MP4
in the studio archive. The official
[BytePlus pricing page](https://docs.byteplus.com/en/docs/modelark/model-pricing)
describes token rates and estimates. Silver Screen shows an estimate before
you render. Choose the same prompt, duration, image, and framing in both
renderers to compare takes.

### TV Series

Open **TV Series** from the writer or studio menu. Enter a premise, pick two to
eight episodes, and choose 30 seconds, one minute, or two minutes per episode.
The writer creates a series bible and episode outlines. Review the bible, write
an episode, and review its script before approving its GPU request budget.

The series bible lets you edit the setting, season arc, recurring cast, and
visual direction for new drafts. Save an optional lead reference photo. In the
episode workspace, edit the outline and adjust individual shots and dialogue
before rendering. Under **Edit shots and dialogue**, upload a starting image for
any shot that needs its own framing. The player includes the finished MP4 and
dialogue subtitles.
Spoken dialogue is available when OpenAI speech is configured.

Choose widescreen or vertical framing where the renderer supports it. On
Modal, Cinema uses Wan 2.2 14B and two GPU segments per six-second shot.
Review the opening shot before continuing an episode. Opening retakes use the
same request budget. You can keep the previous take after reviewing an alternate.

The trailer editor cuts completed episodes into a 15- or 30-second widescreen
or vertical video. It samples footage before each episode's closing shot and
adds a season title card. Trailer editing uses FFmpeg and the saved footage.
The next season carries forward the cast, lead photo, visual direction, and
the previous finale into a new episode guide.

On the Modal deployment, season files, completed MP4s, and paused episode
checkpoints use the private clip volume. A paused episode can reopen after the
app restarts. While an episode is actively rendering, its queue uses the current
runtime's `runs` storage. Local installations save season files and finished
videos under `runs/tv-series`.


The studio provides:

- target runtime up to 90 minutes
- planned paid-clip count
- checkpoint batch size
- TGRM retry budget
- provider-call budget
- estimated-spend gate
- final-frame continuity control
- continuous or checkpointed execution
- resumable-run selector
- production queue, TGRM audit, video metrics, partial assembly, and downloads

### Command line

Start a checkpointed one-minute AI film:

```bash
silver-screen run \
  --brief examples/brief.json \
  --media ai-video \
  --target-runtime-seconds 60 \
  --video-batch-size 2 \
  --video-max-retries 2
```

List resumable productions:

```bash
silver-screen list-resumable
```

Inspect a queue:

```bash
silver-screen video-status <run-id> --json
```

Continue the next batch:

```bash
silver-screen resume-video <run-id> --video-batch-size 2
```

Continue until completion or a gate:

```bash
silver-screen resume-video <run-id> --video-continuous
```

Generate only the deterministic screenplay package:

```bash
silver-screen run \
  --premise "A courier discovers that every delivered letter changes yesterday." \
  --genre thriller \
  --format episode \
  --media off \
  --no-persist \
  --json
```

## Durable workspace

Each persisted run is isolated:

```text
runs/
  <run-id>/
    manifest.json
    brief.json
    film.json
    outline.json
    screenplay.txt
    tgrm.json
    result.json
    media/
      video_queue.json
      video_runtime.json
      video_scar_memory.json
      clips/
        shot_0001.mp4
        shot_0002.mp4
      continuity/
        shot_0001_last.jpg
      chapters/
        chapter_001.mp4
      partial_ai_film.mp4
      final_ai_film.mp4
    <title>-<run-id>.zip
```

The provider prediction ID is saved immediately after submission. When a process restarts, Silver-Screen polls that prediction before creating another paid request. Accepted clips are reconciled and retained; a missing or corrupt accepted file reopens only that shot.

## Video metrics

Silver-Screen records:

- planned, verified, and failed shot counts
- verified runtime
- provider calls and repair count
- completion ratio
- continuity coverage
- estimated spend
- video energy
- video RYE
- video MSIL stability, failure rate, oscillation, and collapse risk

The current operational definition is:

```text
Video RYE = verified usable seconds / bounded production energy
```

Production energy includes provider attempts, repair operations, and verified accepted shots. It is an internal system metric, not an established physical or economic measurement.

## Budget and safety gates

For paid deployments, use:

```bash
--video-max-provider-calls 30
--video-cost-per-second-usd <current-provider-rate>
--video-max-spend-usd 100
```

The call budget covers the whole queue, including repair attempts. A gate creates a durable `blocked` checkpoint. Increase only an approved limit and resume the existing run.

Uploaded reference images must be authorized by the operator. Voice files are inventoried only; this release does not clone or synthesize voices.

## Architecture

```text
streamlit_app.py              long-running interactive studio
silver_screen/
  science.py                  Reparodynamics vocabulary and format contracts
  script_engine.py            deterministic story and screenplay state
  tgrm.py                     narrative detect, repair, verify, rollback, reinforce
  video_runtime.py            durable queue, video RYE/MSIL, fractures, scars, gates
  ai_video.py                 provider predictions, resume, verification, continuity, assembly
  media.py                    AI-video, cards, and honest local-preview routing
  runtime.py                  atomic run manifests, reopen, artifacts, bundles, history
  pipeline.py                 end-to-end orchestration and resume API
  health.py                   capability and storage diagnostics
  cli.py                      run, resume, status, health, and history commands
tests/                        regression and queue-recovery coverage
```

## Deployment

The supplied container includes FFmpeg and writes to the fixed `./runs` directory. Mount that directory to durable storage:

```bash
docker compose up --build
```

For long productions, prefer small Streamlit batches or an isolated CLI/worker process. Ephemeral storage removes the ability to resume after a restart.

See [OPERATIONS.md](OPERATIONS.md) for recovery, retention, budget, and deployment procedures.

## Verification

```bash
python -m compileall -q silver_screen streamlit_app.py
python -m pytest -q
python -m silver_screen health --json
make smoke
```

The suite covers story validation, deterministic replay, all story formats, narrative TGRM, durable bundles, filesystem safety, AI-video provider contracts, runtime planning, queue extension, checkpoint/resume, targeted shot repair, scar memory, provider-call gates, and durable video status files.

## Scope and realism

Silver-Screen can orchestrate production for a long target runtime, but the final quality, total cost, and elapsed time depend on the configured video model, provider capacity, retry rate, continuity performance, and operator review. A 90-minute target can require hundreds of paid short-clip generations. The system therefore exposes hard shot, call, retry, and spend gates rather than claiming that feature-length generation is free or immediate.

## Science references and provenance

- TGRM: [10.5281/zenodo.17273433](https://doi.org/10.5281/zenodo.17273433)
- Five-law system: [10.5281/zenodo.17538091](https://doi.org/10.5281/zenodo.17538091)
- Coding velocity simulation: [10.5281/zenodo.17336075](https://doi.org/10.5281/zenodo.17336075)
- Corpus: https://bonemantgrm.github.io/reparodynamics-corpus/

Reparodynamics is presented as Cody Ryan Jenkins's conceptual engineering framework. The software metrics are operational heuristics for this system, not established clinical or physical measurements.

## License

No new license is implied by this release. Use the repository's existing licensing terms and attribution requirements.
