"""Provision the same public model files as Modal. Never send input frames."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

OPENCV = ("https://media.githubusercontent.com/media/opencv/opencv_zoo/"
          "48b10fa505aeb51fbd127fc60a5c660040e823b7/models/")
FACE_MODELS = {
    "face_detection_yunet/face_detection_yunet_2026may.onnx":
        "ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0",
    "face_recognition_sface/face_recognition_sface_2021dec.onnx":
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
}
MODELS = {
    "hand_landmarker.task": "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1",
    "pose_landmarker_full.task": "5134a3aad27a58b93da0088d431f366da362b44e3ccfbe3462b3827a839011b1",
}


def provision(directory: Path, *, include_face=False) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, digest in (MODELS | FACE_MODELS if include_face else MODELS).items():
        path = directory / Path(name).name
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            continue
        task = path.stem.removesuffix("_full")
        url = f"https://storage.googleapis.com/mediapipe-models/{task}/{path.stem}/float16/1/{name}"
        if name in FACE_MODELS:
            url = OPENCV + name
        with urlopen(url, timeout=30) as response:
            data = response.read(42_000_000)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Dance model failed integrity check")
        with NamedTemporaryFile(dir=directory, delete=False) as temp:
            temp.write(data)
        Path(temp.name).chmod(0o644)
        Path(temp.name).replace(path)
    return directory


if __name__ == "__main__":
    provision(Path(sys.argv[1]), include_face=True)
