"""Local loopback HTTP API and static UI server for ClaimProof Studio."""

from __future__ import annotations

import json
import mimetypes
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from claimproof.ast_verifier import WorkspaceASTVerifier, _is_symlink_or_reparse
from claimproof.consensus import ConsensusMatrixBuilder
from claimproof.grounder import CPUGrounder
from claimproof.store import EvidenceStore

MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MB hard payload cap
LIVE_META_TAG = '<meta name="claimproof-live" content="1">'

_FALLBACK_HTML = (
    "<!doctype html>"
    '<html lang="en">'
    "<head>"
    '<meta charset="utf-8">'
    f"{LIVE_META_TAG}"
    "<title>ClaimProof Studio (Live API)</title>"
    "</head>"
    "<body>"
    "<h1>ClaimProof Studio Live API</h1>"
    '<p>Local API active at <code>/api/health</code>. Static UI folder <code>web/</code> not present.</p>'
    "</body>"
    "</html>"
)


def _inject_live_meta(html_text: str) -> str:
    if LIVE_META_TAG in html_text:
        return html_text
    if "</head>" in html_text:
        return html_text.replace("</head>", f"  {LIVE_META_TAG}\n</head>", 1)
    if "<head>" in html_text:
        return html_text.replace("<head>", f"<head>\n  {LIVE_META_TAG}", 1)
    return f"{LIVE_META_TAG}\n{html_text}"


class _PayloadTooLargeError(Exception):
    pass


class _BadJSONError(Exception):
    pass


class _ClaimProofHTTPD(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        store: EvidenceStore,
        workspace_root: Path | None,
        web_dir: Path | None,
    ) -> None:
        self.store = store
        self.workspace_root = workspace_root
        self.web_dir = web_dir
        super().__init__(server_address, _ClaimProofHandler)


