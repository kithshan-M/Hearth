"""Tools the model can call. All file access is locked to the project folder, and
edit_file / write_file only record proposals: nothing is written to disk here."""
from __future__ import annotations

import difflib
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import config


class ToolError(Exception):
    """A tool call that was valid but could not be carried out. The message goes back to the model."""


SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", "out",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".next", ".idea", ".vscode-test", "target",
}
MAX_FILE_BYTES = 1_000_000
MAX_LIST_ENTRIES = 300
MAX_SEARCH_MATCHES = 100
FORBIDDEN_SHELL_CHARS = re.compile(r"[|&;<>`$\r\n]")


def truncate(text: str, limit: int | None = None) -> str:
    limit = limit or config.MAX_TOOL_OUTPUT
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated: {len(text) - limit} more characters]"


def truncate_tail(text: str, limit: int | None = None) -> str:
    """Keep the end of the text (test summaries and errors are at the end)."""
    limit = limit or config.MAX_TOOL_OUTPUT
    if len(text) <= limit:
        return text
    return f"[truncated: first {len(text) - limit} characters omitted] ...\n" + text[-limit:]


def _is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return b"\0" in f.read(1024)
    except OSError:
        return True


class Workspace:
    def __init__(self, root: str | os.PathLike):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise ValueError(f"Project folder does not exist: {self.root}")
        self.proposals: dict[str, str] = {}  # relative path -> proposed content ("\n" newlines)
        self.originals: dict[str, str | None] = {}  # relative path -> content before edits (None = new file)
        self.crlf: dict[str, bool] = {}  # relative path -> file used Windows line endings

    # --- helpers ------------------------------------------------------------
    def _resolve(self, path: str) -> Path:
        if not isinstance(path, str) or not path.strip():
            raise ToolError("A path is required.")
        p = (self.root / path.strip()).resolve()
        if p != self.root and not p.is_relative_to(self.root):
            raise ToolError(f"Refused: '{path}' is outside the project folder.")
        return p

    def _rel(self, p: Path) -> str:
        rel = p.relative_to(self.root).as_posix()
        return rel or "."

    def _read_disk(self, p: Path) -> str:
        if p.stat().st_size > MAX_FILE_BYTES * 5:
            raise ToolError(f"'{self._rel(p)}' is too large to read.")
        if _is_binary(p):
            raise ToolError(f"'{self._rel(p)}' looks like a binary file.")
        raw = p.read_bytes().decode("utf-8", errors="replace")
        self.crlf.setdefault(self._rel(p), "\r\n" in raw)
        return raw.replace("\r\n", "\n")

    def _current(self, p: Path) -> str | None:
        """Content as the model should see it: the proposal if there is one, else the disk."""
        rel = self._rel(p)
        if rel in self.proposals:
            return self.proposals[rel]
        if not p.exists():
            return None
        if p.is_dir():
            raise ToolError(f"'{rel}' is a folder, not a file.")
        return self._read_disk(p)

    def _propose(self, p: Path, new_content: str) -> str:
        rel = self._rel(p)
        if rel not in self.originals:
            self.originals[rel] = self._read_disk(p) if p.exists() else None
        before = self.proposals.get(rel, self.originals[rel] or "")
        self.proposals[rel] = new_content
        diff = "".join(difflib.unified_diff(
            before.splitlines(keepends=True), new_content.splitlines(keepends=True),
            fromfile=f"a/{rel}", tofile=f"b/{rel}", n=2,
        ))
        return truncate(diff or "(no change)", 2000)

    # --- tools --------------------------------------------------------------
    def list_dir(self, path: str = ".", depth: int = 2) -> str:
        base = self._resolve(path)
        if not base.is_dir():
            raise ToolError(f"'{path}' is not a folder.")
        depth = max(1, min(int(depth), 4))
        lines: list[str] = []

        def walk(d: Path, level: int):
            try:
                entries = sorted(d.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
            except OSError:
                return
            for e in entries:
                if len(lines) >= MAX_LIST_ENTRIES:
                    return
                if e.is_dir():
                    if e.name in SKIP_DIRS:
                        continue
                    lines.append("  " * level + e.name + "/")
                    if level + 1 < depth:
                        walk(e, level + 1)
                else:
                    lines.append("  " * level + e.name)

        walk(base, 0)
        new_files = [r for r, o in self.originals.items() if o is None and r.startswith(self._rel(base).lstrip("."))]
        if new_files:
            lines.append("(proposed new files: " + ", ".join(new_files) + ")")
        if len(lines) >= MAX_LIST_ENTRIES:
            lines.append(f"... [stopped at {MAX_LIST_ENTRIES} entries; list a subfolder]")
        return "\n".join(lines) or "(empty folder)"

    def read_file(self, path: str, start_line: int | None = None, end_line: int | None = None) -> str:
        p = self._resolve(path)
        content = self._current(p)
        if content is None:
            raise ToolError(f"File '{path}' does not exist.")
        lines = content.split("\n")
        total = len(lines)
        start = max(1, int(start_line or 1))
        end = min(total, int(end_line or total))
        if start > total:
            raise ToolError(f"start_line {start} is past the end of the file ({total} lines).")
        body = "\n".join(lines[start - 1:end])
        header = f"[{self._rel(p)}: lines {start}-{end} of {total}]"
        if self._rel(p) in self.proposals:
            header += " (includes your proposed edits)"
        if len(body) > config.MAX_TOOL_OUTPUT:
            body = body[:config.MAX_TOOL_OUTPUT]
            shown = body.count("\n") + 1
            return (f"{header}\n{body}\n... [truncated after about line {start + shown - 1}; "
                    f"call read_file again with start_line={start + shown - 1}]")
        return f"{header}\n{body}"

    def search_code(self, pattern: str, path: str = ".", file_glob: str | None = None) -> str:
        if not pattern:
            raise ToolError("pattern is required.")
        base = self._resolve(path)
        try:
            rx = re.compile(pattern, re.IGNORECASE)
        except re.error:
            rx = re.compile(re.escape(pattern), re.IGNORECASE)
        files = [base] if base.is_file() else None
        matches: list[str] = []
        if files is None:
            files = []
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
                for name in filenames:
                    fp = Path(dirpath) / name
                    if file_glob and not fp.match(file_glob):
                        continue
                    files.append(fp)
        for fp in files:
            try:
                if fp.stat().st_size > MAX_FILE_BYTES or _is_binary(fp):
                    continue
                text = self._current(fp) or ""
            except (OSError, ToolError):
                continue
            for i, line in enumerate(text.split("\n"), 1):
                if rx.search(line):
                    matches.append(f"{self._rel(fp)}:{i}: {line.strip()[:200]}")
                    if len(matches) >= MAX_SEARCH_MATCHES:
                        matches.append("... [too many matches; narrow the pattern or path]")
                        return "\n".join(matches)
        return "\n".join(matches) or "No matches."

    def edit_file(self, path: str, old_text: str, new_text: str) -> str:
        p = self._resolve(path)
        content = self._current(p)
        if content is None:
            raise ToolError(f"File '{path}' does not exist. Use write_file to create it.")
        old_text = (old_text or "").replace("\r\n", "\n")
        new_text = (new_text or "").replace("\r\n", "\n")
        if not old_text:
            raise ToolError("old_text is empty. Copy the exact lines to replace from read_file.")
        count = content.count(old_text)
        if count == 0:
            raise ToolError("old_text was not found in the file. Call read_file again and copy the "
                            "text exactly, including indentation.")
        if count > 1:
            raise ToolError(f"old_text appears {count} times. Include more surrounding lines so it is unique.")
        diff = self._propose(p, content.replace(old_text, new_text, 1))
        return f"Proposed edit to {self._rel(p)} (the user will review it before it is applied):\n{diff}"

    def write_file(self, path: str, content: str) -> str:
        p = self._resolve(path)
        if p.is_dir():
            raise ToolError(f"'{path}' is a folder.")
        existed = p.exists() or self._rel(p) in self.proposals
        diff = self._propose(p, (content or "").replace("\r\n", "\n"))
        kind = "overwrite of" if existed else "new file"
        return f"Proposed {kind} {self._rel(p)} (the user will review it before it is applied):\n{diff}"

    def run_command(self, command: str) -> str:
        if not command or FORBIDDEN_SHELL_CHARS.search(command):
            raise ToolError("Refused: pipes, redirects, chaining and variables (| & ; < > ` $) are not allowed.")
        try:
            argv = shlex.split(command.replace("\\", "/"))
        except ValueError as e:
            raise ToolError(f"Could not parse command: {e}")
        if not any(argv[:len(prefix)] == prefix for prefix in config.SAFE_COMMANDS):
            allowed = ", ".join(" ".join(c) for c in config.SAFE_COMMANDS)
            raise ToolError(f"Refused: '{command}' is not on the safe list. Allowed: {allowed}")
        if any(a.startswith("--output") or a.startswith("--exec") for a in argv):
            raise ToolError("Refused: options that write files or run programs are not allowed.")
        argv = self._resolve_executable(argv)
        if proposals := list(self.proposals):
            note = ("Note: commands run against the files on disk. Your proposed edits to "
                    f"{', '.join(proposals)} are NOT applied yet.\n")
        else:
            note = ""
        try:
            r = subprocess.run(argv, cwd=self.root, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=config.COMMAND_TIMEOUT)
        except FileNotFoundError:
            raise ToolError(f"Program not found: {argv[0]}")
        except subprocess.TimeoutExpired:
            raise ToolError(f"Command timed out after {config.COMMAND_TIMEOUT} seconds.")
        output = (r.stdout or "") + (("\n" + r.stderr) if r.stderr else "")
        return f"{note}exit code {r.returncode}\n" + truncate_tail(output.strip() or "(no output)")

    def _resolve_executable(self, argv: list[str]) -> list[str]:
        """Use the project's own virtualenv Python when there is one; find .cmd shims on Windows."""
        if argv[0] in ("python", "py", "pytest"):
            for venv in (".venv", "venv", "env"):
                for rel in ("Scripts/python.exe", "bin/python"):
                    candidate = self.root / venv / rel
                    if candidate.exists():
                        if argv[0] == "pytest":
                            return [str(candidate), "-m", "pytest", *argv[1:]]
                        return [str(candidate), *argv[1:]]  # "python ..." or "py ..."
            # No project venv: use the agent server's own Python, which has pytest installed.
            if argv[0] == "pytest":
                return [sys.executable, "-m", "pytest", *argv[1:]]
            return [sys.executable, *argv[1:]]
        found = shutil.which(argv[0])
        return [found, *argv[1:]] if found else argv

    # --- results ------------------------------------------------------------
    def edits(self) -> list[dict]:
        """Proposed changes, with the file's original line endings restored."""
        out = []
        for rel, proposed in self.proposals.items():
            original = self.originals.get(rel)
            if original == proposed:
                continue
            crlf = self.crlf.get(rel, False)
            fix = (lambda s: s.replace("\n", "\r\n")) if crlf else (lambda s: s)
            out.append({
                "path": rel,
                "absolute_path": str(self.root / rel),
                "original": None if original is None else fix(original),
                "proposed": fix(proposed),
            })
        return out


def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required},
    }}


