"""Build-time helper: fetch the MobileNetV2 ONNX model and ImageNet labels if not bundled.

Never fails the build: if the download is impossible the classifier runs in its
documented deterministic-fallback mode.
"""
import os
import urllib.request

TARGETS = [
    (os.environ["MODEL_URL"], "/app/models/mobilenetv2-12.onnx"),
    (os.environ["LABELS_URL"], "/app/models/imagenet_classes.txt"),
]

for url, path in TARGETS:
    if os.path.exists(path):
        print("using bundled", path)
        continue
    try:
        urllib.request.urlretrieve(url, path)
        print("downloaded", path, os.path.getsize(path), "bytes")
    except Exception as exc:  # noqa: BLE001
        print("WARNING: could not download", url, "->", exc, "(classifier will use fallback mode)")
