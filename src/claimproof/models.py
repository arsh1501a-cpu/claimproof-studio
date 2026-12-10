"""Typed data models for ClaimProof Studio."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class ExtractedClaim:
    claim_id: str
    text: str
    kind: str
    quotes: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    dois: list[str] = field(default_factory=list)
    numeric_mentions: list[dict[str, Any]] = field(default_factory=list)
    file_refs: list[dict[str, Any]] = field(default_factory=list)
    symbol_refs: list[str] = field(default_factory=list)
    source_model: str | None = None
    line_number: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class EvidenceDocument:
    doc_id: str
    title: str
    source_uri: str
    content: str
    sha256: str
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SearchHit:
    document: EvidenceDocument
    bm25_score: float
    snippet: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "document": self.document.to_dict(),
            "bm25_score": self.bm25_score,
            "snippet": self.snippet,
        }


@dataclass(slots=True)
class GroundedClaimResult:
    claim_id: str
    claim_text: str
    kind: str
    status: str
    confidence: float
    bm25_score: float
    cosine_score: float
    matched_doc_id: str | None = None
    matched_source_uri: str | None = None
    matched_snippet: str | None = None
    quote_match: dict[str, Any] | None = None
    numeric_checks: list[dict[str, Any]] = field(default_factory=list)
    citation_checks: list[dict[str, Any]] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    source_model: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SymbolFinding:
    file: str
    line: int | None
    symbol: str | None
    status: str
    detail: str
    candidates: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DependencyFinding:
    package: str
    ecosystem: str
    file: str
    line: int
    status: str
    detail: str
    similar_to: str | None = None
    edit_distance: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class WorkspaceAuditReport:
    workspace_root: str
    files_scanned: int
    files_skipped: int
    symbols_indexed: int
    language_counts: dict[str, int] = field(default_factory=dict)
    citation_findings: list[SymbolFinding] = field(default_factory=list)
    dependency_findings: list[DependencyFinding] = field(default_factory=list)
    security_warnings: list[str] = field(default_factory=list)
    summary: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace_root": self.workspace_root,
            "files_scanned": self.files_scanned,
            "files_skipped": self.files_skipped,
            "symbols_indexed": self.symbols_indexed,
            "language_counts": dict(self.language_counts),
            "citation_findings": [f.to_dict() for f in self.citation_findings],
            "dependency_findings": [d.to_dict() for d in self.dependency_findings],
            "security_warnings": list(self.security_warnings),
            "summary": dict(self.summary),
        }


@dataclass(slots=True)
class ConsensusEntry:
    cluster_id: str
    topic: str
    category: str
    models_supporting: list[str] = field(default_factory=list)
    models_contradicting: list[str] = field(default_factory=list)
    claims_by_model: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    conflict_reasons: list[str] = field(default_factory=list)
    grounded_status: str | None = None
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
