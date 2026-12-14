"""Wan-Dancer music conditioning for private comparison renders.

Based on Comfy-Org/workflow_templates/templates/video_wan_dancer.json.
This is a two-stage synthesis model. It has no pose-video input. The music,
not just its BPM, conditions both stages. Save only the full-rate local result
so preview frames cannot be scored as delivery frames.
"""
from __future__ import annotations

import io
import math
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from .ai_video import VideoGenerationError
from .comfyui import WAN_MOTION_NEGATIVE_PROMPT
from .dance_motion import DanceClient, SIZES
from .dance_weights import WEIGHTS as ANIMATE_WEIGHTS


_GLOBAL = "wan2.2_dancer_14b_global_fp8_scaled.safetensors"
_LOCAL = "wan2.2_dancer_14b_local_fp8_scaled.safetensors"
_LORA = "lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors"
_TEXT = "umt5_xxl_fp16.safetensors"
_VAE = "Wan2_1_VAE_bf16.safetensors"
_VISION = "clip_vision_h.safetensors"
_BASE = "https://huggingface.co/Comfy-Org/Wan-Dancer/resolve/507e392c8e99885c2c387bf2cdef083ec05244b0/diffusion_models/"
# Comfy-Org publishes the exact adapter used by the Dancer template in its
# Apache-2.0 Wan-Animate-2 bundle. All digests are from pinned LFS records.
WEIGHTS = {
    "diffusion_models/" + _GLOBAL: (_BASE + _GLOBAL, "e6590802f488979209cb416dee711e55d44f1e651d4dbf7e92b2358fe74a2143"),
    "diffusion_models/" + _LOCAL: (_BASE + _LOCAL, "744b93871a4ca8d9645790dd9a52fe8b2e6876557aac94c930906270d3d9bd60"),
    "loras/" + _LORA: (
        "https://huggingface.co/Comfy-Org/Wan-Animate-2/resolve/e7181fe1896b7f2ce34120d1a3663413548240d7/loras/" + _LORA,
        "85c4a61c30e0497aa44b91d93a893b624708461a56fe5485183b28fa07e2dfb3",
    ),
    "text_encoders/" + _TEXT: (
        "https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/resolve/"
        "d6258323e18f14c60d37899da97ca555f3118259/split_files/text_encoders/" + _TEXT,
        "7b8850f1961e1cf8a77cca4c964a358d303f490833c6c087d0cff4b2f99db2af",
    ),
    "vae/" + _VAE: ANIMATE_WEIGHTS["vae/" + _VAE],
    "clip_vision/" + _VISION: ANIMATE_WEIGHTS["clip_vision/" + _VISION],
}
FPS = 30
FRAMES = 149
_RATE = 48000


def _segments(duration):
    if duration not in (5, 10, 15):
        raise ValueError("Choose a nominal 5, 10 or 15 second Wan-Dancer window.")
    return int(duration / 5)


def prepare_audio(audio: bytes, duration: int, start: float = 0) -> bytes:
    """Extract a timed window as metadata-free stereo PCM. Reject short inputs."""
    from .dance_music import _INPUT, _run

    _segments(duration)
    if not audio or not math.isfinite(start) or not 0 <= start <= 120:
        raise ValueError("Provide a soundtrack and a valid start time.")
    with TemporaryDirectory(prefix="dance-audio-") as folder:
        path = Path(folder, "input")
        path.write_bytes(audio)
        raw = _run(*_INPUT, "-i", str(path), "-ss", str(start), "-t", str(duration),
                   "-map", "0:a:0", "-ac", "2", "-ar", str(_RATE), "-f", "s16le", "-").stdout
    if len(raw) != _RATE * 4 * duration or not raw.strip(b"\0"):
        raise ValueError("The selected soundtrack window is silent or too short.")
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((2, 2, _RATE, 0, "NONE", ""))
        stream.writeframes(raw)
    return output.getvalue()


