"""Standard JSON-RPC 2.0 MCP stdio server for ClaimProof Studio."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

from claimproof.ast_verifier import WorkspaceASTVerifier
from claimproof.consensus import ConsensusMatrixBuilder
from claimproof.grounder import CPUGrounder
from claimproof.store import EvidenceStore


def _resolve_allowed_workspace(
    requested: str | None,
    locked_root: Path | None,
) -> Path:
    if locked_root is not None:
        locked_resolved = Path(os.path.realpath(locked_root))
        if not requested:
            return locked_resolved
        cand = Path(requested)
        target = Path(os.path.realpath(cand if cand.is_absolute() else (locked_resolved / cand)))
        if not target.is_relative_to(locked_resolved):
            raise PermissionError(f"Workspace path escapes configured root: {requested}")
        return target
    return Path(requested) if requested else Path.cwd()


class ClaimProofMCPServer:
    """Offline MCP stdio server exposing ClaimProof verification tools."""

    def __init__(
        self,
        db_path: str | Path = ":memory:",
        workspace_root: str | Path | None = None,
    ) -> None:
        self.store = EvidenceStore(db_path)
        self.workspace_root = Path(workspace_root) if workspace_root is not None else None

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> ClaimProofMCPServer:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _tool_definitions(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "verify_claims",
                "description": (
                    "Extract and verify prose, quotes, URLs/DOIs, numeric metrics, and AST file:line "
                    "citations against ingested evidence documents."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Text, Markdown, or JSON export to verify."},
                        "workspace": {"type": "string", "description": "Optional workspace path for file:line AST checks."},
                        "evidence": {
                            "type": "array",
                            "description": "Optional inline evidence docs to ingest before verification.",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "title": {"type": "string"},
                                    "source_uri": {"type": "string"},
                                    "content": {"type": "string"},
                                },
                                "required": ["content"],
                            },
                        },
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "audit_workspace",
                "description": (
                    "Audit Python, TypeScript/JS, and Go files for AST symbol spans, file:line citations, "
                    "undeclared imports, and slopsquatting dependency typos."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "workspace": {"type": "string", "description": "Target workspace directory path."},
                        "text": {"type": "string", "description": "Optional text containing file:line and symbol citations."},
                        "citations": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "file": {"type": "string"},
                                    "line": {"type": "integer"},
                                    "symbol": {"type": "string"},
                                },
                                "required": ["file"],
                            },
                        },
                    },
                },
            },
            {
                "name": "compare_consensus",
                "description": (
                    "Compare Claude, Gemini, ChatGPT, Grok, or custom model responses to detect "
                    "consensus, contradictions, lone unsupported claims, and grounded facts."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "responses": {
                            "description": "Mapping of model name to text, or normalized chat export.",
                        },
                        "workspace": {"type": "string", "description": "Optional workspace path for AST checks."},
                    },
                    "required": ["responses"],
                },
            },
            {
                "name": "ingest_evidence",
                "description": "Store a reference document in the SQLite WAL + FTS5 evidence store.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "content": {"type": "string"},
                        "source_uri": {"type": "string"},
                        "doc_id": {"type": "string"},
                    },
                    "required": ["title", "content"],
                },
            },
            {
                "name": "search_evidence",
                "description": "Search indexed evidence documents using sanitized FTS5 BM25 ranking.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "limit": {"type": "integer", "default": 10},
                    },
                    "required": ["query"],
                },
            },
        ]

    def _call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "ingest_evidence":
            content = str(arguments.get("content") or "")
            title = str(arguments.get("title") or "Untitled Evidence")
            if not content.strip():
                raise ValueError("'content' must be non-empty.")
            doc = self.store.upsert_document(
                title=title,
                content=content,
                source_uri=str(arguments.get("source_uri") or ""),
                doc_id=str(arguments["doc_id"]) if arguments.get("doc_id") else None,
            )
            return {"document": doc.to_dict(), "documents_indexed": self.store.count_documents()}

        if name == "search_evidence":
            query = str(arguments.get("query") or "")
            limit = int(arguments.get("limit") or 10)
            hits = self.store.search(query, limit=limit)
            return {
                "query": query,
                "hits": [h.to_dict() for h in hits],
            }

        if name == "verify_claims":
            text = arguments.get("text")
            if text is None or (isinstance(text, str) and not text.strip()):
                raise ValueError("'text' is required.")
            inline_ev = arguments.get("evidence")
            if isinstance(inline_ev, list):
                for idx, item in enumerate(inline_ev, start=1):
                    if isinstance(item, dict) and str(item.get("content") or "").strip():
                        self.store.upsert_document(
                            title=str(item.get("title") or f"Inline Evidence {idx}"),
                            content=str(item.get("content") or ""),
                            source_uri=str(item.get("source_uri") or ""),
                        )
            ws_arg = arguments.get("workspace")
            verify_ws: Path | None = None
            if ws_arg is not None or self.workspace_root is not None:
                verify_ws = _resolve_allowed_workspace(
                    str(ws_arg) if ws_arg else None,
                    self.workspace_root,
                )
            return CPUGrounder(self.store).verify_text(text, workspace_root=verify_ws)

        if name == "audit_workspace":
            ws_arg = arguments.get("workspace")
            audit_ws = _resolve_allowed_workspace(
                str(ws_arg) if ws_arg else None,
                self.workspace_root,
            )
            verifier = WorkspaceASTVerifier(audit_ws)
            cites = arguments.get("citations")
            text = arguments.get("text")
            report = verifier.audit(
                citations=cites if isinstance(cites, list) else None,
                text=str(text) if text is not None else None,
            )
            return report.to_dict()

        if name == "compare_consensus":
            responses = arguments.get("responses")
            if not responses:
                raise ValueError("'responses' is required.")
            ws_arg = arguments.get("workspace")
            consensus_ws: Path | None = None
            if ws_arg is not None or self.workspace_root is not None:
                consensus_ws = _resolve_allowed_workspace(
                    str(ws_arg) if ws_arg else None,
                    self.workspace_root,
                )
            builder = ConsensusMatrixBuilder(store=self.store, workspace_root=consensus_ws)
            return builder.compare(responses)

        raise KeyError(f"Unknown tool: {name}")

    def handle_request(self, request: dict[str, Any]) -> dict[str, Any] | None:
        req_id = request.get("id")
        method = str(request.get("method") or "")
        params = request.get("params")
        if not isinstance(params, dict):
            params = {}

        # JSON-RPC notifications have no id and expect no reply
        if req_id is None and method.startswith("notifications/"):
            return None

        if method == "initialize":
            proto = str(params.get("protocolVersion") or "2024-11-05")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "claimproof-studio", "version": "0.1.0"},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": self._tool_definitions()},
            }

        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            tool_args = params.get("arguments")
            if not isinstance(tool_args, dict):
                tool_args = {}
            try:
                result = self._call_tool(tool_name, tool_args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}
                        ],
                        "structuredContent": result,
                        "isError": False,
                    },
                }
            except (ValueError, KeyError, PermissionError, FileNotFoundError, OSError) as exc:
                err_payload = {"error": str(exc)}
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(err_payload)}],
                        "structuredContent": err_payload,
                        "isError": True,
                    },
                }

        if req_id is None:
            return None

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def run_stdio(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout

        while True:
            line = in_stream.readline()
            if not line:
                break
            stripped = line.strip()
            if not stripped:
                continue

            # Support optional Content-Length header framing as well as newline JSON-RPC
            if stripped.lower().startswith("content-length:"):
                try:
                    length = int(stripped.split(":", 1)[1].strip())
                except ValueError:
                    continue
                while True:
                    hdr = in_stream.readline()
                    if not hdr or hdr in ("\n", "\r\n"):
                        break
                raw_payload = in_stream.read(length)
            else:
                raw_payload = stripped

            try:
                req = json.loads(raw_payload)
            except json.JSONDecodeError as exc:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                out_stream.write(json.dumps(err_resp, ensure_ascii=False) + "\n")
                out_stream.flush()
                continue

            if not isinstance(req, dict):
                continue
            resp = self.handle_request(req)
            if resp is not None:
                out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out_stream.flush()

        return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClaimProof Studio MCP stdio server.")
    parser.add_argument("--db", default=os.environ.get("CLAIMPROOF_DB", ":memory:"))
    parser.add_argument("--workspace", default=os.environ.get("CLAIMPROOF_WORKSPACE"))
    args = parser.parse_args(list(argv) if argv is not None else None)

    with ClaimProofMCPServer(db_path=args.db, workspace_root=args.workspace) as srv:
        return srv.run_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
