"""Pinned additions to the existing Wan worker for Wan-Animate-2 Distilled.

SHA-256 values come from Comfy-Org/Wan-Animate-2 Git LFS metadata.
The existing Wan worker already supplies the UMT5 text encoder.
"""

_BASE = "https://huggingface.co/Comfy-Org/Wan-Animate-2/resolve/e7181fe1896b7f2ce34120d1a3663413548240d7/"
WEIGHTS = {
    "diffusion_models/wan_animate_2_distill_int8_convrot.safetensors": (
        _BASE + "diffusion_models/wan_animate_2_distill_int8_convrot.safetensors",
        "d2e566ecac3f164cb1a6b63dc7d868d6678c9affa49fbceb3abe4f9458f89c8a",
    ),
    "vae/Wan2_1_VAE_bf16.safetensors": (
        _BASE + "vae/Wan2_1_VAE_bf16.safetensors",
        "1ab9a32cc2c740f6e39d80d367ce5dcc28db8c71b79b28670546b8973e9d75f9",
    ),
    "clip_vision/clip_vision_h.safetensors": (
        _BASE + "clip_vision/clip_vision_h.safetensors",
        "64a7ef761bfccbadbaa3da77366aac4185a6c58fa5de5f589b42a65bcc21f161",
    ),
}
