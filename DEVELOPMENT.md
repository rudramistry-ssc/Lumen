# Lumen Developer Guide

This document explains how the Lumen repository is organized, how data moves through each service, and how to run tests and local checks when working on the codebase.

For end-user setup, Docker quickstart, and GC network certificate troubleshooting, see [README.md](README.md).

## Repository layout

| Directory | Package / Role | What lives here |
|---|---|---|
| `backend/` | FastAPI app (`main.py`) | HTTP API (`/v1/*`), SQLite storage (`db.py`), session/document/conversation orchestration (`services/`), Docker offline build (`Dockerfile.offline`), and model provisioning/server launcher (`docker_runtime.py`). |
| `frontend/` | Static web UI | Plain HTML/CSS/JS served by FastAPI at `/`. Includes EN/FR translations (`i18n.js`), backend client + mock mode (`api.js`), audio recording/playback (`speech.js`), landing page (`intro.js`), and three bundled sample images (`samples.js`). |
| `ocr/` | `signspeak_ocr` | CPU-only Tesseract OCR pipeline (`ingest -> quality -> tesseract -> refine/preprocess -> parse -> assemble -> validate`), structured output schema (`signspeak-ocr-1.0`), presentation adapter (`integration.py`), and OCR benchmarks (`eval/`). |
| `llm/` | `signspeak_llm` | `llama.cpp` client (`LocalLLM`), `llama-server` launcher (`Server`), vision reconciliation (`Reconciler`), isolated document pipeline (`DocumentProcessor` + `document_worker.py`), deterministic guardrails (`guardrails.py`), and deadline enforcement (`deadline.py`). |
| `speech/` | `signspeak_speech` | Offline Piper TTS wrapper (`PiperSpeech`), pinned English/French voice manifests (`voices.json`, `voices.py`), notation expansion (`text.py`), and ordered multilingual WAV synthesis (`engine.py`). |
| `stt/` | `signspeak_stt` | Offline `whisper.cpp` wrapper (`WhisperSTT`), FFmpeg audio conversion (`convert_audio`), canonical WAV validation (16 kHz mono PCM16, max 60 s / 8 MB), and model provisioning (`provision.py`). |
| `voice/` | `signspeak_voice` | Stateful session and conversation layer (`DocumentSession`, `VoiceConversation`) combining immutable document views, typed/spoken chat history, guardrails, Qwen Q&A, Piper TTS, and Whisper STT. |
| `handoff/` | Validation tooling | Offline readiness inventory (`check.py`), end-to-end upload/chat smoke tests (`smoke.py` / `hybrid_smoke.py`), and real-Qwen guardrail smoke checks (`security_smoke.py`). Not used at runtime. |

## Architecture and data flow

### Service topology (`compose.yaml`)

The root `compose.yaml` defines three services that share one locally built image (`signspeak-app:local`, built from `backend/Dockerfile.offline`):

1. **`models`** (one-shot init): runs `python /app/backend/docker_runtime.py provision` with read-write access to the `models` volume. Downloads missing pinned files and verifies SHA-256 hashes and byte sizes. Exits `0` once verified; subsequent runs make no network calls if files are intact.
2. **`qwen`** (internal model server): waits for `models` to complete, then runs `python /app/backend/docker_runtime.py serve`, which verifies the Qwen weights and `exec`s `llama-server` on internal port `8091` (not published to the host). Healthcheck polls `http://127.0.0.1:8091/health`.
3. **`api`** (FastAPI + static frontend): waits for `qwen` to report healthy, then runs `uvicorn main:app --host 0.0.0.0 --port 8000` (single worker). Published only on `127.0.0.1:${APP_PORT:-8000}`. Mounts `models:/models:ro` and `appdata:/data`.

