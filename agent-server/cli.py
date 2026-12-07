"""The same agent in a terminal. Usage: python cli.py <project folder>

Commands: /new starts a fresh conversation, /quit exits."""
from __future__ import annotations

import argparse
import difflib
import os
import sys
from pathlib import Path

import config
from agent import Agent, ModelError
from tools import Workspace

if os.name == "nt":
    os.system("")  # turn on ANSI colours in the Windows console

RED, GREEN, CYAN, DIM, BOLD, RESET = "\033[31m", "\033[32m", "\033[36m", "\033[2m", "\033[1m", "\033[0m"


def print_diff(edit: dict) -> None:
    before = (edit["original"] or "").replace("\r\n", "\n").splitlines(keepends=True)
    after = edit["proposed"].replace("\r\n", "\n").splitlines(keepends=True)
    label = "new file" if edit["original"] is None else "edit"
    print(f"\n{BOLD}--- {label}: {edit['path']}{RESET}")
    for line in difflib.unified_diff(before, after, fromfile=f"a/{edit['path']}", tofile=f"b/{edit['path']}"):
        line = line.rstrip("\n")
        if line.startswith("+") and not line.startswith("+++"):
            print(f"{GREEN}{line}{RESET}")
        elif line.startswith("-") and not line.startswith("---"):
            print(f"{RED}{line}{RESET}")
        elif line.startswith("@@"):
            print(f"{CYAN}{line}{RESET}")
        else:
            print(line)


def apply_edit(edit: dict) -> None:
    path = Path(edit["absolute_path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        f.write(edit["proposed"])


def on_event(kind: str, data: dict) -> None:
    if kind == "thinking":
        print(f"{DIM}  ... step {data['step']}{RESET}", flush=True)
    elif kind == "tool":
        print(f"{DIM}  > {data['summary']}{RESET}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Local coding agent (terminal)")
    parser.add_argument("project", help="project folder the agent may read")
    args = parser.parse_args()
    root = Path(args.project).resolve()
    if not root.is_dir():
        sys.exit(f"Not a folder: {root}")

    print(f"{BOLD}Hearth agent{RESET}  project: {root}  model: {config.MODEL}")
    print(f"{DIM}Type a task. /new = fresh conversation, /quit = exit.{RESET}")
    history: list[dict] = []
    while True:
        try:
            task = input(f"\n{BOLD}you>{RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not task:
            continue
        if task in ("/quit", "/exit"):
            return
        if task == "/new":
            history.clear()
            print("Started a new conversation.")
            continue

        agent = Agent(Workspace(root), on_event=on_event)
        try:
            result = agent.run(task, history=history)
        except ModelError as e:
            print(f"{RED}{e}{RESET}")
            continue
        except KeyboardInterrupt:
            print(f"\n{RED}Interrupted.{RESET}")
            continue

        print(f"\n{BOLD}agent>{RESET} {result['answer']}")
        for edit in result["edits"]:
            print_diff(edit)
            choice = input(f"{BOLD}Apply this change? [y/N]{RESET} ").strip().lower()
            if choice == "y":
                apply_edit(edit)
                print(f"{GREEN}Applied {edit['path']}{RESET}")
            else:
                print("Rejected.")
        history += [{"role": "user", "content": task}, {"role": "assistant", "content": result["answer"]}]
        del history[:-config.MAX_HISTORY_MESSAGES]


if __name__ == "__main__":
    main()
