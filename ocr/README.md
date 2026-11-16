# SignSpeak OCR

Single-image transcription and visual summaries through an OpenAI-compatible
vision model running on your HPC GPU. The laptop loads no model weights.

The browser integration is documented in [workspace README](../README.md).
Your existing SSH tunnel must stay open. The app sends an image to
`/v1/chat/completions`; the remote 8B model produces the text and summary.
It also returns `confidence: {"text": 0–100 or null, "summary": 0–100 or null}`
in that same response. These are uncalibrated model self-assessments, not
verified accuracy. No-text/unreadable results have `text: null`. Invalid or
missing confidence fields are rejected by the image-analysis contract.

## Python API

```python
from signspeak_ocr import VlmConfig, analyze_image, render_report

result = analyze_image(image_bytes, vlm_config=VlmConfig())
print(result["text"])
print(result["summary"])
```

VLM configuration comes from `SIGNSPEAK_VLM_BASE_URL`,
`SIGNSPEAK_VLM_MODEL`, and `SIGNSPEAK_VLM_API_KEY`.
Only the web app automatically reads the workspace `.env`.

The existing VLM prompt and strict JSON validation are retained, along with
EXIF orientation, aspect-preserving resizing, authentication, bounded transient
retries and rejection of truncated output. Text remains in its original
language. The summary defaults to English. Symbol-only images are supported.
The structured result includes `language` (`en`, `fr`, `mixed`, `none`) detected
from the image, separately from the summary language. Generated summaries use
plain text; the source transcription retains literal punctuation.

## Command line

```powershell
python -m signspeak_ocr check
python -m signspeak_ocr extract "ocr/test images/one.png"
python ocr/run_test_images.py
```

Set model environment variables before using these commands. Batch testing runs
the same pipeline once per image and writes `ocr/out.txt`. Optional
`--json-dir ocr/results` saves diagnostics; the browser only receives text and summary.
Use `--summary-language French` to change the CLI summary language.

## GPU server

`serve_vlm.py` remains available for launching vLLM in your allocated GPU job.
Keep your existing working server configuration. For a new launch, supply
`SIGNSPEAK_MODEL_PATH`, `SIGNSPEAK_VLM_MODEL` and `SIGNSPEAK_VLM_API_KEY`,
then run `python ocr/serve_vlm.py` on the GPU node.
The model is loaded once in the server, not once per uploaded image.

No Tesseract, OpenCV or database dependency is required. The package's `chat.py`
reuses the same model HTTP connection for image follow-ups. The web app's local
Whisper/Kokoro speech dependencies are listed separately in `requirements-speech.txt`.
All original image files are preserved.
