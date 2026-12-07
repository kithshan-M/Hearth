"""Settings for the agent server. Every value can be overridden with an environment variable."""
import os


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


# --- Model runtime -----------------------------------------------------------
# Ollama: http://localhost:11434/v1   llama.cpp llama-server: http://localhost:8080/v1
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://localhost:11434/v1").rstrip("/")
# Must match a name from `ollama list` exactly.
MODEL = os.getenv("MODEL", "qwen3:8b")
LLM_API_KEY = os.getenv("LLM_API_KEY", "local")  # local runtimes ignore it
TEMPERATURE = float(os.getenv("TEMPERATURE", "0.2"))
MODEL_TIMEOUT = _env_int("MODEL_TIMEOUT", 600)  # seconds; CPU-only models are slow

# --- Agent loop --------------------------------------------------------------
MAX_STEPS = _env_int("MAX_STEPS", 25)
MAX_BAD_TOOL_CALLS = _env_int("MAX_BAD_TOOL_CALLS", 5)
MAX_TOOL_OUTPUT = _env_int("MAX_TOOL_OUTPUT", 6000)  # characters per tool result
MAX_HISTORY_MESSAGES = _env_int("MAX_HISTORY_MESSAGES", 10)

# --- Web search (phase 2) -----------------------------------------------------
SEARXNG_URL = os.getenv("SEARXNG_URL", "http://localhost:8888").rstrip("/")

# --- Shell commands ----------------------------------------------------------
# A command runs only if its first words match one of these prefixes exactly.
SAFE_COMMANDS = [
    ["pytest"],
    ["python", "-m", "pytest"],
    ["python", "-m", "unittest"],
    ["py", "-m", "pytest"],
    ["npm", "test"],
    ["npm", "run", "test"],
    ["npm", "run", "lint"],
    ["npm", "run", "build"],
    ["npx", "tsc", "--noEmit"],
    ["npx", "eslint"],
    ["ruff", "check"],
    ["flake8"],
    ["mypy"],
    ["go", "test"],
    ["go", "vet"],
    ["cargo", "test"],
    ["cargo", "check"],
    ["git", "status"],
    ["git", "diff"],
    ["git", "log"],
]
COMMAND_TIMEOUT = _env_int("COMMAND_TIMEOUT", 120)

# --- HTTP server -------------------------------------------------------------
HOST = "127.0.0.1"  # never bind to 0.0.0.0: anyone on the network could drive the agent
PORT = _env_int("PORT", 5055)
