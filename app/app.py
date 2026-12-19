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

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
import base64
import dashboard, desk, llm, media, memory, store, vector

app = FastAPI(title="LaneSure claims desk assistant")


def traced_ask(question, user, conversation_id=None):
    """desk.ask, as one LangSmith run when tracing is switched on; the model calls inside it nest under it."""
    if not llm.tracing():
        return desk.ask(question, user, conversation_id)
    from langsmith import traceable
    run = traceable(name="ask", run_type="chain", tags=["claims-desk"])(desk.ask)
    try:
        return run(question, user, conversation_id)
    finally:
        llm.flush()


def shape(answer, route="error"):
    return {"answer": answer, "value": None, "sources": [], "refused": False, "route": route, "trace": []}


@app.post("/ask")
async def ask(request: Request):
    """The kit's contract. Lenient about the request, because the runner sends "user": {} when a question has none:
    a missing user or role gets a customer's access, and a malformed body gets an answer in the contract's shape."""
    t = time.time()
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(shape("The request was not valid JSON, so there is no question to answer."), status_code=400)
    if not isinstance(body, dict):
        return JSONResponse(shape("The request must be a JSON object with a question."), status_code=400)
    try:
        r = traced_ask(body.get("question"), body.get("user"), body.get("conversation_id"))
    except Exception as e:  # never fail the caller; say what happened without guessing an answer
        r = dict(shape("Something went wrong while answering this, so I have no answer to give."), trace=[["Error", type(e).__name__]])
    r["ms"] = int((time.time() - t) * 1000)
    u = body.get("user")
    dashboard.log(r, u.get("role") if isinstance(u, dict) else None)
    return r


class User(BaseModel):
    id: str = ""
    role: str = ""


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
            "llm": llm.on(), "models": [m for _, m, _ in llm.specs()] if llm.on() else [], "memory": memory.kind(), "tracing": llm.tracing(), "vectors": "pinecone" if vector.on() else None, "llm_last_error": llm.LAST.get("error")}


@app.get("/")
def home():
    return FileResponse(os.path.join(HERE, "static", "chat.html"))


@app.get("/dashboard")
def dashboard_page():
    return FileResponse(os.path.join(HERE, "static", "dashboard.html"))


@app.get("/api/dashboard")
def dashboard_data(role: str = "claims_executive"):
    return dashboard.data(role if role in ("claims_executive", "claims_manager") else "claims_executive")


@app.get("/api/guardrails")
def guardrail_checks():
    return dashboard.guardrails()


@app.get("/api/llm-check")
def llm_check(model: str = ""):
    """One tiny model call, to see whether the model chain (or one named free model) works. Never shows a key."""
    if not llm.on():
        return {"on": False}
    if model:
        if not model.endswith(":free") or not os.environ.get("OPENROUTER_API_KEY"):
            return {"error": "free OpenRouter models only"}
        try:
            from langchain_openai import ChatOpenAI
            t = time.time()
            m = ChatOpenAI(model=model, base_url="https://openrouter.ai/api/v1", api_key=os.environ["OPENROUTER_API_KEY"], timeout=20, max_retries=0, temperature=0, max_tokens=300)
            r = m.invoke('Reply with JSON only: {"label": "contact"}')
            return {"model": model, "reply": str(r.content)[:80], "seconds": round(time.time() - t, 1)}
        except Exception as e:
            return {"model": model, "error": (type(e).__name__ + ": " + str(e))[:160]}
    out = llm._run("check", "Reply with the single word OK.", "Say OK. (" + str(int(time.time())) + ")", 300)
    return {"on": True, "reply": (out or "")[:40], "model": llm.LAST.get("model"), "error": llm.LAST.get("error")}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