TOOL_SCHEMAS = [
    _fn("list_dir", "List files and folders in the project (paths relative to the project root).",
        {"path": {"type": "string", "description": "Folder to list, default '.'"},
         "depth": {"type": "integer", "description": "How many levels deep, 1-4, default 2"}}, []),
    _fn("read_file", "Read a text file. For big files read a range of lines with start_line/end_line.",
        {"path": {"type": "string"},
         "start_line": {"type": "integer", "description": "First line, 1-based (optional)"},
         "end_line": {"type": "integer", "description": "Last line, inclusive (optional)"}}, ["path"]),
    _fn("search_code", "Search file contents with a regular expression (case-insensitive). Returns file:line: text.",
        {"pattern": {"type": "string"},
         "path": {"type": "string", "description": "Folder or file to search, default '.'"},
         "file_glob": {"type": "string", "description": "Only files matching this, e.g. '*.py'"}}, ["pattern"]),
    _fn("edit_file", "Replace one exact, unique piece of text in an existing file. old_text must be copied "
        "exactly from read_file, including indentation. The edit is proposed to the user, not applied.",
        {"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}},
        ["path", "old_text", "new_text"]),
    _fn("write_file", "Create a new file or replace a whole file. Proposed to the user, not applied. "
        "Prefer edit_file for small changes to existing files.",
        {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    _fn("run_command", "Run a safe command in the project folder, such as tests, linters or git status. "
        "No pipes, redirects or chaining.",
        {"command": {"type": "string", "description": "e.g. 'python -m pytest -q' or 'git status'"}},
        ["command"]),
    _fn("web_search", "Search the internet. Use it for libraries, APIs or errors you are not sure about, "
        "especially anything newer than your training data. Returns titles, URLs and snippets.",
        {"query": {"type": "string"},
         "max_results": {"type": "integer", "description": "1-10, default 6"}}, ["query"]),
    _fn("fetch_url", "Read a web page as plain text (e.g. documentation from a web_search result). "
        "Long pages come in parts: call again with start_char to continue.",
        {"url": {"type": "string"},
         "start_char": {"type": "integer", "description": "Where to continue reading, default 0"}}, ["url"]),
]
