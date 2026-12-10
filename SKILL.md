---
name: claimproof-studio
description: Offline-first AI citation, verbatim quote, AST file:line symbol, manifest slopsquatting, and multi-model consensus verifier.
---

# ClaimProof Studio Skill

Use ClaimProof Studio to ground AI outputs against local source documents, workspace AST symbols, dependency manifests, and multi-model consensus matrices on CPU.

## Quick Verification Steps

1. **Citation & Quote Grounding:** Index source material with `ingest_evidence` (or `claimproof ingest`) and verify drafts via `verify_claims` (`claimproof verify --json`).
2. **Codebase `file:line` & Slopsquatting Audit:** Run `audit_workspace` (`claimproof audit-workspace --workspace . --json`) to catch missing files, out-of-range lines, phantom symbols, undeclared imports, and Levenshtein `<= 2` dependency typosquats across Python, TypeScript/JS, and Go.
3. **Multi-Model Consensus Diff:** Run `compare_consensus` (`claimproof consensus --input responses.json --json`) to compare Claude, Gemini, ChatGPT, and Grok answers and isolate `CONTESTED_CONTRADICTION` and `LONE_UNSUPPORTED` claims.

## Compatibility

- Ships standard MCP stdio server (`scripts/mcp_stdio.mjs` / `claimproof-mcp`), CLI (`python -m claimproof`), local HTTP server (`claimproof serve`), and Claude Code plugin manifests (`.claude-plugin/plugin.json`, `.mcp.json`, `hooks/hooks.json`, `commands/*.md`, `skills/claimproof-verifier/SKILL.md`).
- Outputs are heuristic-assisted and provided AS IS; always confirm critical facts against primary sources.
