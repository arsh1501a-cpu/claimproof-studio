# ClaimProof Studio

ClaimProof Studio is an offline-first AI citation, verbatim quote, workspace AST symbol/manifest slopsquatting, and multi-model consensus verifier for Claude, Gemini, ChatGPT, Grok, and coding CLIs.

It runs deterministically on CPU within a 640 MB memory budget with zero runtime third-party Python dependencies, ships a standard MCP stdio server plus dual Claude Code plugin support, serves a Stitch-designed browser workbench, and includes an optional Colab/Kaggle/ZeroGPU DeBERTa-v3 NLI entailment companion.

## Quickstart

```bash
git clone https://github.com/arsh1501a-cpu/claimproof-studio.git
cd claimproof-studio

# 1. Run verification directly with Python 3.11+ (no third-party install required)
PYTHONPATH=src python -m claimproof verify --text "SQLite WAL allows concurrent readers." --evidence docs/ --json

# 2. Audit cited file:line symbols and dependencies against a workspace
PYTHONPATH=src python -m claimproof audit-workspace --workspace . --cite src/claimproof/grounder.py:12 --json

# 3. Launch the local live browser workbench (API + UI)
PYTHONPATH=src python -m claimproof serve --host 127.0.0.1 --port 8765 --workspace .

# 4. Run as a Claude Code plugin & MCP stdio server (cross-OS Node launcher)
claude --plugin-dir .
```

## Compatibility & Features

- **Claim, Quote & Citation Grounding:** Extracts atomic claims, verbatim quotes, URLs/DOIs, numeric metrics with units, and `file:line` references from Markdown, prose, PR summaries, and Claude/Gemini/ChatGPT/Grok JSON chat exports into SQLite WAL/FTS5 (`VERIFIED_EXACT`, `PARAPHRASE_WEAK`, `MISQUOTED`, `UNSUPPORTED`, `PHANTOM_CITATION`).
- **Workspace AST & Slopsquatting Guard:** Parses Python (`ast`), TypeScript/JavaScript, and Go source symbols, checks `file:line` targets under strict symlink/reparse containment, and flags undeclared imports or Levenshtein edit-distance `<= 2` slopsquatting typos against `pyproject.toml`, `requirements.txt`, `package.json`, and `go.mod`.
- **Multi-Model Consensus Matrix:** Compares Claude, Gemini, ChatGPT, and Grok outputs side-by-side to isolate `GROUNDED_VERIFIED`, `CONSENSUS_SUPPORTED`, `CONTESTED_CONTRADICTION`, and `LONE_UNSUPPORTED` claims.
- **Dual AI IDE & Claude Code Compatibility:** Bundles [`.claude-plugin/plugin.json`](.claude-plugin/plugin.json), [`.mcp.json`](.mcp.json) (cross-OS Node launcher at [`scripts/mcp_stdio.mjs`](scripts/mcp_stdio.mjs)), [`hooks/hooks.json`](hooks/hooks.json), slash commands under [`commands/`](commands/verify-claims.md), and portable agent instructions in [`SKILL.md`](SKILL.md) and [`skills/claimproof-verifier/SKILL.md`](skills/claimproof-verifier/SKILL.md).
- **Self-Contained Workbench & Optional Cloud NLI:** Responsive dark workbench at [`web/index.html`](web/index.html) (`?live=1` connects to local SQLite/AST endpoints; static open uses deterministic client TypeScript grounding) plus optional DeBERTa-v3 semantic entailment scoring in [`cloud/colab_kaggle_runner.ipynb`](cloud/colab_kaggle_runner.ipynb) and [`cloud/app_gradio_zerogpu.py`](cloud/app_gradio_zerogpu.py).

## Architecture

| Component | Path | Purpose |
|---|---|---|
| Claim Extractor & FTS5 Store | [`src/claimproof/extractor.py`](src/claimproof/extractor.py), [`src/claimproof/store.py`](src/claimproof/store.py) | Atomic claim/quote/metric extraction, parameterized SQLite WAL + FTS5 query sanitizer |
| CPU Grounder & AST Verifier | [`src/claimproof/grounder.py`](src/claimproof/grounder.py), [`src/claimproof/ast_verifier.py`](src/claimproof/ast_verifier.py) | BM25 + cosine span alignment, numeric tolerance checks, Python/TS/Go AST & manifest slopsquatting checks |
| Consensus Engine | [`src/claimproof/consensus.py`](src/claimproof/consensus.py) | Cross-model clustering, polarity/numeric conflict detection, evidence corroboration |
| CLI, Live HTTP & MCP Server | [`src/claimproof/cli.py`](src/claimproof/cli.py), [`src/claimproof/server.py`](src/claimproof/server.py), [`src/claimproof/mcp_server.py`](src/claimproof/mcp_server.py) | Subcommands, bounded `127.0.0.1` HTTP API (`413` body cap), JSON-RPC 2.0 MCP stdio |
| Workbench UI & Cloud NLI | [`ui-src/app.ts`](ui-src/app.ts), [`web/index.html`](web/index.html), [`cloud/app_gradio_zerogpu.py`](cloud/app_gradio_zerogpu.py) | Strict TypeScript UI compiled to `web/*.js`, optional HF ZeroGPU / Colab entailment scorer |

## FAQ

### How does ClaimProof Studio catch hallucinated AI packages and phantom code links?
`WorkspaceASTVerifier` extracts declared packages from `pyproject.toml`, `requirements.txt`, `package.json`, and `go.mod`, inspects `import` / `pip install` / `npm install` references, flags undeclared dependencies, and calculates Levenshtein edit distance against known ecosystem packages to surface typo-squatted ("slopsquatted") names. It also indexes local Python, TypeScript/JavaScript, and Go AST symbols to verify every cited `file:line` reference within strict workspace containment.

### Does ClaimProof Studio require cloud GPUs or API keys to run locally?
No. Core claim extraction, SQLite FTS5 BM25 retrieval, verbatim quote offset matching, AST symbol checks, consensus diffing, the MCP server, and the browser workbench run 100% locally on CPU under 640 MB RAM using Python 3.11+ standard library modules. Optional neural DeBERTa-v3 NLI entailment scoring lives strictly in [`cloud/colab_kaggle_runner.ipynb`](cloud/colab_kaggle_runner.ipynb) and [`cloud/app_gradio_zerogpu.py`](cloud/app_gradio_zerogpu.py).

### How do I run the test suites locally?

```bash
python -m ruff check .
python -m mypy --ignore-missing-imports --no-error-summary .
python -m pytest -q
npm run typecheck && npm run lint && npm test
```

## Limitations & No-Warranty Disclaimer

`claimproof-studio` is a deterministic verification aid and **can make mistakes**: lexical BM25/TF-IDF overlap, AST heuristics, and automated contradiction checks do not replace full human semantic review, and edge cases in paraphrased prose or dynamic code patterns may produce false positives or missed discrepancies.

Always verify critical claims, citations, dependencies, and legal, medical, financial, or production-security outputs against primary sources before relying on them.

THIS SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. See [LICENSE](LICENSE) for full MIT terms.