```mermaid
flowchart TB
    Browser["Browser (frontend/)"]

    subgraph API["api container (uvicorn :8000)"]
        Routers["FastAPI Routers (/v1/sessions, images, chat, read, transcribe, media)"]
        Slot["Single-flight lock (inference_slot = BoundedSemaphore(1))"]
        DocSvc["document_service.py"]
        ConvSvc["conversation_service.py"]
        SessSvc["session_service.py + storage_service.py"]
        Worker["Subprocess: signspeak_llm.document_worker (600s deadline)"]
        OCR["signspeak_ocr (Tesseract)"]
        Voice["signspeak_voice (DocumentSession + VoiceConversation)"]
        Guard["signspeak_llm.guardrails"]
        Piper["signspeak_speech (Piper ONNX)"]
        STT["signspeak_stt (FFmpeg + whisper-cli)"]
    end

    subgraph Qwen["qwen container (llama-server :8091)"]
        LLM["Qwen3-VL-2B-Instruct-Q4_K_M + mmproj-Q8_0 (CPU, 1 slot, 8192 ctx)"]
    end

    subgraph Volumes["Docker Volumes"]
        Models[("models: Qwen GGUF, Piper ONNX, Whisper ggml-base")]
        AppData[("appdata: /data/app.db, /data/documents, /data/media")]
    end

    Browser <-->|"REST + WAV media"| Routers
    Routers --> Slot
    Slot --> DocSvc
    Slot --> ConvSvc
    DocSvc --> Worker
    Worker --> OCR
    Worker -->|"Vision-only JSON request"| LLM
    ConvSvc --> Voice
    Voice --> Guard
    Voice -->|"Text-only Q&A"| LLM
    Voice --> Piper
    Voice --> STT
    Routers --> SessSvc
    SessSvc <--> AppData
    Worker <-->|"SHA-256 document cache"| AppData
    LLM -.-> Models
    Piper -.-> Models
    STT -.-> Models
```

### Request pipelines

#### 1. Image upload (`POST /v1/sessions/{session_id}/images`)

1. `backend/routers/images.py` checks the session, enforces upload size (`MAX_UPLOAD_MB`, capped at 25 MB in document mode) and `image/*` MIME type.
2. `backend/services/document_service.py` acquires `inference_slot` (non-blocking; returns `503` with `Retry-After: 5` if busy) and validates image dimensions with Pillow (`MAX_IMAGE_PIXELS`, default 40M).
3. `DocumentProcessor.process()` computes a cache key from the image bytes and active pipeline configuration (`signspeak-selected-document-2`). If `/data/documents/<key>/` already holds a valid result, it returns the cached document (`cache_hit=true`) without running OCR or Qwen.
4. On a cache miss, it spawns an isolated subprocess (`python -B -m signspeak_llm.document_worker`) bounded by `DOCUMENT_TIMEOUT_SECONDS` (default 600 s). On timeout, the worker process tree is killed without stopping the shared `qwen` server.
5. Inside the worker:
   - `signspeak_ocr.extract_image` runs Tesseract once with preprocessing and adapts the result into `display`, `speech`, and `llm_context` views.
   - `Reconciler.reconcile(..., mode="vision_only")` resizes/EXIF-orients the image (max edge 2048 px) and sends one **independent vision-only** request to `qwen` (no OCR text is passed into the vision prompt). The JSON response (`printed_text_status`, `sections`, `visual_descriptions`, `text_observations`) is strictly validated.
   - `build_vision_document` creates the `signspeak-selected-document-2` artifact with status `needs_review` (or `ocr_unreviewed_fallback` if vision failed), attaches deterministic observations/warnings, keeps OCR comparison advisory only, and runs `guardrails.check_document`.
6. The backend validates view consistency, stores the document JSON in SQLite (`documents`), updates `sessions.text` and `sessions.language` (`en`, `fr`, `mixed`, or `""`), clears any previous messages for that session, and returns `ScanOut`.

#### 2. Read aloud (`POST /v1/sessions/{session_id}/read`)

