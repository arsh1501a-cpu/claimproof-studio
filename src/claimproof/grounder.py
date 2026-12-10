"""CPU claim, quote, URL/DOI, numeric metric, and citation grounding engine."""

from __future__ import annotations

import difflib
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from claimproof.ast_verifier import WorkspaceASTVerifier
from claimproof.extractor import (
    ClaimExtractor,
    extract_numeric_mentions,
    pair_file_refs_and_symbols,
)
from claimproof.models import EvidenceDocument, ExtractedClaim, GroundedClaimResult
from claimproof.store import EvidenceStore

_WORD_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS: frozenset[str] = frozenset(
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
        "states",
        "according",
    }
)


def _tokenize(text: str) -> list[str]:
    return [t for t in _WORD_RE.findall(text.lower()) if t not in _STOPWORDS and len(t) > 1]


def _normalize_ws(text: str) -> str:
    cleaned = (
        text.replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2018", "'")
        .replace("\u2019", "'")
    )
    return re.sub(r"\s+", " ", cleaned.strip())


def _tfidf_cosine(a_tokens: list[str], b_tokens: list[str], idf: dict[str, float]) -> float:
    if not a_tokens or not b_tokens:
        return 0.0
    ca = Counter(a_tokens)
    cb = Counter(b_tokens)
    shared = set(ca.keys()) & set(cb.keys())
    if not shared:
        return 0.0
    dot = sum((ca[t] * idf.get(t, 1.0)) * (cb[t] * idf.get(t, 1.0)) for t in shared)
    norm_a = math.sqrt(sum((cnt * idf.get(t, 1.0)) ** 2 for t, cnt in ca.items()))
    norm_b = math.sqrt(sum((cnt * idf.get(t, 1.0)) ** 2 for t, cnt in cb.items()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return round(dot / (norm_a * norm_b), 4)


def _best_window(claim_text: str, doc_text: str) -> tuple[str, float, dict[str, float]]:
    """Find the best matching sentence/window inside doc_text and compute TF-IDF cosine."""
    segments = [seg.strip() for seg in re.split(r"(?<=[.!?])\s+|\n+", doc_text) if seg.strip()]
    if not segments:
        segments = [doc_text]

    all_docs_tokens = [_tokenize(seg) for seg in segments]
    n_docs = max(1, len(all_docs_tokens))
    df: Counter[str] = Counter()
    for toks in all_docs_tokens:
        df.update(set(toks))
    idf = {t: math.log((n_docs + 1) / (freq + 1)) + 1.0 for t, freq in df.items()}

    claim_toks = _tokenize(claim_text)
    best_seg = segments[0]
    best_score = 0.0
    for seg, seg_toks in zip(segments, all_docs_tokens, strict=True):
        score = _tfidf_cosine(claim_toks, seg_toks, idf)
        if score > best_score:
            best_score = score
            best_seg = seg

    full_score = _tfidf_cosine(claim_toks, _tokenize(doc_text), idf)
    return best_seg, max(best_score, full_score), idf


def _verify_quote(quote: str, content: str) -> dict[str, Any]:
    """Compare a cited quote against document content."""
    if quote in content:
        idx = content.find(quote)
        return {"quote": quote, "matched": True, "exact": True, "ratio": 1.0, "offset": idx}

    norm_q = _normalize_ws(quote)
    norm_c = _normalize_ws(content)
    if norm_q in norm_c:
        idx = norm_c.find(norm_q)
        return {"quote": quote, "matched": True, "exact": True, "ratio": 1.0, "offset": idx}

    q_len = len(norm_q)
    if q_len == 0 or not norm_c:
        return {"quote": quote, "matched": False, "exact": False, "ratio": 0.0, "offset": -1}

    # Sliding window search anchored by shared tokens when content is long
    best_ratio = 0.0
    best_slice = ""
    best_offset = -1
    if len(norm_c) <= q_len + 80:
        cand_offsets = [0]
    else:
        step = max(8, q_len // 6)
        cand_offsets = list(range(0, max(1, len(norm_c) - q_len + 1), step))
    for off in cand_offsets:
        window = norm_c[off : off + q_len + 24]
        ratio = difflib.SequenceMatcher(None, norm_q.lower(), window[:q_len].lower()).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_slice = window[:q_len]
            best_offset = off

    return {
        "quote": quote,
        "matched": False,
        "exact": False,
        "ratio": round(best_ratio, 4),
        "offset": best_offset,
        "nearest_excerpt": best_slice,
    }


def _check_numeric_alignment(
    claim_nums: list[dict[str, Any]],
    evidence_text: str,
    rel_tol: float,
) -> list[dict[str, Any]]:
    if not claim_nums:
        return []
    ev_nums = extract_numeric_mentions(evidence_text)
    results: list[dict[str, Any]] = []
    for cn in claim_nums:
        c_val = float(cn["value"])
        c_unit = str(cn.get("unit") or "")
        matched_ev: dict[str, Any] | None = None
        unit_conflict: dict[str, Any] | None = None
        for en in ev_nums:
            e_val = float(en["value"])
            e_unit = str(en.get("unit") or "")
            close = math.isclose(c_val, e_val, rel_tol=rel_tol, abs_tol=1e-6)
            if close and (not c_unit or not e_unit or c_unit == e_unit):
                matched_ev = en
                break
            if close and c_unit and e_unit and c_unit != e_unit:
                unit_conflict = en
        if matched_ev is not None:
            results.append(
                {
                    "claim_raw": cn["raw"],
                    "evidence_raw": matched_ev["raw"],
                    "matched": True,
                    "reason": "Numeric value and unit verified.",
                }
            )
        elif unit_conflict is not None:
            results.append(
                {
                    "claim_raw": cn["raw"],
                    "evidence_raw": unit_conflict["raw"],
                    "matched": False,
                    "reason": (
                    f"Unit mismatch: claimed '{cn['raw']}' vs evidence '{unit_conflict['raw']}'."
                ),
                }
            )
        else:
            ev_preview = ev_nums[0]["raw"] if ev_nums else None
            results.append(
                {
                    "claim_raw": cn["raw"],
                    "evidence_raw": ev_preview,
                    "matched": False,
                    "reason": f"Metric '{cn['raw']}' not supported by matched passage.",
                }
            )
    return results


class CPUGrounder:
    """Deterministic CPU claim/quote/numeric/URL/DOI/AST grounding verifier."""

    def __init__(self, store: EvidenceStore, *, numeric_rel_tol: float = 0.02) -> None:
        self.store = store
        self.numeric_rel_tol = numeric_rel_tol

    def _find_candidate_docs(self, claim: ExtractedClaim) -> list[tuple[EvidenceDocument, float]]:
        candidates: dict[str, tuple[EvidenceDocument, float]] = {}

        # 1. Direct URL/DOI match against stored documents
        all_docs = self.store.list_documents(limit=200)
        for doc in all_docs:
            uri_l = doc.source_uri.lower()
            content_l = doc.content.lower()
            for ref in (*claim.urls, *claim.dois):
                ref_l = ref.lower()
                if ref_l == uri_l or ref_l in uri_l or ref_l in content_l:
                    candidates[doc.doc_id] = (doc, 1.0)

        # 2. FTS5 BM25 retrieval
        for hit in self.store.search(claim.text, limit=5):
            prev = candidates.get(hit.document.doc_id)
            if prev is None or hit.bm25_score > prev[1]:
                candidates[hit.document.doc_id] = (hit.document, hit.bm25_score)

        return sorted(candidates.values(), key=lambda x: x[1], reverse=True)

    def verify_claim(
        self,
        claim: ExtractedClaim,
        workspace_verifier: WorkspaceASTVerifier | None = None,
    ) -> GroundedClaimResult:
        issues: list[str] = []
        citation_checks: list[dict[str, Any]] = []

        # Optional workspace AST / file:line verification
        ast_broken = False
        ast_verified = False
        if workspace_verifier is not None and claim.file_refs:
            pairs = pair_file_refs_and_symbols(claim.text)
            if not pairs:
                pairs = [
                    (str(fref["path"]), int(fref["line"]), None) for fref in claim.file_refs
                ]
            for fpath, lineno, sym in pairs:
                finding = workspace_verifier.verify_citation(fpath, line=lineno, symbol=sym)
                citation_checks.append(finding.to_dict())
                if finding.status != "VERIFIED":
                    ast_broken = True
                    issues.append(finding.detail)
                else:
                    ast_verified = True

        # URL / DOI presence check against ingested evidence docs
        all_docs = self.store.list_documents(limit=200)
        url_doi_refs = [*claim.urls, *claim.dois]
        unmatched_refs: list[str] = []
        if url_doi_refs:
            for uri_ref in url_doi_refs:
                ref_l = uri_ref.lower()
                found = any(
                    ref_l in doc.source_uri.lower() or ref_l in doc.content.lower()
                    for doc in all_docs
                )
                if not found:
                    unmatched_refs.append(uri_ref)
                    issues.append(f"Cited source not found in evidence store: {uri_ref}")

        cand_docs = self._find_candidate_docs(claim)
        best_doc: EvidenceDocument | None = cand_docs[0][0] if cand_docs else None
        best_bm25 = cand_docs[0][1] if cand_docs else 0.0

        best_snippet = ""
        best_cosine = 0.0
        if best_doc is not None:
            best_snippet, best_cosine, _ = _best_window(claim.text, best_doc.content)

        # Quote verification across candidate docs
        quote_result: dict[str, Any] | None = None
        if claim.quotes and cand_docs:
            best_q: dict[str, Any] | None = None
            for doc, bm25 in cand_docs:
                for q in claim.quotes:
                    res = _verify_quote(q, doc.content)
                    if best_q is None or float(res["ratio"]) > float(best_q["ratio"]):
                        best_q = res
                        if res["matched"] or float(res["ratio"]) > 0.5:
                            best_doc = doc
                            best_bm25 = bm25
                            best_snippet = str(res.get("nearest_excerpt") or best_snippet or q)
            quote_result = best_q
            if quote_result and not quote_result["matched"]:
                q_text = quote_result["quote"]
                q_ratio = quote_result["ratio"]
                issues.append(f'Quote mismatch (similarity {q_ratio:.2f}): "{q_text}"')
        elif claim.quotes and not cand_docs:
            quote_result = {
                "quote": claim.quotes[0],
                "matched": False,
                "exact": False,
                "ratio": 0.0,
                "offset": -1,
            }
            issues.append("No matching evidence document found for quoted text.")

        # Numeric checks against matched document
        numeric_checks: list[dict[str, Any]] = []
        if claim.numeric_mentions and best_doc is not None:
            numeric_checks = _check_numeric_alignment(
                claim.numeric_mentions,
                best_doc.content,
                self.numeric_rel_tol,
            )
            for nc in numeric_checks:
                if not nc["matched"]:
                    issues.append(str(nc["reason"]))

        has_numeric_fail = any(not nc["matched"] for nc in numeric_checks)

        # Determine final status deterministically
        if unmatched_refs or ast_broken:
            status = "PHANTOM_CITATION"
        elif claim.quotes:
            if quote_result is not None and quote_result["matched"] and not has_numeric_fail:
                status = "VERIFIED_EXACT"
            elif best_doc is not None:
                status = "MISQUOTED"
            else:
                status = "UNSUPPORTED"
        elif best_doc is not None:
            if has_numeric_fail:
                status = "UNSUPPORTED"
            elif best_cosine >= 0.42 or (
                url_doi_refs and not unmatched_refs and best_cosine >= 0.15
            ):
                status = "VERIFIED_EXACT"
            elif best_cosine >= 0.2:
                status = "PARAPHRASE_WEAK"
            else:
                status = "UNSUPPORTED"
        elif ast_verified:
            status = "VERIFIED_EXACT"
        else:
            status = "UNSUPPORTED"

        q_conf = (
            float(quote_result["ratio"]) * 0.6
            if (status == "MISQUOTED" and quote_result)
            else 0.15
        )
        confidence_base = (
            1.0
            if status == "VERIFIED_EXACT"
            else (
                max(0.35, min(0.75, best_cosine + 0.25))
                if status == "PARAPHRASE_WEAK"
                else q_conf
            )
        )

        return GroundedClaimResult(
            claim_id=claim.claim_id,
            claim_text=claim.text,
            kind=claim.kind,
            status=status,
            confidence=round(min(1.0, max(0.0, confidence_base)), 4),
            bm25_score=round(best_bm25, 4),
            cosine_score=round(best_cosine, 4),
            matched_doc_id=best_doc.doc_id if best_doc else None,
            matched_source_uri=best_doc.source_uri if best_doc else None,
            matched_snippet=best_snippet or None,
            quote_match=quote_result,
            numeric_checks=numeric_checks,
            citation_checks=citation_checks,
            issues=issues,
            source_model=claim.source_model,
        )

    def verify_text(
        self,
        text_or_data: str | dict[str, Any] | list[Any],
        source_model: str | None = None,
        workspace_root: Path | str | None = None,
    ) -> dict[str, Any]:
        claims = ClaimExtractor().extract(text_or_data, source_model=source_model)
        verifier = WorkspaceASTVerifier(workspace_root) if workspace_root else None
        results = [self.verify_claim(c, workspace_verifier=verifier) for c in claims]
        counts: Counter[str] = Counter(r.status for r in results)
        return {
            "summary": {
                "total_claims": len(results),
                "verified_exact": counts.get("VERIFIED_EXACT", 0),
                "paraphrase_weak": counts.get("PARAPHRASE_WEAK", 0),
                "misquoted": counts.get("MISQUOTED", 0),
                "unsupported": counts.get("UNSUPPORTED", 0),
                "phantom_citation": counts.get("PHANTOM_CITATION", 0),
            },
            "claims": [r.to_dict() for r in results],
        }
