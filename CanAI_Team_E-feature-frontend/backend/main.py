"""Image extraction, session chat and local speech; also serves the original UI."""
from pathlib import Path
from contextlib import asynccontextmanager

from typing import Literal
from uuid import UUID

from fastapi import FastAPI, Form, HTTPException, UploadFile, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from signspeak_ocr import analyze_image
from signspeak_ocr.errors import ConfigError, VlmConnectionError, VlmResponseError
from signspeak_ocr.chat import answer_question
from signspeak_ocr.ingest import load_image
from signspeak_ocr.vlm import encode_image
from config import get_settings
from sessions import SessionStore
from local_speech import speech_status, synthesize, transcribe, warm_speech

@asynccontextmanager
async def lifespan(app):
    await run_in_threadpool(warm_speech)
    yield


app = FastAPI(title="Lumen image reader", lifespan=lifespan)
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
sessions = SessionStore()


@app.middleware("http")
async def current_frontend(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.endswith((".js", ".html")):
        response.headers["Cache-Control"] = "no-store"
    return response


class Confidence(BaseModel):
    text: int | None = Field(ge=0, le=100, strict=True)
    summary: int | None = Field(ge=0, le=100, strict=True)
    method: Literal["model_estimate"] = "model_estimate"


class Extraction(BaseModel):
    session_id: str
    text: str
    summary: str
    language: Literal["en", "fr", "mixed", "none"]
    summary_language: Literal["en", "fr"]
    confidence: Confidence


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    session_id: UUID
    message: str = Field(min_length=1, max_length=4000)
    language: Literal["en", "fr"] = "en"
    context_text: str = Field(default="", max_length=20000)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/extract", response_model=Extraction)
async def extract(image: UploadFile, session_id: UUID | None = Form(None)):
    try:
        data = await image.read(MAX_UPLOAD_BYTES + 1)
    finally:
        await image.close()
    if not data:
        raise HTTPException(422, "Choose a nonempty image.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Choose an image smaller than 10 MB.")
    if not (image.content_type or "").startswith("image/"):
        raise HTTPException(415, "Choose an image file.")

    session = sessions.reserve(str(session_id) if session_id else None, len(data))
    try:
        return await process_image(data, session)
    except BaseException:
        sessions.delete(session.id)
        raise


async def process_image(data, session):
    try:
        config = get_settings().vlm_config()
        result = await run_in_threadpool(analyze_image, data, vlm_config=config)
    except (ConfigError, ValidationError):
        raise HTTPException(503, "The model connection is not configured correctly.") from None
    if result["validation"]["overall_status"] == "failed":
        codes = {error["code"] for error in result["errors"]}
        if codes & {"invalid_input", "unsupported_image", "image_too_large"}:
            raise HTTPException(422, "This image could not be read. Choose a JPG, PNG or WebP image.")
        if "vlm_connection_failed" in codes:
            raise HTTPException(503, "Cannot reach the HPC model. Check your SSH tunnel, model server, URL and API key.")
        raise HTTPException(502, "The model could not process this image. Please try again.")
    image_url = await run_in_threadpool(prepare_chat_image, data, config)
    sessions.finish_upload(session, image_url, result)
    return {"session_id": session.id, "text": result["text"], "summary": result["summary"],
            "language": result["language"],
            "summary_language": "fr" if config.summary_language.lower().startswith("fr") else "en",
            "confidence": {**result["confidence"], "method": "model_estimate"}}


def prepare_chat_image(data, config):
    return encode_image(load_image(data).working, config)[0]


@app.post("/api/chat")
async def chat(question: Question):
    session = sessions.begin_chat(str(question.session_id))
    try:
        answer = await run_in_threadpool(
            answer_question, get_settings().vlm_config(), image_url=session.image_url,
            text=session.text, summary=session.summary, uncertainties=session.uncertainties,
            history=list(session.history), question=question.message,
            language=question.language, edited_text=question.context_text,
        )
        sessions.finish_chat(session, question.message, answer)
        return {"reply": answer, "language": question.language}
    except (ConfigError, ValidationError):
        raise HTTPException(503, "The model connection is not configured correctly.") from None
    except VlmConnectionError as error:
        if error.details.get("http_status") == 400:
            raise HTTPException(422, "The model could not accept this context. Try a shorter question or a New session.") from None
        raise HTTPException(503, "Cannot reach the HPC model. Check your SSH tunnel and try again.") from None
    except VlmResponseError:
        raise HTTPException(502, "The model could not finish an answer. Please try again.") from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    finally:
        sessions.release_chat(session)


@app.delete("/api/sessions/{session_id}", status_code=204)
def delete_session(session_id: UUID):
    sessions.delete(str(session_id))


class SpeechText(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=1200)
    language: Literal["en", "fr"] = "en"


@app.get("/api/speech/status")
def local_speech_status():
    return speech_status()


@app.post("/api/speech/transcribe")
async def speech_to_text(audio: UploadFile, language: Literal["en", "fr"] = Form("en")):
    try:
        data = await audio.read(12 * 1024 * 1024 + 1)
    finally:
        await audio.close()
    if len(data) > 12 * 1024 * 1024:
        raise HTTPException(413, "This recording is too large. Record a shorter question.")
    if not data:
        raise HTTPException(422, "No audio was recorded.")
    text = await run_in_threadpool(transcribe, data, language)
    return {"text": text, "language": language}


@app.post("/api/speech/synthesize")
async def text_to_speech(request: SpeechText):
    audio = await run_in_threadpool(synthesize, request.text, request.language)
    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})


app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
