"""HTTP server for the VS Code extension. Binds to 127.0.0.1 only.

POST /chat   {project, task, open_file?, selection?, diagnostics?, new_conversation?}
             -> {answer, edits: [{path, absolute_path, original, proposed}], log}
POST /reset  {project}
GET  /health
"""
from __future__ import annotations

import threading
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

import config
from agent import Agent, ModelError
from tools import Workspace

app = FastAPI(title="Hearth agent server")

_histories: dict[str, list[dict]] = {}
_locks: dict[str, threading.Lock] = {}


class ChatRequest(BaseModel):
    project: str
    task: str
    open_file: str | None = None
    selection: str | None = None
    diagnostics: list[str] | str | None = None
    new_conversation: bool = False


class ResetRequest(BaseModel):
    project: str


def _key(project: str) -> str:
    return str(Path(project).resolve()).lower()


@app.get("/health")
def health():
    reachable = False
    try:
        r = httpx.get(f"{config.LLM_BASE_URL}/models", timeout=3)
        reachable = r.status_code == 200
    except httpx.HTTPError:
        pass
    return {"status": "ok", "model": config.MODEL, "llm_base_url": config.LLM_BASE_URL,
            "model_runtime_reachable": reachable}


@app.post("/reset")
def reset(req: ResetRequest):
    _histories.pop(_key(req.project), None)
    return {"ok": True}


@app.post("/chat")
def chat(req: ChatRequest):  # sync def: FastAPI runs it in a worker thread
    try:
        ws = Workspace(req.project)
    except ValueError as e:
        raise HTTPException(400, str(e))
    key = _key(req.project)
    lock = _locks.setdefault(key, threading.Lock())
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "The agent is already working on a task in this project.")
    try:
        if req.new_conversation:
            _histories.pop(key, None)
        history = _histories.setdefault(key, [])
        context = {"open_file": req.open_file, "selection": req.selection, "diagnostics": req.diagnostics}
        try:
            result = Agent(ws).run(req.task, history=history, context=context)
        except ModelError as e:
            raise HTTPException(502, str(e))
        history += [{"role": "user", "content": req.task},
                    {"role": "assistant", "content": result["answer"]}]
        del history[:-config.MAX_HISTORY_MESSAGES]
        return result
    finally:
        lock.release()


if __name__ == "__main__":
    print(f"Agent server on http://{config.HOST}:{config.PORT}  (model: {config.MODEL} at {config.LLM_BASE_URL})")
    uvicorn.run(app, host=config.HOST, port=config.PORT)
