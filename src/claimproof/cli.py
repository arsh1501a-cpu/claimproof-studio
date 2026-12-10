"""CLI entrypoint for ClaimProof Studio."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from claimproof.ast_verifier import WorkspaceASTVerifier
from claimproof.consensus import ConsensusMatrixBuilder
from claimproof.grounder import CPUGrounder
from claimproof.mcp_server import ClaimProofMCPServer
from claimproof.server import ClaimProofLiveServer
from claimproof.store import EvidenceStore


def _print_output(payload: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _load_text_arg(text: str | None, file_path: str | None) -> str:
    if text is not None:
        return text
    if file_path == "-":
        return sys.stdin.read()
    if file_path is not None:
        p = Path(file_path)
        if not p.is_file():
            raise FileNotFoundError(f"Input file not found: {file_path}")
        return p.read_text(encoding="utf-8", errors="replace")
    raise ValueError("Provide --text or --file.")


def _ingest_path(store: EvidenceStore, target: Path, uri: str | None = None) -> int:
    if target.is_file():
        content = target.read_text(encoding="utf-8", errors="replace")
        store.upsert_document(
            title=target.name,
            content=content,
            source_uri=uri or target.name,
        )
        return 1
    if target.is_dir():
        count = 0
        for p in sorted(target.rglob("*")):
            if p.is_file() and p.suffix.lower() in {".md", ".txt", ".json", ".rst", ".py", ".ts", ".go"}:
                rel = p.relative_to(target).as_posix()
                store.upsert_document(
                    title=p.name,
                    content=p.read_text(encoding="utf-8", errors="replace"),
                    source_uri=uri or rel,
                )
                count += 1
        return count
    raise FileNotFoundError(f"Evidence path not found: {target}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="claimproof",
        description="ClaimProof Studio — AI citation, AST symbol, slopsquatting, and consensus verifier.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ingest = sub.add_parser("ingest", help="Ingest reference documents into SQLite FTS5 store.")
    p_ingest.add_argument("--db", default=".claimproof.db")
    p_ingest.add_argument("--file", default=None)
    p_ingest.add_argument("--dir", default=None)
    p_ingest.add_argument("--text", default=None)
    p_ingest.add_argument("--title", default="Reference Document")
    p_ingest.add_argument("--uri", default="")
    p_ingest.add_argument("--json", action="store_true", dest="as_json")

    p_search = sub.add_parser("search", help="Search indexed evidence store via BM25.")
    p_search.add_argument("--db", default=".claimproof.db")
    p_search.add_argument("--query", required=True)
    p_search.add_argument("--limit", type=int, default=10)
    p_search.add_argument("--json", action="store_true", dest="as_json")

    p_verify = sub.add_parser("verify", help="Verify claims, quotes, URLs/DOIs, numbers, and file:line refs.")
    p_verify.add_argument("--db", default=":memory:")
    p_verify.add_argument("--text", default=None)
    p_verify.add_argument("--file", default=None)
    p_verify.add_argument("--evidence", default=None, help="Optional reference file or directory to ingest.")
    p_verify.add_argument("--workspace", default=None)
    p_verify.add_argument("--strict", action="store_true")
    p_verify.add_argument("--json", action="store_true", dest="as_json")

    p_audit = sub.add_parser("audit-workspace", help="Audit workspace AST symbols and dependency manifests.")
    p_audit.add_argument("--workspace", default=".")
    p_audit.add_argument("--text", default=None)
    p_audit.add_argument("--claims-file", default=None)
    p_audit.add_argument("--cite", action="append", default=[])
    p_audit.add_argument("--strict", action="store_true")
    p_audit.add_argument("--json", action="store_true", dest="as_json")

    p_cons = sub.add_parser("consensus", help="Build cross-model consensus and contradiction matrix.")
    p_cons.add_argument("--input", required=True, help="Path to JSON map/chat export or '-' for stdin.")
    p_cons.add_argument("--db", default=":memory:")
    p_cons.add_argument("--workspace", default=None)
    p_cons.add_argument("--json", action="store_true", dest="as_json")

    p_serve = sub.add_parser("serve", help="Run local HTTP workbench server.")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--db", default=":memory:")
    p_serve.add_argument("--workspace", default=None)
    p_serve.add_argument("--web-dir", default=None)

    p_mcp = sub.add_parser("mcp", help="Run standard MCP stdio JSON-RPC server.")
    p_mcp.add_argument("--db", default=":memory:")
    p_mcp.add_argument("--workspace", default=None)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        if args.command == "ingest":
            with EvidenceStore(args.db) as store:
                ingested = 0
                if args.file:
                    ingested += _ingest_path(store, Path(args.file), uri=args.uri or None)
                if args.dir:
                    ingested += _ingest_path(store, Path(args.dir), uri=args.uri or None)
                if args.text is not None:
                    store.upsert_document(
                        title=args.title,
                        content=args.text,
                        source_uri=args.uri,
                    )
                    ingested += 1
                if ingested == 0:
                    raise ValueError("Provide --file, --dir, or --text.")
                _print_output(
                    {"ingested": ingested, "documents_indexed": store.count_documents()},
                    as_json=args.as_json,
                )
            return 0

        if args.command == "search":
            with EvidenceStore(args.db) as store:
                hits = store.search(args.query, limit=args.limit)
                _print_output(
                    {"query": args.query, "hits": [h.to_dict() for h in hits]},
                    as_json=args.as_json,
                )
            return 0

        if args.command == "verify":
            raw_text = _load_text_arg(args.text, args.file)
            with EvidenceStore(args.db) as store:
                if args.evidence:
                    _ingest_path(store, Path(args.evidence))
                result = CPUGrounder(store).verify_text(raw_text, workspace_root=args.workspace)
            _print_output(result, as_json=args.as_json)
            if args.strict:
                summary = result["summary"]
                if (
                    summary.get("misquoted", 0)
                    + summary.get("phantom_citation", 0)
                    + summary.get("unsupported", 0)
                ) > 0:
                    return 1
            return 0

        if args.command == "audit-workspace":
            verifier = WorkspaceASTVerifier(args.workspace)
            citations: list[dict[str, Any]] = []
            for raw_cite in args.cite:
                if ":" in raw_cite:
                    fpath, raw_ln = raw_cite.rsplit(":", 1)
                    citations.append({"file": fpath, "line": int(raw_ln)})
                else:
                    citations.append({"file": raw_cite})
            text = args.text
            if text is None and args.claims_file:
                text = _load_text_arg(None, args.claims_file)
            report = verifier.audit(citations=citations or None, text=text)
            payload = report.to_dict()
            _print_output(payload, as_json=args.as_json)
            if args.strict and (
                payload["summary"].get("broken_citations", 0) > 0
                or payload["summary"].get("slopsquat_suspects", 0) > 0
            ):
                return 1
            return 0

        if args.command == "consensus":
            raw_input = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
            parsed = json.loads(raw_input)
            with EvidenceStore(args.db) as store:
                builder = ConsensusMatrixBuilder(store=store, workspace_root=args.workspace)
                result = builder.compare(parsed)
            _print_output(result, as_json=args.as_json)
            return 0

        if args.command == "serve":
            with ClaimProofLiveServer(
                host=args.host,
                port=args.port,
                db_path=args.db,
                workspace_root=args.workspace,
                web_dir=args.web_dir,
            ) as srv:
                print(f"ClaimProof Studio listening on {srv.base_url}", flush=True)
                try:
                    while True:
                        time.sleep(0.5)
                except KeyboardInterrupt:
                    pass
            return 0

        if args.command == "mcp":
            with ClaimProofMCPServer(db_path=args.db, workspace_root=args.workspace) as srv:
                return srv.run_stdio()

    except (FileNotFoundError, PermissionError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
