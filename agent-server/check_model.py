"""Phase 0 gate: does the model answer over the local API, and can it call tools?

Usage: python check_model.py"""
import json
import sys
import time

import httpx

import config

URL = f"{config.LLM_BASE_URL}/chat/completions"
print(f"Model {config.MODEL} at {config.LLM_BASE_URL}\n")


def ask(messages, tools=None):
    body = {"model": config.MODEL, "messages": messages, "temperature": config.TEMPERATURE}
    if tools:
        body["tools"] = tools
    start = time.time()
    r = httpx.post(URL, json=body, timeout=config.MODEL_TIMEOUT)
    r.raise_for_status()
    return r.json()["choices"][0]["message"], time.time() - start


try:
    msg, secs = ask([{"role": "user", "content": "Write a one-line Python function that reverses a string."}])
except httpx.HTTPError as e:
    sys.exit(f"FAIL: could not get an answer: {e}\nIs Ollama running, and does `ollama list` show {config.MODEL}?")
print(f"1. Plain answer ({secs:.0f}s):\n{(msg.get('content') or '').strip()[:400]}\n")

tool = {"type": "function", "function": {
    "name": "read_file", "description": "Read a file in the project",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}}
msg, secs = ask([{"role": "user", "content": "What is in main.py? Use the tool."}], [tool])
calls = msg.get("tool_calls") or []
if calls and calls[0]["function"]["name"] == "read_file":
    args = calls[0]["function"]["arguments"]
    args = json.loads(args) if isinstance(args, str) else args
    print(f"2. Tool call ({secs:.0f}s): read_file({args})  -> PASS")
    print("\nPhase 0 gate passed: the model answers and calls tools.")
else:
    print(f"2. Tool call ({secs:.0f}s): FAIL, the model replied with text instead:\n{msg.get('content')!r}")
    sys.exit("Pick a model with tool-calling support (Qwen, gpt-oss, Gemma, Mistral families).")
