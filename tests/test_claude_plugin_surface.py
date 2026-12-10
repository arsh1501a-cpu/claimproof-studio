from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_claude_plugin_manifests_commands_and_skills_exist_and_are_clean() -> None:
    plugin_json = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert plugin_json["name"] == "claimproof-studio"
    assert plugin_json["version"]
    assert plugin_json["description"]

    mcp_json = json.loads((REPO_ROOT / ".mcp.json").read_text(encoding="utf-8"))
    server_cfg = mcp_json["mcpServers"]["claimproof"]
    assert server_cfg["command"] == "node"
    assert "${CLAUDE_PLUGIN_ROOT}/scripts/mcp_stdio.mjs" in server_cfg["args"]

    hooks_json = json.loads((REPO_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert "PostToolUse" in hooks_json["hooks"]
    assert "Stop" in hooks_json["hooks"]
    serialized_hooks = json.dumps(hooks_json)
    assert "${CLAUDE_PLUGIN_ROOT}/hooks/run_hook.mjs" in serialized_hooks

    for rel in (
        "commands/verify-claims.md",
        "commands/audit-workspace.md",
        "commands/consensus-diff.md",
        "skills/claimproof-verifier/SKILL.md",
        "SKILL.md",
    ):
        content = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert content.startswith("---")
        assert len(content.strip()) > 80

    # Verify JS launchers avoid child_process.exec / dynamic code eval
    for mjs_rel in ("scripts/mcp_stdio.mjs", "hooks/run_hook.mjs"):
        src = (REPO_ROOT / mjs_rel).read_text(encoding="utf-8")
        assert "child_process.exec(" not in src
        assert "shell: false" in src


def test_node_mcp_stdio_launcher_handles_initialize_list_and_call() -> None:
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js executable not found in PATH.")

    env = dict(os.environ)
    env["CLAUDE_PLUGIN_ROOT"] = str(REPO_ROOT)
    env.pop("PYTHONPATH", None)

    payload = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "compare_consensus",
                        "arguments": {
                            "responses": {
                                "claude": "Timeout is 30 s.",
                                "grok": "Timeout is 90 s.",
                            }
                        },
                    },
                }
            ),
        ]
    ) + "\n"

    proc = subprocess.run(
        [node_exe, str(REPO_ROOT / "scripts" / "mcp_stdio.mjs")],
        cwd=REPO_ROOT,
        env=env,
        input=payload,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert [r["id"] for r in responses] == [1, 2, 3]
    assert len(responses[1]["result"]["tools"]) == 5
    assert responses[2]["result"]["structuredContent"]["entries"][0]["category"] == "CONTESTED_CONTRADICTION"


def test_node_hook_launcher_checks_citations_and_handles_empty_stdin() -> None:
    node_exe = shutil.which("node")
    if not node_exe:
        pytest.skip("Node.js executable not found in PATH.")

    env = dict(os.environ)
    env["CLAUDE_PLUGIN_ROOT"] = str(REPO_ROOT)
    env.pop("PYTHONPATH", None)

    # 1. Empty stdin must succeed gracefully
    empty_proc = subprocess.run(
        [node_exe, str(REPO_ROOT / "hooks" / "run_hook.mjs")],
        cwd=REPO_ROOT,
        env=env,
        input="",
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert empty_proc.returncode == 0, empty_proc.stderr
    assert json.loads(empty_proc.stdout)["continue"] is True

    # 2. PostToolUse with broken file:line citation warns cleanly
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp)
        (ws / "real.py").write_text("def ok() -> int:\n    return 1\n", encoding="utf-8")
        hook_input = json.dumps(
            {
                "hook_event_name": "PostToolUse",
                "cwd": str(ws),
                "tool_name": "Write",
                "tool_input": {
                    "file_path": str(ws / "notes.md"),
                    "content": "See `missing_fn` at missing_file.py:42 and real.py:1.",
                },
            }
        )
        warn_proc = subprocess.run(
            [node_exe, str(REPO_ROOT / "hooks" / "run_hook.mjs")],
            cwd=ws,
            env=env,
            input=hook_input,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert warn_proc.returncode == 0, warn_proc.stderr
        parsed = json.loads(warn_proc.stdout)
        assert parsed["continue"] is True
        assert "ClaimProof" in parsed.get("systemMessage", "")