class _ClaimProofHandler(BaseHTTPRequestHandler):
    server: _ClaimProofHTTPD

    def log_message(self, format: str, *args: object) -> None:
        return None

    def _send_bytes(
        self,
        status: int,
        payload: bytes,
        content_type: str,
        *,
        cors: bool = False,
        close_conn: bool = False,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if close_conn:
            self.send_header("Connection", "close")
            self.close_connection = True
        if cors:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(payload)
        self.wfile.flush()

    def _send_json(
        self,
        status: int,
        data: dict[str, Any],
        *,
        close_conn: bool = False,
    ) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(
            status,
            raw,
            "application/json; charset=utf-8",
            cors=True,
            close_conn=close_conn,
        )

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is not None:
            try:
                content_len = int(raw_len)
            except ValueError as exc:
                raise _BadJSONError("Invalid Content-Length header") from exc
            if content_len < 0:
                raise _BadJSONError("Negative Content-Length header")
            if content_len > MAX_BODY_BYTES:
                # Drain moderate excess payloads so TCP client receives 413 cleanly instead of RST
                if content_len <= MAX_BODY_BYTES * 4:
                    remaining = content_len
                    while remaining > 0:
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                raise _PayloadTooLargeError(f"Request body exceeds {MAX_BODY_BYTES} bytes.")
            body = self.rfile.read(content_len)
        else:
            body = self.rfile.read(MAX_BODY_BYTES + 1)
            if len(body) > MAX_BODY_BYTES:
                raise _PayloadTooLargeError(f"Request body exceeds {MAX_BODY_BYTES} bytes.")

        if not body:
            return {}
        try:
            parsed = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _BadJSONError(f"Malformed JSON body: {exc}") from exc
        if not isinstance(parsed, dict):
            raise _BadJSONError("JSON payload must be an object.")
        return parsed

    def _resolve_workspace(self, requested: str | None) -> Path | None:
        locked = self.server.workspace_root
        if locked is not None:
            locked_res = Path(os.path.realpath(locked))
            if not requested:
                return locked_res
            cand = Path(requested)
            target = Path(os.path.realpath(cand if cand.is_absolute() else (locked_res / cand)))
            if not target.is_relative_to(locked_res):
                raise PermissionError(f"Workspace path escapes configured root: {requested}")
            return target
        if requested:
            return Path(requested)
        return None

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send_bytes(204, b"", "text/plain; charset=utf-8", cors=True)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "version": "0.1.0",
                    "live": True,
                    "workspace": str(self.server.workspace_root) if self.server.workspace_root else None,
                    "documents_indexed": self.server.store.count_documents(),
                },
            )
            return

        if path == "/api/evidence":
            query = (qs.get("q") or [""])[0].strip()
            try:
                limit = int((qs.get("limit") or ["25"])[0])
            except ValueError:
                limit = 25
            if query:
                hits = self.server.store.search(query, limit=limit)
                self._send_json(
                    200,
                    {"query": query, "hits": [h.to_dict() for h in hits]},
                )
            else:
                docs = self.server.store.list_documents(limit=limit)
                self._send_json(
                    200,
                    {"query": "", "documents": [d.to_dict() for d in docs]},
                )
            return

        if path.startswith("/api/"):
            self._send_json(404, {"error": f"Unknown API endpoint: {path}"})
            return

        self._serve_static(path)

    def _serve_static(self, req_path: str) -> None:
        web_dir = self.server.web_dir
        rel = "index.html" if req_path in {"", "/"} else req_path.lstrip("/")
        if web_dir is None or not web_dir.is_dir():
            if rel == "index.html":
                self._send_bytes(200, _FALLBACK_HTML.encode("utf-8"), "text/html; charset=utf-8")
            else:
                self._send_json(404, {"error": "Static asset not found"})
            return

        web_resolved = Path(os.path.realpath(web_dir))
        candidate = web_resolved / rel
        if _is_symlink_or_reparse(candidate):
            self._send_json(403, {"error": "Symlink access rejected"})
            return
        real_target = Path(os.path.realpath(candidate))
        if not real_target.is_relative_to(web_resolved):
            self._send_json(403, {"error": "Path traversal rejected"})
            return

        if not real_target.is_file():
            if rel == "index.html":
                self._send_bytes(200, _FALLBACK_HTML.encode("utf-8"), "text/html; charset=utf-8")
            else:
                self._send_json(404, {"error": f"Asset not found: {rel}"})
            return

        if real_target.suffix.lower() in {".html", ".htm"}:
            html = real_target.read_text(encoding="utf-8", errors="replace")
            if real_target.name == "index.html":
                html = _inject_live_meta(html)
            self._send_bytes(200, html.encode("utf-8"), "text/html; charset=utf-8")
            return

        mime, _ = mimetypes.guess_type(str(real_target))
        if real_target.suffix.lower() in {".js", ".mjs"}:
            mime = "application/javascript; charset=utf-8"
        elif real_target.suffix.lower() == ".css":
            mime = "text/css; charset=utf-8"
        self._send_bytes(200, real_target.read_bytes(), mime or "application/octet-stream")

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            payload = self._read_json_body()
        except _PayloadTooLargeError as exc:
            self._send_json(413, {"error": str(exc)}, close_conn=True)
            return
        except _BadJSONError as exc:
            self._send_json(400, {"error": str(exc)})
            return

        try:
            if path == "/api/ingest":
                content = str(payload.get("content") or "")
                if not content.strip():
                    self._send_json(400, {"error": "'content' is required."})
                    return
                doc = self.server.store.upsert_document(
                    title=str(payload.get("title") or "Untitled Evidence"),
                    content=content,
                    source_uri=str(payload.get("source_uri") or ""),
                    doc_id=str(payload["doc_id"]) if payload.get("doc_id") else None,
                    metadata=payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None,
                )
                self._send_json(
                    201,
                    {"document": doc.to_dict(), "documents_indexed": self.server.store.count_documents()},
                )
                return

            if path == "/api/verify":
                text = payload.get("text")
                if text is None or (isinstance(text, str) and not text.strip()):
                    self._send_json(400, {"error": "'text' is required."})
                    return
                inline_ev = payload.get("evidence")
                if isinstance(inline_ev, list):
                    for idx, item in enumerate(inline_ev, start=1):
                        if isinstance(item, dict) and str(item.get("content") or "").strip():
                            self.server.store.upsert_document(
                                title=str(item.get("title") or f"Inline Evidence {idx}"),
                                content=str(item.get("content") or ""),
                                source_uri=str(item.get("source_uri") or ""),
                            )
                ws_req = payload.get("workspace")
                ws_path = self._resolve_workspace(str(ws_req) if ws_req else None)
                result = CPUGrounder(self.server.store).verify_text(text, workspace_root=ws_path)
                self._send_json(200, result)
                return

            if path == "/api/audit-workspace":
                ws_req = payload.get("workspace")
                ws_path = self._resolve_workspace(str(ws_req) if ws_req else None)
                if ws_path is None:
                    ws_path = Path.cwd()
                verifier = WorkspaceASTVerifier(ws_path)
                cites = payload.get("citations")
                text = payload.get("text")
                report = verifier.audit(
                    citations=cites if isinstance(cites, list) else None,
                    text=str(text) if text is not None else None,
                )
                self._send_json(200, report.to_dict())
                return

            if path == "/api/consensus":
                responses = payload.get("responses")
                if not responses:
                    self._send_json(400, {"error": "'responses' is required."})
                    return
                ws_req = payload.get("workspace")
                ws_path = self._resolve_workspace(str(ws_req) if ws_req else None)
                builder = ConsensusMatrixBuilder(store=self.server.store, workspace_root=ws_path)
                self._send_json(200, builder.compare(responses))
                return

            self._send_json(404, {"error": f"Unknown API endpoint: {path}"})
        except PermissionError as exc:
            self._send_json(403, {"error": str(exc)})
        except (FileNotFoundError, ValueError) as exc:
            self._send_json(400, {"error": str(exc)})


class ClaimProofLiveServer:
    """Context-managed loopback HTTP server for ClaimProof Studio."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        db_path: str | Path = ":memory:",
        workspace_root: str | Path | None = None,
        web_dir: str | Path | None = None,
    ) -> None:
        self.host = host
        self.requested_port = int(port)
        self.db_path = db_path
        self.workspace_root = Path(workspace_root) if workspace_root is not None else None
        if web_dir is not None:
            self.web_dir: Path | None = Path(web_dir)
        else:
            default_web = Path(__file__).resolve().parent.parent.parent / "web"
            self.web_dir = default_web if default_web.is_dir() else None
        self.store: EvidenceStore | None = None
        self._httpd: _ClaimProofHTTPD | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0
        self.base_url: str = ""

    def start(self) -> ClaimProofLiveServer:
        if self._httpd is not None:
            return self
        self.store = EvidenceStore(self.db_path)
        self._httpd = _ClaimProofHTTPD(
            (self.host, self.requested_port),
            store=self.store,
            workspace_root=self.workspace_root,
            web_dir=self.web_dir,
        )
        self.port = int(self._httpd.server_address[1])
        self.base_url = f"http://{self.host}:{self.port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        if self.store is not None:
            self.store.close()
            self.store = None

    def __enter__(self) -> ClaimProofLiveServer:
        return self.start()

    def __exit__(self, *args: object) -> None:
        self.stop()
