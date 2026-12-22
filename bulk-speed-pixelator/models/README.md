# Offline face detector

`face_detection_full_range_sparse.tflite` is the MediaPipe full-range sparse BlazeFace model. The model and [license](LICENSE) are unchanged from [Local Video Pixelator](https://github.com/Penguin-Pants/Local-Video-Pixelator/tree/5f74a48ea3ac2fb75314c05467bdb7952f8cb706/models).

The model SHA-256 is `2c3728e6da56f21e21a320433396fb06d40d9088f2247c05e5635a688d45dfe1`.

The app loads these weights from disk with LiteRT on the CPU. The 192 × 192 input and output decoding in `face_detection.py` are specific to this model. It proposes face locations without identifying people or storing face profiles.
