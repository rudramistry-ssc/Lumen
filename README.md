# Lumen image reader

One photo -> OCR pipeline -> existing SSH tunnel -> Qwen 8B vision model on the HPC GPU -> extracted text and summary in the browser. Follow-up chat uses the same image and the complete conversation. Speech runs on your local computer.

## Run locally (PowerShell)

Keep your existing SSH tunnel open and your GPU model server running.

From this folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe setup_speech.py
```

The defaults (`http://127.0.0.1:18000/v1`, model `hackathon-llm`) work with
your current manually opened tunnel. They were checked with real image uploads.
If your server settings change, copy `.env.example` to `.env` and edit it.
Set an API key only if your model server requires one.

```powershell
.\.venv\Scripts\python.exe run.py
```

Open **http://127.0.0.1:8000** and click **Open app** on the original Lumen
landing page. Choose, drop or paste one image, or select a sample.
It is processed immediately. The **Extracted text** box shows both the
transcription and the image summary. Use **New session** to upload another image.
The existing **New session + photo** button also clears the conversation before
opening the file picker. Dropping/pasting a second image into an active session
shows a reminder instead of replacing its context.

The original website layout, styling and controls are preserved. Type a question
in the right-hand chat panel and press **Send**. Each request sends the original
image (normalized/resized by the OCR pipeline), extracted text, summary, any edits
in the text box, every completed chat turn, and your new question directly to Qwen.
It does not rerun OCR. The backend owns conversation history; the browser cannot
provide forged system messages. Document/image instructions are explicitly marked
as untrusted data in the model prompt. This reduces prompt-injection risk; a prompt
alone cannot guarantee that a model always resists malicious image text.

Click the **microphone**, allow microphone access, speak, then click it again to
send (recording stops automatically after 60 seconds). Local Whisper transcribes
the recording, and that text becomes your question. If a request fails, its text
stays in the composer so you can edit and retry it. Speech input follows the
English/French interface selection.

Use **Read aloud** or the speaker beside an answer to hear the local Kokoro neural
voice. English uses a 70/30 blend of `af_heart` and `af_bella`; French uses
`ff_siwis`. Misaki supplies Kokoro's pronunciation alphabet and the local English
dictionary/parser. Short sentences are grouped for smoother intonation, with a
slightly more relaxed speaking pace. Both source and chat playback use this same
voice path. The speech remains synthesized; voice naturalness is subjective.
Pause/resume, Stop, speed,
mixed-language reading and automatic reply playback are connected. Highlighting
estimates word positions from playback progress; it is not exact word alignment.
Browsers may require a speaker click before allowing automatic audio playback.

The speech packages and about **502 MB of model files** are already installed on
this computer. `setup_speech.py` is a one-time download for a fresh checkout;
Internet access is not used for speech after setup. Audio and synthesized text
stay on the computer running `run.py`; only the transcribed question goes to the
HPC model. Use **localhost** on that computer. No browser cloud speech API or
online voice fallback is used.
The app now warms the voice and both pronunciation paths during startup (before
the server accepts requests). It prepares the complete reading as soon as
image/chat text arrives. Read aloud speaks the extracted words and summary,
skipping their interface headings, including after corrections in the textarea.
When every clip is already generated, the PCM clips are joined into one gapless
WAV. Otherwise playback starts early, clip by clip, as soon as the measured
local generation speed predicts each later clip will be ready before playback
reaches it, so a title cannot start speaking and then wait for the next
paragraph. On a slow CPU this means waiting a little longer up front; if an
unexpected stall still occurs, the button shows “Preparing audio…” until it resumes.
Completed recordings are cached only in browser memory (24 MiB / 16 recordings);
temporary clips also have a 24 MiB cache. New session, edits, language changes
and page close clear these caches. Clips sent for generation are at most 120 characters. Clicked
speech takes priority over queued background messages; the welcome message is
generated only if you select its speaker.
If you click before the full recording is ready, you wait only until enough is
buffered (often just the first sentence); instant replay is available once the
complete recording is cached. Preparation time depends on document length and
CPU load. On Windows the server opts out of EcoQoS "efficiency mode", which
otherwise slows generation by about 45% whenever its terminal is in the
background. Laptop battery saver and low charge still throttle the CPU, so
speech is fastest when plugged in. Chat answers are voiced per sentence and per
quotation in the language the text is written in, so a French sign quoted in an
English answer uses the French voice. The button shows
“Preparing audio…” and Stop remains available. Overlapping speech requests wait
for the local engine instead of being dropped as “busy.” Voice weights,
pronunciation, speed and audio quality settings are unchanged.
The server also reuses generated clips in a bounded in-memory cache (24 MiB,
128 clips, valid for ten minutes). Cached requests bypass a busy model; matching
concurrent requests reuse the first result. This cache survives browser/session
resets, is cleared on server restart, and never writes audio or text to disk.
Frontend HTML/JavaScript responses use `Cache-Control: no-store`, and playback
scripts are versioned to avoid older browser code remaining active after updates.
The local voice uses OpenVINO CPU acceleration in full FP32 precision. On first
startup it builds `models/kokoro/kokoro-lumen-v1.onnx` from the supported downloaded
model, replacing a per-phoneme sequence loop with equivalent tensor operations.
This adds a local model cache; original weights are preserved. No further model
download is needed. If acceleration is unavailable or fails, the original ONNX
engine is used. To disable it for troubleshooting, set
`$env:LUMEN_SPEECH_ACCELERATION = 'off'` before starting the app.
The runtime loads without OpenVINO's optional conversion/telemetry API.
Upgrading an existing checkout also requires `pip install -r requirements.txt`
to install OpenVINO, ONNX, the local pronunciation packages and small English parser. Those
additional packages have already been installed on this computer.