1. Acquires `inference_slot` and loads the saved document (requires `status == "needs_review"`, else `409`).
2. `VoiceConversation.read_document` synthesizes `selected_views.read_aloud` (or `speech` if `include_visual_descriptions=false`) via `PiperSpeech`. Qwen is not called.
3. `PiperSpeech` loads pinned CPU ONNX voices (`en_US-ljspeech-high`, `fr_FR-siwis-medium`), prepends localized uncertainty notices when flagged, expands notation, inserts 250 ms pauses, and outputs mono 16-bit PCM WAV at 22,050 Hz.
4. `storage_service.save_wav` writes `<32-hex>.wav` to `/data/media` and returns `/v1/media/<filename>`.

#### 3. Voice input (`POST /v1/sessions/{session_id}/transcribe`)

1. `backend/routers/audio.py` validates audio MIME type (`webm`, `ogg`, `wav`, `mp4`, `mpeg`) and size (max 8 MB in document mode).
2. Acquires `inference_slot`, verifies a `needs_review` document exists (`409`), and converts the upload with FFmpeg (`convert_audio`: pipe whitelist, max 60 s, 16 kHz mono PCM16 WAV, 30 s timeout).
3. `WhisperSTT.transcribe` rejects near-silence (`< -90 dBFS`), invokes `whisper-cli` on a temporary WAV file (cleaned up immediately; recordings are not persisted), and returns `TranscriptionOut` with `review_text` and `confirmation_required: true`.
4. The frontend puts `review_text` into the question input so the user can edit it before submitting. Raw audio sent directly to `/chat` in document mode is rejected with `422`.

#### 4. Follow-up chat (`POST /v1/sessions/{session_id}/chat`)

1. Validates `message` (non-empty, no null bytes, max 4000 chars) and acquires `inference_slot`.
2. Loads the saved document and chronological `messages` history from SQLite into a `DocumentSession`.
3. `VoiceConversation.answer_question` runs deterministic guardrails (`signspeak_llm.guardrails`) on the question, document, and history. Blocked inputs return a localized refusal (`status="blocked"`) immediately without calling Qwen, Piper, or writing history.
4. `LocalLLM.answer` sends a **text-only** `/v1/chat/completions` request (`temperature=0`, `seed=42`, `cache_prompt=true`, `enable_thinking=false`) using the saved `llm_context` and conversation history—never re-running OCR or vision. Token count is checked against `/props` `n_ctx` (`8192`) and raises `ContextTooLarge` instead of silently truncating.
5. Output guardrails and numeric-dispute checks run on the reply. If allowed, `session_service.add_turn` saves both user and assistant messages atomically, Piper synthesizes reply audio (falling back to `status="text_only"` if TTS fails), and `ChatOut` is returned.

## Backend API and storage

### HTTP endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/healthz`, `/health` | Returns `{"status": "ok"}`. |
| `GET` | `/docs`, `/openapi.json` | Interactive FastAPI Swagger UI (`/docs`) and OpenAPI JSON schema (`/openapi.json`). |
| `POST` | `/v1/sessions` | Create a new session (`201 SessionOut`). |
| `GET` | `/v1/sessions/{session_id}` | Fetch session metadata and attached document status. |
| `GET` | `/v1/sessions/{session_id}/document` | Return the full saved document JSON without reprocessing. |
| `POST` | `/v1/sessions/{session_id}/images` | Upload an image for OCR + Qwen3-VL processing (`ScanOut`). |
| `POST` | `/v1/sessions/{session_id}/read` | Generate Piper WAV audio for the saved document (`ReadOut`). |
| `POST` | `/v1/sessions/{session_id}/transcribe` | Convert and transcribe a mic clip via FFmpeg + Whisper for review (`TranscriptionOut`). |
| `POST` | `/v1/sessions/{session_id}/chat` | Ask a follow-up question against the saved document and history (`ChatOut`). |
| `POST` | `/v1/sessions/{session_id}/audio` | Legacy clip upload endpoint (stores clip for playback, no transcription). |
| `GET` | `/v1/media/{name}` | Serve generated audio (`^[0-9a-f]{32}\.(mp3|webm|ogg|wav|m4a)$`). |
| `GET` | `/` | Static frontend mount when `FRONTEND_DIR` exists. |

