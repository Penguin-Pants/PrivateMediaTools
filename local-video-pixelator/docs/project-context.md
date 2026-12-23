# Local Video Pixelator

Desktop users review and pixelate faces locally while retaining source video timing and metadata. No hosting or remote processing is required. The project tier is unassigned.

- Python 3.12, FastAPI, Uvicorn, Tk, MediaPipe, PyAV, OpenCV, FFmpeg 7.1+ and ExifTool. See README.md for platform setup.
- Install with `python -m pip install -r requirements.txt` inside a virtual environment. Start with `python app.py`. Test with `python -m unittest discover -s tests -v`. No front-end build or credentials are required.
- app.py owns loopback access, video selection, the scan queue and the session. recovery.py keeps edits and finished scans, found by the content of the video. A change of tracking.py or a model makes old scans invalid (`tracking.fingerprint`). local-video-pixelator-index.html is the complete UI. design/ is a copy of the shared theme and fonts, see docs/design.md. tracking.py owns detection and native pixelation. media.py owns probing, encoding and verification.
- Keep videos, location data and reports local. Use synthetic test fixtures. Never overwrite source files. Review the documented format and filesystem limits before changing the export path.
