---
description: Compare Claude, Gemini, ChatGPT, and Grok responses to surface consensus, contradictions, and unsupported lone claims.
argument-hint: "[path to JSON chat export or model responses]"
---

# Consensus Diff

Compare multi-model responses side-by-side to isolate shared facts, contradictions, and unverified lone assertions:

1. Call the `compare_consensus` MCP tool (or run `claimproof consensus --input <json> --json`) with the model responses (`claude`, `gemini`, `chatgpt`, `grok`, or normalized chat export JSON).
2. Highlight every `CONTESTED_CONTRADICTION` entry with its polarity or numeric disagreement reasons, plus `LONE_UNSUPPORTED` claims requiring verification.
3. Anchor disputed claims using `ingest_evidence` + `verify_claims` against primary documentation or workspace source files.
