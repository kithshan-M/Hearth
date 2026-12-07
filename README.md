# Hearth: a local coding agent

A coding agent that runs entirely on your own computer: a local model (Ollama or llama.cpp),
a Python agent server, and (from phase 3) a VS Code extension. The agent never changes a file
without your approval: edits come back as proposals, and shell commands are allow-listed.

## Status

| Phase | What | State |
|---|---|---|
| 0 · Setup | Model answers over the local API | Code ready (`check_model.py`); needs Ollama installed |
| 1 · Agent loop | Loop, 6 tools, safety checks, CLI | Built, tested against a mock model |
| 2 · Web search | SearXNG + `web_search`, `fetch_url` | Built; SearXNG verified live; gate needs a real model |
| 3 · VS Code | Sidebar chat, diff approval | Built; compiles; server path tested end to end with a fake model; UI needs a manual F5 check |
| 4–7 | Reliability, code search, memory/plans, polish | Not started |

## Layout

```
agent-server/
  config.py        model URL and name, limits, safe command list (all overridable by env vars)
  tools.py         Workspace: list_dir, read_file, search_code, edit_file, write_file, run_command
  web.py           web_search (SearXNG) and fetch_url (page -> clean text)
  agent.py         the loop that talks to the model
  server.py        FastAPI on 127.0.0.1:5055: POST /chat, POST /reset, GET /health
  cli.py           the same agent in a terminal, with coloured diffs and apply/reject
  check_model.py   phase 0 gate: plain answer + tool-call test
  tests/           mock-model tests (no real model needed)
examples/buggy-calc/   small project with a planted bug, for the phase 1 gate
vscode-extension/
  src/extension.ts     commands, editor context (project, open file, selection, errors)
  src/chatView.ts      sidebar chat, pending edits, apply/reject
  src/edits.ts         diff view for proposals; applies approved edits (Ctrl+Z undoes them)
  src/api.ts           HTTP client for the agent server (long timeout for CPU models)
  media/               webview script, styles, activity-bar icon
searxng/
  docker-compose.yml   SearXNG on 127.0.0.1:8888
  settings.yml         defaults + JSON output enabled
  .env                 SEARXNG_SECRET (git-ignored; create it yourself on a new machine)
```

## Setup (Windows)

1. **Model (phase 0).** Install Ollama from ollama.com. Before starting it, set a larger context:
   `setx OLLAMA_CONTEXT_LENGTH 32768`, then restart Ollama. Pull a tool-calling model, e.g.
   `ollama pull qwen3:8b`, and make sure `MODEL` in `agent-server/config.py` (or the `MODEL`
   environment variable) matches `ollama list` exactly.
2. **Agent server.**
   ```
   cd agent-server
   py -3.11 -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   python check_model.py          # phase 0 gate
   python -m pytest -q tests      # mock-model tests
   python server.py               # http://127.0.0.1:5055/health
   ```
3. **Phase 1 gate.** `python cli.py ..\examples\buggy-calc` and type:
   `The tests fail. Run them, find the bug and fix it.` Approve the diff, then run the tests again.
4. **Web search (phase 2).** Start Docker Desktop, then:
   ```
   cd searxng
   echo SEARXNG_SECRET=<random hex> > .env     # only once; python -c "import secrets; print(secrets.token_hex(32))"
   docker compose up -d
   ```
   http://localhost:8888/search?q=python&format=json should return JSON.
   **Phase 2 gate:** ask the agent about a library released after your model's training cutoff
   and check that it searches, reads the docs with `fetch_url`, and answers from them.

5. **VS Code extension (phase 3).** With `python server.py` running:
   ```
   cd vscode-extension
   npm install
   code .
   ```
   Press **F5**. In the new window, open a project folder (try `examples/buggy-calc`), click the
   robot icon in the left bar and type a task. Each proposed change appears as a card with
   **View diff / Apply / Reject**; the first diff opens automatically. Right-click in a file for
   **Fix Errors in This File** or (with a selection) **Ask About Selection**. The **+** button starts
   a new conversation. Settings: `localAgent.serverUrl`, `localAgent.requestTimeoutMinutes`.

   **Phase 3 gate:** diff approval works on real edits: apply one, check the file, undo with Ctrl+Z.

   To install it permanently: `npm install -g @vscode/vsce`, `vsce package`, then
   `code --install-extension local-coding-agent-0.1.0.vsix`.

## Web safety

- Search and fetched pages are labelled as untrusted, and the system prompt tells the model
  never to follow instructions in them. Your approval of each edit is the real protection.
- `fetch_url` only fetches public http(s) addresses. It refuses localhost, private network
  ranges and `file://`, and re-checks every redirect, so a page can't steer the agent into
  local services like Ollama or your router.

## Notes

- `run_command` runs against files on disk, so tests don't see unapplied proposals.
  Python commands use the project's own `.venv` if it has one, otherwise the agent server's Python.
- To add a tool: add a method on `Workspace` in `tools.py`, its schema to `TOOL_SCHEMAS`,
  and register it in `Agent.tools` in `agent.py`.
