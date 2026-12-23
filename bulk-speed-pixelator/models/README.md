# Offline face detector

`face_detection_full_range_sparse.tflite` is the MediaPipe full-range sparse BlazeFace model. The model and [license](LICENSE) are unchanged from [Local Video Pixelator](https://github.com/Penguin-Pants/Local-Video-Pixelator/tree/5f74a48ea3ac2fb75314c05467bdb7952f8cb706/models).

The model SHA-256 is `2c3728e6da56f21e21a320433396fb06d40d9088f2247c05e5635a688d45dfe1`.

The app loads these weights from disk with LiteRT on the CPU. The 192 × 192 input and output decoding in `face_detection.py` are specific to this model. It proposes face locations without identifying people or storing face profiles.

# Face matching for people to cover

| File | Source | License | SHA-256 |
| --- | --- | --- | --- |
| `face_detection_yunet_2023mar.onnx` | [OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet), the same file as in Final Check | MIT, `YuNet-LICENSE` | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` |
| `face_recognition_sface_2021dec.onnx` | [OpenCV Zoo](https://huggingface.co/opencv/face_recognition_sface), `face_recognition_sface_2021dec.onnx` | Apache 2.0, `SFace-LICENSE` | `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79` |

YuNet finds the one face in a box. SFace turns it into a vector of 128 numbers (`people.py`). The tool compares vectors of faces that the user marked. It never identifies a person by name and never leaves this computer.