def _graph(prompt, seed, video_size, duration, image, audio, energy):
    """Lower the two ComfyUI subgraphs to an API-format graph."""
    def node(kind, **inputs):
        return {"class_type": kind, "inputs": inputs}

    def sampler(model, condition, noise):
        return node("KSampler", model=[model, 0], positive=[condition, 0], negative=[condition, 1],
                    latent_image=[condition, 2], seed=noise, steps=6, cfg=1.0, sampler_name="euler",
                    scheduler="simple", denoise=1.0)

    width, height = video_size
    dimensions = dict(width=width, height=height)
    common = dict(**dimensions, length=FRAMES, vae=["3", 0], clip_vision_output_ref=["6", 0])
    # Use the template's street dance and movement amplitude vocabulary.
    style = "一个人正在跳舞，舞蹈种类是街舞"
    amplitude = ("低", "中等", "高", "最大")[min(3, int(energy * 4))]
    # Five seconds alone selects the 30 fps local head even on the global
    # checkpoint. Repeat only the approved window inside Comfy for 15 fps
    # planning. Padding must use the same timeline as the global encoder.
    # num_segments still limits refinement to the original 149 frames.
    context = ["34", 0] if duration == 5 else ["2", 0]
    graph = {
        "1": node("LoadImage", image=image),
        "2": node("LoadAudio", audio=audio),
        "3": node("VAELoader", vae_name=_VAE),
        "4": node("CLIPVisionLoader", clip_name=_VISION),
        "5": node("ImageScale", image=["1", 0], upscale_method="lanczos", crop="center", **dimensions),
        "6": node("CLIPVisionEncode", clip_vision=["4", 0], image=["5", 0], crop="none"),
        "7": node("CLIPLoader", clip_name=_TEXT, type="wan", device="default"),
        "8": node("WanDancerEncodeAudio", audio=context, video_frames=FRAMES, audio_inject_scale=1.0),
        "9": node("StringConcatenate", string_a=style + " " + prompt, string_b=["8", 1], delimiter=" "),
        "10": node("CLIPTextEncode", clip=["7", 0], text=["9", 0]),
        "11": node("CLIPTextEncode", clip=["7", 0], text=WAN_MOTION_NEGATIVE_PROMPT),
        "12": node("WanDancerVideo", **common, positive=["10", 0], negative=["11", 0],
                   clip_vision_output=["6", 0], start_image=["5", 0], audio_encoder_output=["8", 0]),
        "13": node("UNETLoader", unet_name=_GLOBAL, weight_dtype="default"),
        "14": node("LoraLoaderModelOnly", model=["13", 0], lora_name=_LORA, strength_model=3.0),
        "15": node("ModelSamplingSD3", model=["14", 0], shift=5.0),
        "16": node("SkipLayerGuidanceDiTSimple", model=["15", 0], double_layers="9", single_layers="",
                   start_percent=0.0, end_percent=1.0),
        "17": sampler("16", "12", seed),
        "18": node("LatentCutToBatch", samples=["17", 0], dim="t", slice_size=1),
        "19": node("VAEDecode", samples=["18", 0], vae=["3", 0]),
        "20": node("WanDancerPadKeyframesList", images=["19", 0], audio=context,
                   segment_length=FRAMES, num_segments=_segments(duration)),
        "21": node("ImageFromBatch", image=["20", 0], batch_index=0, length=1),
        "22": node("CLIPVisionEncode", clip_vision=["4", 0], image=["21", 0], crop="none"),
        "23": node("WanDancerEncodeAudio", audio=["20", 2], video_frames=FRAMES, audio_inject_scale=1.0),
        "24": node("CLIPTextEncode", clip=["7", 0], text=f"{style},图像清晰程度高,人物动作幅度{amplitude} {prompt}"),
        "25": node("ConditioningZeroOut", conditioning=["24", 0]),
        "26": node("WanDancerVideo", **common, positive=["24", 0], negative=["25", 0],
                   clip_vision_output=["22", 0], start_image=["20", 0], mask=["20", 1],
                   audio_encoder_output=["23", 0]),
        "27": node("UNETLoader", unet_name=_LOCAL, weight_dtype="default"),
        "28": node("LoraLoaderModelOnly", model=["27", 0], lora_name=_LORA, strength_model=1.03),
        "29": sampler("28", "26", seed ^ 1),
        "30": node("VAEDecode", samples=["29", 0], vae=["3", 0]),
        "31": node("RebatchImages", images=["30", 0], batch_size=4096),
        "32": node("CreateVideo", images=["31", 0], fps=FPS),
        "33": node("SaveVideo", video=["32", 0], filename_prefix="SilverScreen/WanDancer",
                   format="mp4", **{"format.codec": "h264", "format.codec.encoding": "re-encode",
                                    "format.codec.encoding.crf": 16.0}),
    }
    if duration == 5:
        graph["34"] = node("AudioConcat", audio1=["2", 0], audio2=["2", 0], direction="after")
    return graph


class DancerClient(DanceClient):
    """No automatic substitution of a text-only or video-driven model."""

    model = "wan/dancer-14b"

    def preflight(self, duration=5):
        required = ("WanDancerEncodeAudio", "WanDancerVideo", "WanDancerPadKeyframesList",
                    "LatentCutToBatch", "SkipLayerGuidanceDiTSimple", "RebatchImages")
        if duration == 5:
            required += ("AudioConcat",)
        for kind in required:
            if kind not in self._json("/object_info/" + kind):
                raise VideoGenerationError(f"This renderer lacks {kind}.")
        self._check_loaders([
            ("UNETLoader", ("unet_name", _GLOBAL)), ("UNETLoader", ("unet_name", _LOCAL)),
            ("CLIPLoader", ("clip_name", _TEXT)), ("LoraLoaderModelOnly", ("lora_name", _LORA)),
            ("VAELoader", ("vae_name", _VAE)), ("CLIPVisionLoader", ("clip_name", _VISION)),
        ])

    def create_prediction(self, prompt, *, seed, image, audio, duration=5, video_size=SIZES[0], energy=.9):
        _segments(duration)
        if (self.kind != "video" or tuple(video_size) not in SIZES or not 0 <= energy <= 1
                or not prompt.strip() or not image or not isinstance(seed, int) or not 0 <= seed < 2**64):
            raise VideoGenerationError("Invalid Wan-Dancer identity, motion or preset.")
        try:
            with wave.open(io.BytesIO(audio), "rb") as stream:
                if (stream.getparams()[:4] != (2, 2, _RATE, duration * _RATE)
                        or len(stream.readframes(stream.getnframes())) != duration * _RATE * 4):
                    raise ValueError
        except (EOFError, TypeError, ValueError, wave.Error) as exc:
            raise VideoGenerationError("Wan-Dancer requires a prepared stereo music window.") from exc
        self.preflight(duration)
        sound = self._upload_driver(audio, audio=True)
        graph = _graph(prompt, seed, video_size, duration, self._upload_image(image), sound, energy)
        prediction_id = self._json("/prompt", {"prompt": graph}).get("prompt_id")
        if not isinstance(prediction_id, str) or not prediction_id:
            raise VideoGenerationError("ComfyUI did not accept the Wan-Dancer workflow.")
        return {"id": prediction_id, "status": "starting", "model": self.model}
