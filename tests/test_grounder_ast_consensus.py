from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from claimproof.ast_verifier import WorkspaceASTVerifier, levenshtein_distance
from claimproof.consensus import ConsensusMatrixBuilder
from claimproof.grounder import CPUGrounder
from claimproof.store import EvidenceStore


def test_grounder_verifies_exact_quote_misquote_numeric_and_phantom_url() -> None:
    with EvidenceStore(":memory:") as store:
        store.upsert_document(
            doc_id="paper-1",
            title="Slopsquatting Study",
            source_uri="https://example.org/slopsquatting-study",
            content=(
                "In our benchmark of coding models, hallucinated package names appeared in "
                "19.7% of generated Python snippets under a 640 MB memory budget. "
                "Local AST checks caught all phantom imports before execution."
            ),
        )
        grounder = CPUGrounder(store)

        exact_res = grounder.verify_text(
            'The paper states "hallucinated package names appeared in 19.7% of generated Python snippets" '
            "at https://example.org/slopsquatting-study."
        )
        assert exact_res["claims"][0]["status"] == "VERIFIED_EXACT"

        misquote_res = grounder.verify_text(
            'The paper states "hallucinated package names appeared in 88.2% of generated Python snippets" '
            "at https://example.org/slopsquatting-study."
        )
        assert misquote_res["claims"][0]["status"] == "MISQUOTED"

        phantom_res = grounder.verify_text(
            "See the fabricated report at https://nonexistent.invalid/fake-report-2099 "
            "and DOI 10.9999/fake.doi.999."
        )
        assert phantom_res["claims"][0]["status"] == "PHANTOM_CITATION"

        unit_mismatch_res = grounder.verify_text(
            "Hallucinated package names appeared in 19.7% of Python snippets under a 640 GB memory budget."
        )
        assert unit_mismatch_res["claims"][0]["status"] in ("MISQUOTED", "UNSUPPORTED", "PARAPHRASE_WEAK")
        assert any(not chk["matched"] for chk in unit_mismatch_res["claims"][0]["numeric_checks"])


def test_ast_verifier_parses_python_ts_go_and_flags_slopsquatting() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "src").mkdir()
        (root / "web").mkdir()
        (root / "cmd").mkdir()

        (root / "pyproject.toml").write_text(
            '[project]\nname = "demo"\ndependencies = ["requests>=2.32.0", "reqeusts>=1.0"]\n',
            encoding="utf-8",
        )
        (root / "package.json").write_text(
            '{"name":"demo","dependencies":{"express":"^4.21.0"}}',
            encoding="utf-8",
        )
        (root / "go.mod").write_text(
            "module example.com/demo\n\ngo 1.22\n\nrequire github.com/gin-gonic/gin v1.10.0\n",
            encoding="utf-8",
        )

        (root / "src" / "app.py").write_text(
            "import json\n"
            "import requests\n"
            "import pydanitc\n"
            "import httpx\n\n"
            "class ClaimEngine:\n"
            "    def score_claim(self, text: str) -> float:\n"
            "        return float(len(text))\n",
            encoding="utf-8",
        )
        (root / "web" / "helper.ts").write_text(
            'import express from "express";\n'
            'import lodahs from "lodahs";\n'
            "export interface ClaimRow { id: string }\n"
            "export function verifyRow(row: ClaimRow): boolean {\n"
            "  return Boolean(row.id);\n"
            "}\n",
            encoding="utf-8",
        )
        (root / "cmd" / "main.go").write_text(
            "package main\n\n"
            'import (\n\t"fmt"\n\t"github.com/gin-gonic/gin"\n)\n\n'
            "type Verifier struct{}\n\n"
            "func (v *Verifier) CheckLine(n int) bool {\n"
            "\tfmt.Println(n)\n"
            "\treturn gin.Mode() != \"\"\n"
            "}\n",
            encoding="utf-8",
        )

        verifier = WorkspaceASTVerifier(root)
        report = verifier.audit(
            text=(
                "Check `ClaimEngine.score_claim` at src/app.py:7, "
                "`verifyRow` at web/helper.ts:4, "
                "`Verifier.CheckLine` at cmd/main.go:10, "
                "`ClaimEngine.phantomMethod` at src/app.py:7, "
                "and src/app.py:999."
            )
        )

        statuses = {(f.file, f.symbol, f.status) for f in report.citation_findings}
        assert ("src/app.py", "ClaimEngine.score_claim", "VERIFIED") in statuses
        assert ("web/helper.ts", "verifyRow", "VERIFIED") in statuses
        assert ("cmd/main.go", "Verifier.CheckLine", "VERIFIED") in statuses
        assert ("src/app.py", "ClaimEngine.phantomMethod", "PHANTOM_SYMBOL") in statuses
        assert any(
            f.file == "src/app.py" and f.line == 999 and f.status == "LINE_OUT_OF_RANGE"
            for f in report.citation_findings
        )

        dep_map = {(d.package, d.ecosystem): d for d in report.dependency_findings}
        assert dep_map[("reqeusts", "python")].status == "SLOPSQUAT_SUSPECT"
        assert dep_map[("reqeusts", "python")].similar_to == "requests"
        assert dep_map[("pydanitc", "python")].status == "SLOPSQUAT_SUSPECT"
        assert dep_map[("pydanitc", "python")].similar_to == "pydantic"
        assert dep_map[("httpx", "python")].status == "UNDECLARED_IMPORT"
        assert dep_map[("lodahs", "node")].status == "SLOPSQUAT_SUSPECT"
        assert dep_map[("lodahs", "node")].similar_to == "lodash"
        assert levenshtein_distance("reqeusts", "requests") == 2


