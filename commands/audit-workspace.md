---
description: Audit Python, TypeScript/JS, and Go files for AST symbols, file:line citations, undeclared imports, and slopsquatting.
argument-hint: "[optional workspace path]"
---

# Audit Workspace

Run an offline workspace AST and dependency-manifest verification across `$ARGUMENTS` (defaulting to the current directory):

1. Call the `audit_workspace` MCP tool (or run `claimproof audit-workspace --workspace . --json`).
2. Review any `MISSING_FILE`, `LINE_OUT_OF_RANGE`, `PHANTOM_SYMBOL`, `UNDECLARED_IMPORT`, or `SLOPSQUAT_SUSPECT` findings.
3. Confirm no dependency typosquatting or phantom symbol citations remain before committing or packaging changes.
