---
description: Verify prose claims, verbatim quotes, URLs/DOIs, numeric metrics, and file:line citations against local evidence.
argument-hint: "[text or file path to verify]"
---

# Verify Claims

Verify every claim, verbatim quote, URL/DOI, numeric metric, and `file:line` citation in `$ARGUMENTS` (or the latest drafted response) using ClaimProof Studio:

1. If local reference documents or specs are available, ingest them first via `ingest_evidence` (or `claimproof ingest --db <db> --file <path>`).
2. Run `verify_claims` via the `claimproof` MCP server (or `claimproof verify --workspace . --text "..." --json`) supplying the target text and current workspace path.
3. Report each claim's status (`VERIFIED_EXACT`, `PARAPHRASE_WEAK`, `MISQUOTED`, `UNSUPPORTED`, or `PHANTOM_CITATION`), exact snippet offsets, and numeric/AST citation issues clearly before finalizing edits or responses.
