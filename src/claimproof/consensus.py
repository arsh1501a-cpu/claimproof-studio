"""Cross-model consensus and contradiction matrix builder."""

from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from claimproof.ast_verifier import WorkspaceASTVerifier
from claimproof.extractor import ClaimExtractor, parse_chat_export
from claimproof.grounder import CPUGrounder
from claimproof.models import ConsensusEntry, ExtractedClaim
from claimproof.store import EvidenceStore

_WORD_RE = re.compile(r"[a-z0-9]+")
_NEGATION_WORDS: frozenset[str] = frozenset(
    {
        "no",
        "not",
        "never",
        "none",
        "cannot",
        "cant",
        "can't",
        "disabled",
        "disable",
        "false",
        "fail",
        "fails",
        "failed",
        "unsupported",
        "unavailable",
        "without",
        "absent",
        "impossible",
        "incorrect",
    }
)
_TOPIC_STOPWORDS: frozenset[str] = (
    frozenset(
        {
            "the",
            "a",
            "an",
            "and",
            "or",
            "of",
            "to",
            "in",
            "on",
            "at",
            "is",
            "are",
            "was",
            "were",
            "be",
            "been",
            "for",
            "with",
            "by",
            "from",
            "as",
            "that",
            "this",
            "it",
            "default",
            "enabled",
            "enable",
            "true",
            "active",
            "supported",
            "local",
            "runs",
        }
    )
    | _NEGATION_WORDS
)


def _topic_tokens(claim: ExtractedClaim) -> set[str]:
    """Extract topic tokens stripped of polarity words and numeric values for clustering."""
    words = _WORD_RE.findall(claim.text.lower())
    tokens = {
        w
        for w in words
        if w not in _TOPIC_STOPWORDS and not w.isdigit() and len(w) > 1
    }
    for ref in claim.file_refs:
        tokens.add(Path(str(ref["path"])).name.lower())
    for sym in claim.symbol_refs:
        tokens.add(sym.lower())
    return tokens


def _has_negation(text: str) -> bool:
    words = re.findall(r"[a-z']+", text.lower())
    return any(w in _NEGATION_WORDS for w in words)


def _numeric_signature(claim: ExtractedClaim) -> list[tuple[float, str]]:
    return [(float(n["value"]), str(n.get("unit") or "")) for n in claim.numeric_mentions]


def _claims_contradict(a: ExtractedClaim, b: ExtractedClaim) -> list[str]:
    reasons: list[str] = []
    if _has_negation(a.text) != _has_negation(b.text):
        reasons.append("Conflicting affirmation vs negation polarity.")

    nums_a = _numeric_signature(a)
    nums_b = _numeric_signature(b)
    if nums_a and nums_b:
        for va, ua in nums_a:
            for vb, ub in nums_b:
                if ua and ub and ua != ub and math.isclose(va, vb, rel_tol=0.02):
                    reasons.append(f"Conflicting units: {va:g} {ua} vs {vb:g} {ub}.")
                elif (not ua or not ub or ua == ub) and not math.isclose(va, vb, rel_tol=0.05):
                    reasons.append(f"Conflicting numeric values: {va:g}{ua} vs {vb:g}{ub}.")
    return reasons


