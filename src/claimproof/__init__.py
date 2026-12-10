"""ClaimProof Studio core package."""

from __future__ import annotations

from claimproof.ast_verifier import WorkspaceASTVerifier, levenshtein_distance
from claimproof.consensus import ConsensusMatrixBuilder
from claimproof.extractor import ClaimExtractor, extract_claims, parse_chat_export
from claimproof.grounder import CPUGrounder
from claimproof.models import (
    ConsensusEntry,
    DependencyFinding,
    EvidenceDocument,
    ExtractedClaim,
    GroundedClaimResult,
    SearchHit,
    SymbolFinding,
    WorkspaceAuditReport,
)
from claimproof.store import EvidenceStore, sanitize_fts5_query

__version__ = "0.1.0"

__all__ = [
    "CPUGrounder",
    "ClaimExtractor",
    "ConsensusEntry",
    "ConsensusMatrixBuilder",
    "DependencyFinding",
    "EvidenceDocument",
    "EvidenceStore",
    "ExtractedClaim",
    "GroundedClaimResult",
    "SearchHit",
    "SymbolFinding",
    "WorkspaceASTVerifier",
    "WorkspaceAuditReport",
    "__version__",
    "extract_claims",
    "levenshtein_distance",
    "parse_chat_export",
    "sanitize_fts5_query",
]
