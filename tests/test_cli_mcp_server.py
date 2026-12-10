from __future__ import annotations

import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from claimproof.cli import main as cli_main
from claimproof.mcp_server import ClaimProofMCPServer
from claimproof.server import MAX_BODY_BYTES, ClaimProofLiveServer


def _http_request(
    host: str,
    port: int,
    method: str,
    path: str,
    body: dict[str, Any] | bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection(host, port, timeout=10)
    try:
        req_headers = dict(headers or {})
        payload: bytes | None = None
        if isinstance(body, dict):
            payload = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, bytes):
            payload = body
        conn.request(method, path, body=payload, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, raw
    finally:
        conn.close()


def test_cli_ingest_verify_audit_and_consensus_end_to_end(capsys: Any) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        ws = root / "workspace"
        ws.mkdir()
        (ws / "sample.py").write_text("def verify_ok() -> bool:\n    return True\n", encoding="utf-8")
        ev_file = root / "evidence.txt"
        ev_file.write_text('The benchmark confirmed "zero phantom citations" at 100%.', encoding="utf-8")
        db_path = root / "cp.sqlite3"

        rc = cli_main(
            [
                "ingest",
                "--db",
                str(db_path),
                "--file",
                str(ev_file),
                "--uri",
                "https://example.org/bench",
                "--json",
            ]
        )
        assert rc == 0
        ingest_out = json.loads(capsys.readouterr().out)
        assert ingest_out["ingested"] == 1

        rc = cli_main(
            [
                "verify",
                "--db",
                str(db_path),
                "--workspace",
                str(ws),
                "--text",
                'Bench proved "zero phantom citations" at 100% in `verify_ok` at sample.py:1.',
                "--json",
            ]
        )
        assert rc == 0
        verify_out = json.loads(capsys.readouterr().out)
        assert verify_out["claims"][0]["status"] == "VERIFIED_EXACT"

        rc = cli_main(["audit-workspace", "--workspace", str(ws), "--json"])
        assert rc == 0
        audit_out = json.loads(capsys.readouterr().out)
        assert audit_out["files_scanned"] == 1

        bad_rc = cli_main(["audit-workspace", "--workspace", str(root / "missing-ws"), "--json"])
        assert bad_rc != 0
        capsys.readouterr()

        consensus_in = root / "models.json"
        consensus_in.write_text(
            json.dumps(
                {
                    "claude": "WAL mode keeps reads fast at 640 MB.",
                    "gemini": "WAL mode keeps reads fast at 640 MB.",
                    "grok": "WAL mode is disabled at 2048 MB.",
                }
            ),
            encoding="utf-8",
        )
        rc = cli_main(["consensus", "--input", str(consensus_in), "--db", str(db_path), "--json"])
        assert rc == 0
        cons_out = json.loads(capsys.readouterr().out)
        assert cons_out["summary"]["total_clusters"] >= 1


def test_python_module_entrypoint_runs_help_cleanly() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root / "src")
    proc = subprocess.run(
        [sys.executable, "-m", "claimproof", "--help"],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0
    assert "audit-workspace" in proc.stdout


def test_mcp_stdio_server_handles_initialize_list_and_all_tools() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp) / "ws"
        ws.mkdir()
        (ws / "mod.py").write_text("def greet() -> str:\n    return 'hi'\n", encoding="utf-8")

        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "ingest_evidence",
                    "arguments": {
                        "title": "Greeting Doc",
                        "source_uri": "https://example.org/greet",
                        "content": 'Spec defines "greet returns hi" accurately.',
                    },
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "search_evidence", "arguments": {"query": "greet returns"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "verify_claims",
                    "arguments": {
                        "text": 'Spec defines "greet returns hi" in `greet` at mod.py:1.',
                        "workspace": str(ws),
                    },
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "audit_workspace",
                    "arguments": {"workspace": str(ws), "text": "Check `greet` at mod.py:1"},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {
                    "name": "compare_consensus",
                    "arguments": {
                        "responses": {
                            "claude": "Limit is 640 MB.",
                            "gemini": "Limit is 640 MB.",
                        }
                    },
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {"name": "unknown_tool", "arguments": {}},
            },
        ]
        stdin_buf = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
        stdout_buf = io.StringIO()

        with ClaimProofMCPServer(db_path=":memory:", workspace_root=ws) as srv:
            rc = srv.run_stdio(stdin=stdin_buf, stdout=stdout_buf)
        assert rc == 0

        lines = [json.loads(ln) for ln in stdout_buf.getvalue().splitlines() if ln.strip()]
        by_id = {msg["id"]: msg for msg in lines}
        assert set(by_id.keys()) == {1, 2, 3, 4, 5, 6, 7, 8, 9}
        assert by_id[1]["result"]["serverInfo"]["name"] == "claimproof-studio"
        assert len(by_id[3]["result"]["tools"]) == 5
        assert by_id[4]["result"]["isError"] is False
        assert by_id[5]["result"]["structuredContent"]["hits"]
        assert by_id[6]["result"]["structuredContent"]["claims"][0]["status"] == "VERIFIED_EXACT"
        assert by_id[7]["result"]["structuredContent"]["files_scanned"] == 1
        assert by_id[8]["result"]["structuredContent"]["entries"][0]["category"] == "CONSENSUS_SUPPORTED"
        assert by_id[9]["result"]["isError"] is True


