"""One-time downloads. Speech inference itself never needs Internet access."""
from pathlib import Path
from urllib.request import urlopen
import hashlib
import json
import os
import shutil

ROOT = Path(__file__).resolve().parent / "models"


def download(url, target):
    if target.is_file():
        print(f"Already present: {target.name}", flush=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".part")
    print(f"Downloading {target.name}...", flush=True)
    with urlopen(url, timeout=120) as response, temporary.open("wb") as output:
        shutil.copyfileobj(response, output)
    temporary.replace(target)


def main():
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    from huggingface_hub import snapshot_download
    release = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
    for name in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
        download(release + name, ROOT / "kokoro" / name)
    print("Downloading multilingual Whisper base...", flush=True)
    snapshot_download("Systran/faster-whisper-base", local_dir=ROOT / "whisper-base",
                      allow_patterns=["config.json", "model.bin", "tokenizer.json",
                                      "vocabulary.json", "vocabulary.txt", "preprocessor_config.json"])
    manifest = {}
    for path in ROOT.rglob("*"):
        if path.is_file() and ".cache" not in path.parts and path.name != "downloads.json":
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            manifest[str(path.relative_to(ROOT))] = {"bytes": path.stat().st_size, "sha256": digest}
    (ROOT / "downloads.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("Local speech models are ready. Run python run.py.", flush=True)


if __name__ == "__main__":
    main()