class ConsensusMatrixBuilder:
    """Aligns multi-model claims into consensus, contradiction, lone, and grounded rows."""

    def __init__(
        self,
        store: EvidenceStore | None = None,
        workspace_root: Path | str | None = None,
    ) -> None:
        self.store = store
        self.workspace_root = workspace_root

    def _normalize_inputs(
        self, responses: dict[str, str] | list[dict[str, Any]] | str
    ) -> list[tuple[str, str]]:
        if isinstance(responses, dict):
            return [
                (str(model).strip().lower(), str(text).strip())
                for model, text in responses.items()
                if str(text).strip()
            ]
        return parse_chat_export(responses)

    def compare(
        self,
        responses: dict[str, str] | list[dict[str, Any]] | str,
    ) -> dict[str, Any]:
        turns = self._normalize_inputs(responses)
        extractor = ClaimExtractor()
        all_claims: list[ExtractedClaim] = []
        models_seen: list[str] = []
        for model, text in turns:
            if model not in models_seen:
                models_seen.append(model)
            all_claims.extend(extractor.extract(text, source_model=model))

        # Cluster claims by topic token Jaccard similarity
        clusters: list[tuple[set[str], list[ExtractedClaim]]] = []
        for claim in all_claims:
            c_toks = _topic_tokens(claim)
            best_idx = -1
            best_sim = 0.0
            for idx, (cluster_toks, _) in enumerate(clusters):
                union = cluster_toks | c_toks
                if not union:
                    continue
                inter = cluster_toks & c_toks
                jaccard = len(inter) / len(union)
                overlap_ratio = len(inter) / max(1, min(len(cluster_toks), len(c_toks)))
                score = max(jaccard, overlap_ratio * 0.85)
                matches_cluster = (len(inter) >= 2 and score >= 0.45) or (
                    len(inter) == 1 and jaccard >= 0.65
                )
                if matches_cluster and score > best_sim:
                    best_sim = score
                    best_idx = idx
            if best_idx >= 0:
                clusters[best_idx][0].update(c_toks)
                clusters[best_idx][1].append(claim)
            else:
                clusters.append((set(c_toks), [claim]))

        grounder = (
            CPUGrounder(self.store)
            if self.store is not None and self.store.count_documents() > 0
            else None
        )
        ast_verifier = WorkspaceASTVerifier(self.workspace_root) if self.workspace_root else None

        entries: list[ConsensusEntry] = []
        counts: dict[str, int] = defaultdict(int)

        for idx, (_, members) in enumerate(clusters, start=1):
            claims_by_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for m in members:
                model_key = m.source_model or "unknown"
                claims_by_model[model_key].append(m.to_dict())

            # Detect contradictions across different models in the cluster
            conflict_reasons: list[str] = []
            contradicting_models: set[str] = set()
            anchor = members[0]
            supporting_models: list[str] = []
            for m in members:
                m_name = m.source_model or "unknown"
                if m is anchor:
                    if m_name not in supporting_models:
                        supporting_models.append(m_name)
                    continue
                reasons = _claims_contradict(anchor, m)
                if reasons:
                    contradicting_models.add(m_name)
                    for r in reasons:
                        if r not in conflict_reasons:
                            conflict_reasons.append(r)
                elif m_name not in supporting_models:
                    supporting_models.append(m_name)

            # Ground representative claim(s) when store/workspace available
            grounded_status: str | None = None
            if grounder is not None:
                best_g = grounder.verify_claim(anchor, workspace_verifier=ast_verifier)
                grounded_status = best_g.status
                for alt in members[1:]:
                    alt_g = grounder.verify_claim(alt, workspace_verifier=ast_verifier)
                    if alt_g.status == "VERIFIED_EXACT" and grounded_status != "VERIFIED_EXACT":
                        grounded_status = alt_g.status
            elif ast_verifier is not None and anchor.file_refs:
                with EvidenceStore(":memory:") as tmp_store:
                    g = CPUGrounder(tmp_store).verify_claim(
                        anchor, workspace_verifier=ast_verifier
                    )
                grounded_status = g.status

            if conflict_reasons:
                category = "CONTESTED_CONTRADICTION"
                confidence = 0.25
            elif grounded_status == "VERIFIED_EXACT":
                category = "GROUNDED_VERIFIED"
                confidence = 0.96
            elif len(claims_by_model) >= 2:
                category = "CONSENSUS_SUPPORTED"
                confidence = 0.78
            else:
                category = "LONE_UNSUPPORTED"
                confidence = 0.2

            counts[category] += 1
            topic_label = anchor.text[:110] + ("..." if len(anchor.text) > 110 else "")
            cid = f"con_{hashlib.sha256(f'{idx}:{anchor.text}'.encode()).hexdigest()[:8]}"
            entries.append(
                ConsensusEntry(
                    cluster_id=cid,
                    topic=topic_label,
                    category=category,
                    models_supporting=supporting_models,
                    models_contradicting=sorted(contradicting_models),
                    claims_by_model=dict(claims_by_model),
                    conflict_reasons=conflict_reasons,
                    grounded_status=grounded_status,
                    confidence=confidence,
                )
            )

        return {
            "models": models_seen,
            "summary": {
                "total_clusters": len(entries),
                "grounded_verified": counts["GROUNDED_VERIFIED"],
                "consensus_supported": counts["CONSENSUS_SUPPORTED"],
                "contested_contradiction": counts["CONTESTED_CONTRADICTION"],
                "lone_unsupported": counts["LONE_UNSUPPORTED"],
            },
            "entries": [e.to_dict() for e in entries],
        }