The **Detected language** dropdown updates when OCR completes: English, French,
English + French, or None. It reflects the image's legible words, independently
of the interface/summary language. None includes symbols, no readable words, and
documents where neither English nor French is identified. Manual correction of
the dropdown remains available. Chat answers are labelled **Lumen** and use plain
text. Generated Markdown emphasis is removed before display, speech and history;
literal punctuation in the source transcription is preserved.

On the same row as step 02, a compact confidence percentage uses the lower of
Qwen's text and summary estimates, provided both are available. Hover over it
for the individual scores. They come from the same image-analysis request and
are labelled **estimates**,
not calibrated accuracy measurements or independently verified probabilities.
Scores update when the image response arrives; no scores are invented during
loading. A missing/unassessable score displays `—`; no-text/unreadable images
have no transcription confidence. Editing the report replaces both percentages
with "Edited — not reassessed"; New session and failed uploads clear them.
The badge switches between English and French with the interface language.

Image/context/history are held temporarily in app memory, not in a database.
New session deletes that context; restarting the app also clears it. Idle sessions
expire after one hour and are pruned on session access. Storage is bounded to
32 sessions / 128 MiB of prepared images. Run **one app worker**. Conversation
length is bounded; the app asks for a new session instead of silently dropping old
messages. Microphone audio is processed in memory; larger multipart uploads can
use the framework's temporary upload files, closed after reading.

The app uses your manually maintained tunnel; it does not start an SSH session,
allocate a GPU or launch the model. Keep the model in its existing GPU job.
The API key stays on the Python server. Restart the app after changing `.env`.
The browser and API use one origin, so no separate frontend server is needed.

## Test photos

All 33 original image assets are unchanged, including the ten photos in
`ocr/test images/`, the frontend sample images and the synthetic benchmark images.

To batch-test the ten photos against the same model, set the client environment
variables first (the standalone CLI does not load `.env`):

```powershell
$env:SIGNSPEAK_VLM_BASE_URL = 'http://127.0.0.1:18000/v1'
$env:SIGNSPEAK_VLM_MODEL = 'hackathon-llm'
# Set SIGNSPEAK_VLM_API_KEY privately in your environment.
.\.venv\Scripts\python.exe ocr/run_test_images.py
```

This writes `ocr/out.txt`. Each photo is processed separately.
Use `--json-dir ocr/results` only if you want saved diagnostic results.

## Automated checks

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest ocr/tests -q
node tests/frontend.test.cjs
node tests/speech.test.cjs
```

These use a simulated model HTTP server, not the HPC GPU.

With the app running, `node tests/live_speech.cjs` verifies real local voice
generation, cached-audio handoff in the JS controller and overlapping requests.
It does not measure physical speaker or browser permission behavior.
`node tests/live_document_speech.cjs` measures complete preparation, verifies one
continuous WAV and checks that synthesis never runs during playback. It simulates
playback for the real WAV's full duration. An optional second argument points to
an extraction JSON fixture after the server URL. Physical speakers are not tested.

To explicitly exercise the real model and installed speech models:

```powershell
.\.venv\Scripts\python.exe tests/live_pipeline.py
```

This uses the preserved `one.png`, checks two chat turns and memory, and runs
local voice -> transcription -> HPC answer -> local voice, followed by language
detection on the preserved English, French, bilingual and symbol samples. It needs a working
tunnel and GPU model. Browser microphone permission and physical speaker output
still need to be checked interactively on your device.

## Files

- `run.py`: starts the local app.
- `CanAI_Team_E-feature-frontend/frontend/`: upload page and result box.
- `CanAI_Team_E-feature-frontend/backend/`: extraction/chat endpoints, sessions, local speech and private settings.
- `ocr/src/signspeak_ocr/`: image ingestion and existing VLM request/response validation.
- `ocr/serve_vlm.py`: retained GPU-side model launcher.
- `.env.example`: model connection settings.
- `setup_speech.py`, `requirements-speech.txt`, `models/`: local speech setup and downloaded weights (ignored by Git).

Speech engines: [faster-whisper](https://github.com/SYSTRAN/faster-whisper) and
[Kokoro ONNX](https://github.com/thewh1teagle/kokoro-onnx).