### SQLite schema (`backend/db.py`)

Stored at `DB_PATH` (`/data/app.db` in Docker):

- `sessions(id TEXT PRIMARY KEY, text TEXT, language TEXT, created_at TEXT)`
- `messages(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT, created_at TEXT)` with foreign key cascade and index on `(session_id, id)`
- `documents(session_id TEXT PRIMARY KEY, document_id TEXT, status TEXT, result_json TEXT)` with foreign key cascade

### Key configuration variables

Read by `backend/config.py`, `backend/docker_runtime.py`, and the AI subpackages, and wired in `compose.yaml`:

| Variable | Default (`config.py` / `compose.yaml`) | Purpose |
|---|---|---|
| `IMAGE_PROCESSING_MODE` | `ocr_service` / `document` | Selects integrated Qwen+OCR pipeline (`document`) vs. legacy HTTP OCR service (`ocr_service`). |
| `SIGNSPEAK_LLM_URL` | `http://127.0.0.1:8091` / `http://qwen:8091` | Base URL for `llama-server`. |
| `SIGNSPEAK_CHAT_MAX_TOKENS` | `1024` | Target maximum output tokens per chat reply (clamped dynamically to remaining context). |
| `SIGNSPEAK_CHAT_CONTINUATION_TOKENS` | `256` | Max tokens for one bounded finish-up call if a reply hits `finish_reason="length"` (`0` disables). |
| `SIGNSPEAK_CHAT_TIMEOUT_SECONDS` | `300.0` | HTTP timeout for local chat completions. |
| `SIGNSPEAK_LLM_MODEL` | `/models/qwen/Qwen3VL-2B-Instruct-Q4_K_M.gguf` | Path to GGUF weights. |
| `SIGNSPEAK_LLM_PROJECTOR` | `/models/qwen/mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf` | Path to vision mmproj weights. |
| `SIGNSPEAK_VOICE_DIR` | `/models/voices` | Directory for Piper ONNX voices. |
| `SIGNSPEAK_WHISPER_MODEL` | `/models/whisper/ggml-base.bin` | Path to Whisper GGML model. |
| `SIGNSPEAK_WHISPER_CLI` | `/usr/local/bin/whisper-cli` | Path to compiled `whisper.cpp` CLI. |
| `SIGNSPEAK_LLAMA_SERVER` | `/usr/local/bin/llama-server` | Path to compiled `llama.cpp` server. |
| `SIGNSPEAK_FFMPEG` | `/usr/bin/ffmpeg` | Path to FFmpeg binary for audio conversion. |
| `AI_THREADS` / `SIGNSPEAK_THREADS` | `4` | CPU thread count for `llama-server` and `OMP_NUM_THREADS`. |
| `DOCUMENT_CACHE_DIR` | `data/documents` / `/data/documents` | Persistent SHA-256 document cache directory. |
| `DOCUMENT_TIMEOUT_SECONDS` | `600` | Hard wall-clock deadline for isolated document worker. |
| `DB_PATH` | `data/app.db` / `/data/app.db` | SQLite database path. |
| `MEDIA_DIR` | `data/media` / `/data/media` | Generated audio output directory. |
| `FRONTEND_DIR` | `../frontend` / `/app/frontend` | Static UI directory mounted at `/`. |
| `APP_PORT` | `8000` | Host localhost port bound by Compose. |

## Container build and pinned artifacts

`backend/Dockerfile.offline` uses a two-stage build on `python:3.12-slim-bookworm`:

- **Stage 1 (`native`):** Downloads pinned source tarballs verified by SHA-256 and compiles CPU-only static binaries (`-DGGML_NATIVE=OFF -DGGML_CUDA=OFF`) for `llama.cpp` (`llama-server`) and `whisper.cpp` (`whisper-cli`).
- **Stage 2 (runtime):** Installs `ffmpeg`, `tesseract-ocr` (`eng` + `fra`), copies the native binaries and all Python subpackages (`ocr`, `llm`, `speech`, `stt`, `voice`), installs `backend/requirements-ai.txt`, and copies `backend/`, `frontend/`, and `handoff/`.

`backend/docker_runtime.py provision` downloads and SHA-256 verifies:
- `Qwen3VL-2B-Instruct-Q4_K_M.gguf` (~1.11 GB) and `mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf` (~445 MB)
- `whisper.cpp` `ggml-base.bin` (~148 MB)
- Piper voices `en_US-ljspeech-high` and `fr_FR-siwis-medium`

`backend/docker-compose.yml` and `backend/Dockerfile` preserve the older OCR-only stack (`api` + `ocr/service.py`); use the repository-root `compose.yaml` for the full integrated stack.

## Frontend structure

The UI in `frontend/` uses plain HTML, CSS, and vanilla JavaScript with no build step required:

- `index.html`: Landing screen (`#intro`) and four-step app workspace (`#app`).
- `config.js`: Runtime flags (`APP_NAME`, `API_BASE_URL`, `USE_MOCK`, `SHOW_INTRO`, `MAX_IMAGE_MB`). Set `USE_MOCK = true` to test UI flows without a running backend.
- `i18n.js`: Complete `en` and `fr` string tables (`window.I18N`).
- `api.js`: Fetch wrapper for `/v1/*` routes plus deterministic mock responses for the three sample signs.
- `app.js`: State management, i18n updates (`applyI18n`), drag/drop/paste upload, document review panel, Piper/browser playback, microphone recording, and chat.
- `speech.js`: Browser `MediaRecorder` wrapper and Web Speech fallback helpers.
- `intro.js`: Landing canvas animation and intro-to-app navigation.

## Testing and verification

All Python test suites use `unittest`. When running outside Docker, make sure `backend/requirements-ai.txt` is installed in a virtual environment and include the package source directories on `PYTHONPATH`:

```bash
export PYTHONPATH="backend:llm/src:speech/src:stt/src:voice/src:ocr/src"

# Backend API tests (uses mocked LLM/STT/TTS)
python -B -m unittest discover -s backend/tests -v

# LLM client, context, deadline, document, and guardrail tests
python -B -m unittest discover -s llm/tests -v

# Piper TTS tests
python -B -m unittest discover -s speech/tests -v

# Whisper STT contract tests (stdlib only)
python -B -m unittest discover -s stt/eval -p test_contract.py -v

# Voice conversation and security tests
python -B -m unittest discover -s voice/tests -v
```

For end-to-end validation against a live environment with models and Tesseract installed, use the scripts in `handoff/`:

```bash
# Readiness check (verifies deps, binaries, and SHA-256 hashes; never downloads)
python -B handoff/check.py --ocr-python <path-to-python>

# Upload + chat smoke test
python -B handoff/smoke.py --ocr-python <path-to-python> --start-server \
  --audio <path-to-wav> --confirmed-question "What does the notice say?"

# Guardrail smoke check against live Qwen
python -B handoff/security_smoke.py --ocr-python <path-to-python>
```

## Known constraints

- **Single-flight CPU execution:** Both `inference_slot` (in FastAPI) and `--parallel 1` (in `llama-server`) allow one heavy job at a time. Run `uvicorn` with one worker.
- **No authentication:** Designed for local localhost demos only (`127.0.0.1:8000`).
- **No browser session reload recovery:** Documents and history persist in SQLite across container restarts, but refreshing the browser creates a new UI session ID.
- **Lightweight guardrails:** `signspeak_llm/guardrails.py` uses deterministic pattern checks and structural boundaries; it reduces prompt-injection risk but does not guarantee immunity or factual accuracy.
- **Cache privacy:** `/data/documents` stores uploaded image bytes and extracted evidence locally; treat the `appdata` volume as sensitive data.
