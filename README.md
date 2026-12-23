# Lumen

Lumen reads signs, posters, and notices from photos, speaks the text aloud, and answers follow-up questions in English or French. It was built by Team E for CanAI Garage 2026 as a local hackathon proof of concept.

> **Note:** This is an experimental proof of concept. Vision transcripts and chat answers can contain errors, so always double-check important details (dates, addresses, phone numbers, warnings) against the original image.

## How it works

1. **Upload a photo** (or pick one of the three built-in sample notices).
2. **Read and verify the text.** Lumen runs OCR (Tesseract) and a vision-language model (`Qwen3-VL-2B` via `llama.cpp`) to pull out the text, detect English or French, and flag warnings or visual notes.
3. **Listen.** Click **Read aloud** to generate spoken audio locally using Piper TTS in the matching language.
4. **Ask follow-up questions.** Type a question or record your voice with the microphone. Voice recordings are transcribed locally with `whisper.cpp` into the question box so you can check and edit them before pressing **Send**. Follow-up answers use the saved reading and chat history without scanning the image again.

```mermaid
flowchart LR
    User["Browser UI (EN / FR)"]

    subgraph Docker["Docker Compose (localhost:8000)"]
        API["FastAPI Backend (api:8000)"]
        OCR["Tesseract OCR"]
        Piper["Piper TTS (WAV audio)"]
        Whisper["whisper.cpp + FFmpeg (STT)"]
        Qwen["Qwen3-VL Server (qwen:8091)"]
        Data[("appdata volume: SQLite, cache, audio")]
        Models[("models volume: GGUF, voices, Whisper")]
    end

    User <-->|"HTTP / REST + Audio"| API
    API -->|"Image upload"| OCR
    API <-->|"Vision & follow-up Q&A"| Qwen
    API -->|"Read aloud & reply audio"| Piper
    API -->|"Mic recording"| Whisper
    API <--> Data
    Qwen -.->|"Reads weights"| Models
    API -.->|"Reads voices & Whisper"| Models
```

For a deeper technical breakdown of the packages, API routes, container setup, and tests, see [DEVELOPMENT.md](DEVELOPMENT.md).

## Running Lumen

You need Docker with the Docker Compose plugin. From the repository root:

```bash
docker compose up --build
```

Once the `api` container is healthy, open **http://localhost:8000** in your browser. Interactive API docs are available at **http://localhost:8000/docs**.

If port `8000` is already in use, pick another port:

```bash
# Linux / macOS / WSL (Bash)
APP_PORT=8001 docker compose up --build
```

```powershell
# Windows PowerShell
$env:APP_PORT = "8001"
docker compose up --build
```

### First run vs. later runs

- **First run requires internet access.** Docker builds `llama-server` and `whisper-cli`, installs Python dependencies, and runs the `models` setup container to download about **1.9 GB** of pinned model files (Qwen3-VL weights and projector, Piper English/French voices, and Whisper base). Every file is checked against its expected size and SHA-256 hash.
- **Later runs work offline.** Once the image is built and the `models` volume is populated, you can start Lumen with no internet connection:

  ```bash
  docker compose up --pull never --no-build
  ```

  The `models` container verifies the files on disk without making network calls, then hands off to `qwen` and `api`.

### Resource expectations

This setup runs on CPU by default and needs no GPU drivers. Plan for:

- **8 GB RAM** allocated to Docker (**12 GB recommended**).
- **~10 GB free disk space** for the image, build layers, and downloaded models.
- **Several minutes per photo** on CPU. You can tune CPU threads with `AI_THREADS` (defaults to `4`).

## Trying it out

1. Open **http://localhost:8000** and click **Open app**.
2. Upload a clear, well-lit English or French photo, or click one of the three sample notices.
3. Wait for reading to finish. A `needs_review` status means the reading succeeded and is ready for you to check. Warnings and visual descriptions appear separately from printed text.
4. Click **Read aloud** to hear the text. Some browsers require a direct click before playing audio.
5. Ask a question in the chat box, or use the microphone button: click to record, click again to stop, check the transcribed text in the input box, and press **Send**.
6. To confirm offline behavior, disconnect from the network after the first setup and try uploading a sample or asking follow-up questions.