def test_live_http_server_routes_meta_injection_fallback_and_413_limit() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        ws = root / "ws"
        ws.mkdir()
        (ws / "ok.py").write_text("def check() -> int:\n    return 42\n", encoding="utf-8")

        # 1. Missing web_dir fallback test
        with ClaimProofLiveServer(
            host="127.0.0.1",
            port=0,
            workspace_root=ws,
            web_dir=root / "missing-web",
        ) as srv:
            status, _, raw = _http_request("127.0.0.1", srv.port, "GET", "/")
            assert status == 200
            assert b'<meta name="claimproof-live" content="1">' in raw

        # 2. Full API + custom web_dir test
        web_dir = root / "web"
        web_dir.mkdir()
        (web_dir / "index.html").write_text(
            "<!doctype html><html><head><title>UI</title></head><body>OK</body></html>",
            encoding="utf-8",
        )

        with ClaimProofLiveServer(
            host="127.0.0.1",
            port=0,
            workspace_root=ws,
            web_dir=web_dir,
        ) as srv:
            status, _, raw = _http_request("127.0.0.1", srv.port, "GET", "/index.html")
            assert status == 200
            assert b'<meta name="claimproof-live" content="1">' in raw

            status, _, raw = _http_request("127.0.0.1", srv.port, "GET", "/api/health")
            assert status == 200
            assert json.loads(raw)["live"] is True

            status, _, raw = _http_request(
                "127.0.0.1",
                srv.port,
                "POST",
                "/api/ingest",
                body={
                    "title": "Live Spec",
                    "source_uri": "https://example.org/live",
                    "content": 'Live doc confirms "check returns 42" cleanly.',
                },
            )
            assert status in (200, 201)

            status, _, raw = _http_request("127.0.0.1", srv.port, "GET", "/api/evidence?q=check")
            assert status == 200
            assert len(json.loads(raw)["hits"]) == 1

            status, _, raw = _http_request(
                "127.0.0.1",
                srv.port,
                "POST",
                "/api/verify",
                body={"text": 'Live doc confirms "check returns 42" in `check` at ok.py:1.'},
            )
            assert status == 200
            assert json.loads(raw)["claims"][0]["status"] == "VERIFIED_EXACT"

            status, _, raw = _http_request(
                "127.0.0.1",
                srv.port,
                "POST",
                "/api/audit-workspace",
                body={"text": "See `check` at ok.py:1"},
            )
            assert status == 200
            assert json.loads(raw)["files_scanned"] == 1

            # Workspace escape attempt rejected with 403
            status, _, _ = _http_request(
                "127.0.0.1",
                srv.port,
                "POST",
                "/api/audit-workspace",
                body={"workspace": str(root)},
            )
            assert status == 403

            status, _, raw = _http_request(
                "127.0.0.1",
                srv.port,
                "POST",
                "/api/consensus",
                body={"responses": {"claude": "Limit is 640 MB.", "grok": "Limit is 2048 MB."}},
            )
            assert status == 200
            assert json.loads(raw)["entries"][0]["category"] == "CONTESTED_CONTRADICTION"

            # Enforce HTTP 413 payload limit (> 2 MB)
            oversized = b"{" + (b" " * (MAX_BODY_BYTES + 128)) + b"}"
            status, _, _ = _http_request(
                "127.0.0.1",
                srv.port,
                "POST",
                "/api/verify",
                body=oversized,
                headers={"Content-Type": "application/json"},
            )
            assert status == 413
