"""Claude Code hook guard validating file:line citations, AST symbols, and slopsquatting."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from claimproof.ast_verifier import WorkspaceASTVerifier
from claimproof.extractor import ClaimExtractor


def _collect_text_fields(payload: dict[str, Any]) -> str:
    chunks: list[str] = []
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict):
        for key in ("content", "new_string", "text", "patch"):
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                chunks.append(val)
    for key in ("last_assistant_message", "text", "message", "tool_response"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            chunks.append(val)
        elif isinstance(val, dict):
            sub_text = val.get("content") or val.get("text")
            if isinstance(sub_text, str) and sub_text.strip():
                chunks.append(sub_text)
    return "\n".join(chunks)


def evaluate_hook_payload(raw_stdin: str, *, event_override: str | None = None) -> dict[str, Any]:
    stripped = (raw_stdin or "").strip()
    if not stripped:
        return {"continue": True}
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        return {"continue": True}
    if not isinstance(payload, dict):
        return {"continue": True}

    cwd_raw = payload.get("cwd")
    workspace = Path(str(cwd_raw)) if cwd_raw else Path.cwd()
    if not workspace.is_dir():
        return {"continue": True}

    text = _collect_text_fields(payload)
    if not text.strip():
        return {"continue": True}

    claims = ClaimExtractor().extract(text)
    has_file_refs = any(c.file_refs for c in claims)
    if not has_file_refs:
        return {"continue": True}

    try:
        verifier = WorkspaceASTVerifier(workspace)
        report = verifier.audit(text=text)
    except (FileNotFoundError, PermissionError, OSError):
        return {"continue": True}

    broken = [f for f in report.citation_findings if f.status != "VERIFIED"]
    slopsquats = [d for d in report.dependency_findings if d.status == "SLOPSQUAT_SUSPECT"]

    warnings: list[str] = []
    for f in broken[:5]:
        warnings.append(f"[{f.status}] {f.detail}")
    for d in slopsquats[:3]:
        warnings.append(f"[{d.status}] {d.detail}")

    if not warnings:
        return {"continue": True}

    event_name = event_override or str(payload.get("hook_event_name") or "PostToolUse")
    summary = "ClaimProof Guard warning: " + "; ".join(warnings)
    result: dict[str, Any] = {
        "continue": True,
        "systemMessage": summary,
    }
    if event_name == "PostToolUse":
        result["hookSpecificOutput"] = {
            "hookEventName": "PostToolUse",
            "additionalContext": summary,
        }
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClaimProof Studio hook guard.")
    parser.add_argument("--event", default=None)
    args = parser.parse_args(list(argv) if argv is not None else None)

    raw_stdin = sys.stdin.read()
    output = evaluate_hook_payload(raw_stdin, event_override=args.event)
    print(json.dumps(output, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