A few things to keep in mind during demos:
- Microphone access in the browser requires `http://localhost` (or HTTPS).
- Chat answers follow the interface language (`EN` or `FR`), while **Read aloud** uses the document's detected language.
- Only one heavy AI task (image reading, transcription, read-aloud, or chat) runs at a time. Sending a second request while one is still running returns HTTP `503` so you can retry once it finishes.
- Reloading the browser tab starts a fresh UI session. Keep the tab open while showing a conversation.

## Common commands

```bash
# Check container status
docker compose ps -a

# Watch logs across setup, model server, and API
docker compose logs -f models qwen api

# Stop containers (keeps downloaded models and app data)
docker compose down
```

Avoid running `docker compose down -v` unless you want to delete the `models` and `appdata` volumes and re-download everything.

## Troubleshooting

### Running on the Government of Canada (GC) network (`CERTIFICATE_VERIFY_FAILED`)

When building the image or downloading models on a GC network (or another corporate network that inspects HTTPS traffic), you may see an error like this when `models` starts or during `docker compose up --build`:

```text
models-1  | ssl.SSLCertVerificationError: [SSL: CERTIFICATE_VERIFY_FAILED]
certificate verify failed: self-signed certificate in certificate chain
models-1  | urllib.error.URLError: <urlopen error [SSL: CERTIFICATE_VERIFY_FAILED] ...>
models-1 exited with code 1
```

**Why this happens:** The network intercepts outbound HTTPS connections using its own root certificate (for example `GOC-GDC-ROOT-A`). Containers start with standard Linux root certificates only, so Python, `pip`, and `curl` inside Docker reject the inspected connection until the network's root certificate is added to the container trust store. No GC certificate is committed to this repository; you export it locally from your machine and keep it out of Git (`certs/*.crt` is already listed in `.gitignore`).

**How to fix it:**

1. **Export the root certificate from Windows.** Open PowerShell and run:

   ```powershell
   $cert = Get-ChildItem Cert:\LocalMachine\Root |
     Where-Object { $_.Subject -like "*GOC-GDC-ROOT-A*" }

   Export-Certificate -Cert $cert -FilePath "$env:USERPROFILE\GOC-GDC-ROOT-A.cer"
   certutil -encode "$env:USERPROFILE\GOC-GDC-ROOT-A.cer" "$env:USERPROFILE\GOC-GDC-ROOT-A.crt"
   ```

   *(If your network uses a different root CA name, replace `GOC-GDC-ROOT-A` with that certificate's subject name.)*

2. **Copy the `.crt` file into `certs/` at the repository root.** In WSL or Bash:

   ```bash
   mkdir -p certs
   cp /mnt/c/Users/<WindowsUsername>/GOC-GDC-ROOT-A.crt certs/
   ```

   Only copy the public root certificate (`.crt`), never private keys, and do not commit anything inside `certs/`.

3. **Enable certificate trust in `backend/Dockerfile.offline`.** Open `backend/Dockerfile.offline` and locate the three `# [ROOT CA ...]` marker comments:

   - Under `# [ROOT CA 1/3]` and `# [ROOT CA 3/3]`, add:

     ```dockerfile
     COPY certs/*.crt /usr/local/share/ca-certificates/
     RUN update-ca-certificates
     ```

   - Under `# [ROOT CA 2/3]`, add:

     ```dockerfile
     ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
         REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
     ```

4. **Rebuild the `models` image without cache and start the stack:**

   ```bash
   docker compose build --no-cache models
   docker compose up
   ```

Once the container trusts the root CA, TLS verification stays enabled and the one-time model download succeeds.

### Port 8000 is already in use

Start Compose with `APP_PORT=8001` (see [Running Lumen](#running-lumen)) and open `http://localhost:8001`.

### API returns `503` while testing

Because inference runs on CPU, the backend processes one AI job at a time. Wait for the current image upload, transcription, or chat response to finish, then try again.

### Microphone recording fails

Browsers only expose microphone APIs on `http://localhost`, `http://127.0.0.1`, or HTTPS origins. Make sure you opened the app at `http://localhost:8000` (not a LAN IP) and allowed microphone permissions for the site.

## More documentation

- [Technical developer guide](DEVELOPMENT.md)
- [Backend setup and endpoints](backend/README.md)
- [Frontend guide](frontend/README.md) and [API contract](frontend/API_CONTRACT.md)
- [Document schema](llm/DOCUMENTS.md)
- [AI readiness and smoke checks](handoff/README.md)
- [Speech voice licenses](speech/LICENSES.md)