def test_ast_verifier_blocks_path_traversal_symlinks_and_oversized_files() -> None:
    with tempfile.TemporaryDirectory() as outer_tmp:
        outer = Path(outer_tmp)
        workspace = outer / "ws"
        workspace.mkdir()
        outside = outer / "secret_outside.py"
        outside.write_text("def hidden_secret() -> None:\n    pass\n", encoding="utf-8")

        (workspace / "ok.py").write_text("def safe_fn() -> int:\n    return 1\n", encoding="utf-8")
        (workspace / "huge.py").write_text("x = 1\n" * 500, encoding="utf-8")

        verifier = WorkspaceASTVerifier(workspace, max_file_bytes=200)
        escape_finding = verifier.verify_citation(
            "../secret_outside.py", line=1, symbol="hidden_secret"
        )
        assert escape_finding.status == "PATH_ESCAPE"

        audit = verifier.audit()
        assert audit.files_scanned == 1
        assert audit.files_skipped >= 1

        link_path = workspace / "link_outside.py"
        try:
            os.symlink(outside, link_path)
            link_finding = verifier.verify_citation(
                "link_outside.py", line=1, symbol="hidden_secret"
            )
            assert link_finding.status == "SYMLINK_REJECTED"
        except OSError:
            # Non-elevated Windows fallback: create a real NTFS directory junction reparse point
            outside_dir = outer / "outside_dir"
            outside_dir.mkdir()
            (outside_dir / "hidden.py").write_text("def hidden_secret() -> None:\n    pass\n", encoding="utf-8")
            junction_dir = workspace / "linked_dir"
            cmd_exe = shutil.which("cmd")
            assert cmd_exe is not None
            proc = subprocess.run(
                [cmd_exe, "/c", "mklink", "/J", str(junction_dir), str(outside_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, proc.stderr
            j_verifier = WorkspaceASTVerifier(workspace)
            j_finding = j_verifier.verify_citation(
                "linked_dir/hidden.py", line=1, symbol="hidden_secret"
            )
            assert j_finding.status == "SYMLINK_REJECTED"
            j_audit = j_verifier.audit()
            assert j_audit.files_skipped >= 1


def test_consensus_matrix_detects_consensus_grounded_contradiction_and_lone_claims() -> None:
    with EvidenceStore(":memory:") as store:
        store.upsert_document(
            doc_id="spec-doc",
            title="Runtime Memory Spec",
            source_uri="https://example.org/spec",
            content=(
                "SQLite WAL mode keeps local reads responsive. "
                "The target RAM ceiling is 640 MB on CPU hosts."
            ),
        )
        builder = ConsensusMatrixBuilder(store=store)
        result = builder.compare(
            {
                "claude": (
                    "SQLite WAL mode keeps local reads responsive. "
                    "The target RAM ceiling is 640 MB on CPU hosts. "
                    "AST verification parses Python, TypeScript, and Go."
                ),
                "gemini": (
                    "SQLite WAL mode keeps local reads responsive. "
                    "The target RAM ceiling is 640 MB on CPU hosts. "
                    "AST verification parses Python, TypeScript, and Go."
                ),
                "chatgpt": (
                    "The target RAM ceiling is 2048 MB on CPU hosts. "
                    "SQLite WAL mode is disabled by default in local runs."
                ),
                "grok": (
                    "ClaimProof ships an imaginary quantum accelerator backend."
                ),
            }
        )

        categories = {entry["category"] for entry in result["entries"]}
        assert "CONTESTED_CONTRADICTION" in categories
        assert "LONE_UNSUPPORTED" in categories
        assert categories & {"GROUNDED_VERIFIED", "CONSENSUS_SUPPORTED"}
        assert result["summary"]["total_clusters"] == len(result["entries"])

        unrelated = builder.compare(
            {
                "claude": "Python uses AST parsing.",
                "grok": "Python ships CLI tools.",
            }
        )
        assert unrelated["summary"]["total_clusters"] == 2
        assert all(e["category"] == "LONE_UNSUPPORTED" for e in unrelated["entries"])

    with pytest.raises(FileNotFoundError):
        WorkspaceASTVerifier("nonexistent_workspace_dir_for_test")
