"""LaneSure claims desk assistant. POST /ask is the contract in the hackathon kit; GET / is a chat page for trying it.
Run:  python app/app.py     then open http://127.0.0.1:8000"""
import os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_ENV = os.path.join(HERE, ".env")
if os.path.exists(_ENV):
    for _line in open(_ENV, encoding="utf-8-sig"):
        _k, _eq, _v = _line.strip().partition("=")
        if _eq and not _k.startswith("#") and _v.strip():
            os.environ.setdefault(_k.strip(), _v.strip())

from fastapi import FastAPI
from fastapi.responses import FileResponse
from pydantic import BaseModel
import base64
import desk, media, store

app = FastAPI(title="LaneSure claims desk assistant")


class User(BaseModel):
    id: str
    role: str


class Ask(BaseModel):
    question: str
    user: User
    conversation_id: str | None = None


@app.post("/ask")
def ask(req: Ask):
    t = time.time()
    try:
        r = desk.ask(req.question, req.user.model_dump(), req.conversation_id)
    except Exception as e:  # never fail the caller; say what happened without guessing an answer
        r = {"answer": "Something went wrong while answering this, so I have no answer to give.", "value": None, "sources": [], "refused": False, "route": "error", "trace": [["Error", type(e).__name__]]}
    r["ms"] = int((time.time() - t) * 1000)
    return r


class Upload(BaseModel):
    name: str = ""
    type: str = ""
    data: str  # base64


class AskMedia(BaseModel):
    question: str = ""
    user: User
    conversation_id: str | None = None
    file: Upload


@app.post("/ask-media")
def ask_media(req: AskMedia):
    """An extension to the kit's contract, used by the chat page: the same question with a photo, scan, PDF or voice note."""
    t = time.time()
    try:
        m = media.read(req.file.name, req.file.type, base64.b64decode(req.file.data.split(",")[-1]))
        r = desk.ask_media(req.question, req.user.model_dump(), req.conversation_id, m, os.path.basename(req.file.name)[:80])
    except Exception as e:
        r = {"answer": "Something went wrong while reading the upload, so I have no answer to give.", "value": None, "sources": [], "refused": False, "route": "error", "trace": [["Error", type(e).__name__]]}
    r["ms"] = int((time.time() - t) * 1000)
    return r


@app.get("/api/meta")
def meta():
    return {"ocr": media.ocr_engine(), "stt": media.stt_engine(), "today": store.TODAY.isoformat(), "chunks": len(store.CHUNKS), "claims": store.one("select count(*) n from claims")["n"],
            "llm": bool(os.environ.get("LLM_CHAIN")) and any(os.environ.get(s.split("|")[2], "") or s.split("|")[2] == "NONE" for s in os.environ.get("LLM_CHAIN", "").split(",") if s.count("|") == 2)}


@app.get("/")
def home():
    return FileResponse(os.path.join(HERE, "static", "chat.html"))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
