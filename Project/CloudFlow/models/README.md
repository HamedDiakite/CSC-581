# models/

Optional. Drop `mobilenetv2-12.onnx` and `imagenet_classes.txt` here before building
`Dockerfile.inference` if the build node cannot reach GitHub (e.g. an IPv6-only FABRIC site).
Otherwise the Dockerfile downloads them at build time. The model binaries are not committed
(see `.gitignore`).

- Model: https://github.com/onnx/models/raw/main/validated/vision/classification/mobilenet/model/mobilenetv2-12.onnx
- Labels: https://raw.githubusercontent.com/pytorch/hub/master/imagenet_classes.txt
