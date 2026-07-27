import uuid
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.rule_agent import RuleAgent

app = FastAPI(title="Skylark BI Agent")
agent = RuleAgent()

# in-memory session store - fine for a prototype, not for anything with
# more than one worker process. see decision log.
SESSIONS: dict[str, list] = {}


class ChatRequest(BaseModel):
    session_id: str | None = None
    message: str


@app.post("/chat")
def chat(req: ChatRequest):
    session_id = req.session_id or str(uuid.uuid4())
    history = SESSIONS.get(session_id, [])
    history.append({"role": "user", "content": req.message})

    reply, updated_history = agent.run(history)
    SESSIONS[session_id] = updated_history

    return {"session_id": session_id, "reply": reply}


@app.post("/reset")
def reset(session_id: str):
    SESSIONS.pop(session_id, None)
    return {"ok": True}


@app.get("/health")
def health():
    return {"status": "ok"}


app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
def index():
    return FileResponse("static/index.html")
