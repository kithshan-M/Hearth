"""Tests against a scripted mock model: no real model needed."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import Agent  # noqa: E402
from tools import Workspace  # noqa: E402


@pytest.fixture
def project(tmp_path):
    (tmp_path / "calc.py").write_bytes(b"def add(a, b):\n    return a - b\n")  # bytes: exact "\n" endings
    (tmp_path / "crlf.py").write_bytes(b"x = 1\r\ny = 2\r\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "util.py").write_text("HELLO = 'world'\n", encoding="utf-8")
    return tmp_path


def call(name, **args):
    return {"function": {"name": name, "arguments": json.dumps(args)}}


def scripted(*steps):
    """A fake model that replies with each step in turn. A step is a list of tool calls or a final string."""
    replies = iter(steps)
    seen = []

    def model(messages, tools):
        seen.append(list(messages))  # snapshot: the loop keeps appending to the same list
        step = next(replies)
        if isinstance(step, str):
            return {"role": "assistant", "content": step}
        return {"role": "assistant", "content": "", "tool_calls": step}

    model.seen = seen
    return model


def test_edit_is_a_proposal_and_file_is_untouched(project):
    model = scripted(
        [call("read_file", path="calc.py")],
        [call("edit_file", path="calc.py", old_text="return a - b", new_text="return a + b")],
        "<think>done</think>Fixed add().",
    )
    result = Agent(Workspace(project), model).run("fix add")
    assert result["answer"] == "Fixed add()."
    assert (project / "calc.py").read_bytes() == b"def add(a, b):\n    return a - b\n"
    [edit] = result["edits"]
    assert edit["path"] == "calc.py"
    assert edit["proposed"] == "def add(a, b):\n    return a + b\n"
    assert len(result["log"]) == 2


def test_read_after_edit_sees_proposal(project):
    ws = Workspace(project)
    ws.edit_file("calc.py", "a - b", "a + b")
    assert "a + b" in ws.read_file("calc.py")
    assert "your proposed edits" in ws.read_file("calc.py")


def test_crlf_files_keep_their_line_endings(project):
    ws = Workspace(project)
    ws.edit_file("crlf.py", "y = 2", "y = 3")
    [edit] = ws.edits()
    assert edit["proposed"] == "x = 1\r\ny = 3\r\n"


def test_path_outside_project_is_blocked(project):
    model = scripted([call("read_file", path="../../etc/passwd")], "ok")
    result = Agent(Workspace(project), model).run("read it")
    tool_msg = model.seen[1][-1]
    assert tool_msg["role"] == "tool" and "outside the project" in tool_msg["content"]
    assert result["edits"] == []


@pytest.mark.parametrize("cmd", ["rm -rf /", "git status; rm -rf /", "pytest | tee x", "git diff --output=x",
                                 "del /s /q C:/", "python evil.py"])
def test_unsafe_commands_are_refused(project, cmd):
    out = Agent(Workspace(project), scripted([call("run_command", command=cmd)], "ok"))
    out.run("x")
    assert "Refused" in out.model_call.seen[1][-1]["content"]


def test_safe_command_runs(project):
    out = Workspace(project).run_command("git status")
    assert out.startswith("exit code")


def test_edit_errors_go_back_to_model(project):
    ws = Workspace(project)
    model = scripted([call("edit_file", path="calc.py", old_text="nope", new_text="x")], "gave up")
    Agent(ws, model).run("x")
    assert "was not found" in model.seen[1][-1]["content"]


def test_bad_tool_calls_stop_after_five(project):
    bad = [{"function": {"name": "read_file", "arguments": "{not json"}}]
    model = scripted(*([bad] * 6))
    result = Agent(Workspace(project), model).run("x")
    assert result["answer"].startswith("Stopped: invalid tool calls")


def test_unknown_tool_and_wrong_args_are_reported(project):
    model = scripted([call("delete_everything"), call("read_file", file="calc.py")], "ok")
    Agent(Workspace(project), model).run("x")
    msgs = model.seen[1]
    assert "unknown tool" in msgs[-2]["content"]
    assert "wrong arguments" in msgs[-1]["content"]


def test_search_and_list(project):
    ws = Workspace(project)
    assert "sub/util.py:1:" in ws.search_code("hello")
    listing = ws.list_dir()
    assert "sub/" in listing and "calc.py" in listing


def test_write_file_new(project):
    ws = Workspace(project)
    ws.write_file("new/thing.py", "print(1)\n")
    assert not (project / "new").exists()
    [edit] = ws.edits()
    assert edit["original"] is None and edit["path"] == "new/thing.py"


def test_read_line_range(project):
    out = Workspace(project).read_file("calc.py", start_line=2, end_line=2)
    assert "lines 2-2 of 3" in out and "return a - b" in out and "def add" not in out


def test_every_schema_has_a_tool(project):
    from tools import TOOL_SCHEMAS
    agent = Agent(Workspace(project), scripted("ok"))
    names = {s["function"]["name"] for s in TOOL_SCHEMAS}
    assert names == set(agent.tools) and len(agent.schemas) == 8


def test_context_is_included_in_task(project):
    model = scripted("ok")
    Agent(Workspace(project), model).run("fix it", context={"open_file": "calc.py", "diagnostics": ["E1 bad"]})
    user = model.seen[0][-1]["content"]
    assert "Open file: calc.py" in user and "- E1 bad" in user and user.endswith("Task: fix it")
