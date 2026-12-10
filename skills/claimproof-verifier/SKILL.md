---
name: claimproof-verifier
description: Offline-first verifier for AI citations, verbatim quotes, AST file:line symbols, dependency slopsquatting, and cross-model consensus.
---

# ClaimProof Studio Verification Workflow

Use ClaimProof Studio whenever validating AI-generated research notes, code reviews, dependency manifests, or multi-model comparisons offline on CPU.

## Available Interfaces

1. **MCP Tools (`claimproof` MCP server)**
   - `ingest_evidence(title, content, source_uri?, doc_id?)`: Index primary source text into the local SQLite WAL/FTS5 store.
   - `search_evidence(query, limit?)`: Retrieve candidate evidence passages via sanitized FTS5 BM25 ranking.
   - `verify_claims(text, workspace?, evidence?)`: Extract atomic claims, quotes, URLs/DOIs, numeric metrics, and `file:line` references and score alignment (`VERIFIED_EXACT`, `PARAPHRASE_WEAK`, `MISQUOTED`, `UNSUPPORTED`, `PHANTOM_CITATION`).
   - `audit_workspace(workspace?, text?, citations?)`: Parse Python (`ast`), TypeScript/JS, and Go symbols and audit `pyproject.toml`, `requirements.txt`, `package.json`, and `go.mod` for undeclared imports and Levenshtein `<= 2` slopsquatting typos.
   - `compare_consensus(responses, workspace?)`: Align Claude, Gemini, ChatGPT, and Grok outputs into `GROUNDED_VERIFIED`, `CONSENSUS_SUPPORTED`, `CONTESTED_CONTRADICTION`, and `LONE_UNSUPPORTED`.

2. **CLI Commands**
   - `python -m claimproof verify --workspace . --evidence docs/ --file draft.md --json`
   - `python -m claimproof audit-workspace --workspace . --json`
   - `python -m claimproof consensus --input models.json --json`
   - `python -m claimproof serve --port 8765 --workspace .`

## Safety & Accuracy Notes

- Workspace auditing enforces strict root containment (`os.path.realpath`), rejects symlinks/reparse points, and bounds scanned files (`<= 2 MB` per file, `<= 5000` files).
- Automated lexical/BM25 alignment and AST checks catch structural citation errors deterministically without network calls, while subtle semantic nuances still require human judgment.
