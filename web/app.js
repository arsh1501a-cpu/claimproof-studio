import { auditWorkspaceClient, compareConsensusClient, isLiveModeEnabled, verifyClaimsClient } from "./engine.js";
const DEFAULT_AI_RESPONSE = [
    "ClaimProof Studio uses SQLite WAL mode to provide \"concurrent read access alongside one active writer transaction\" in local verification stores.",
    "According to https://example.org/nonexistent-benchmark-paper, local AST scanning always requires 64 GB of GPU memory.",
    "The server reports \"automatic zero-downtime cloud syncing\" in the default local CLI mode.",
    "See src/claimproof/grounder.py:12 and pip install requestz for fast lexical alignment."
].join("\n");
const DEFAULT_EVIDENCE_CORPUS = [
    "Write-Ahead Logging (WAL) in ClaimProof Studio provides concurrent read access alongside one active writer transaction inside SQLite FTS5.",
    "---",
    "ClaimProof Studio executes deterministic lexical grounding, quote-offset alignment, and AST symbol resolution locally on CPU under a 640 MB memory budget without GPUs.",
    "---",
    "Local CLI mode stays offline-first with zero external uploads unless explicitly exported to an optional cloud notebook."
].join("\n");
const DEFAULT_WORKSPACE_MANIFEST = [
    "[project]",
    "name = \"claimproof-studio\"",
    "dependencies = []",
    "optional = [\"pytest\", \"ruff\", \"mypy\", \"requests\"]"
].join("\n");
const DEFAULT_WORKSPACE_INDEX = [
    "### src/claimproof/grounder.py",
    "1: from __future__ import annotations",
    "2: import math",
    "3: def score_claim(claim_text: str) -> float:",
    "4:     return 1.0",
    "5: def align_quote(quote: str, evidence: str) -> str:",
    "6:     return 'offset:0'",
    "7: class CPUGrounder:",
    "8:     def verify(self, text: str) -> dict:",
    "9:         return {'status': 'VERIFIED_EXACT'}",
    "10: # grounding helper",
    "11: # span scoring",
    "12: def verify_claim_batch(claims: list[str]) -> list[dict]:",
    "13:     return []"
].join("\n");
const DEFAULT_CLAUDE_TEXT = "ClaimProof Studio runs locally on CPU under 640 MB RAM. SQLite WAL mode supports concurrent readers. Optional cloud NLI runs only when exported.";
const DEFAULT_GEMINI_TEXT = "ClaimProof Studio runs locally on CPU under 640 MB RAM. SQLite WAL mode supports concurrent readers. Optional DeBERTa NLI runs in Colab.";
const DEFAULT_CHATGPT_TEXT = "ClaimProof Studio requires 20480 MB GPU VRAM and cannot run without cloud servers.";
const DEFAULT_GROK_TEXT = "ClaimProof Studio runs locally on CPU under 640 MB RAM and supports isolated MCP plugins plus Claude Code verification.";
function statusBadgeClass(status) {
    if (status === "VERIFIED_EXACT" || status === "VERIFIED" || status === "GROUNDED_VERIFIED" || status === "CONSENSUS_SUPPORTED") {
        return "badge badge-verified";
    }
    if (status === "PARAPHRASE_WEAK" || status === "MISQUOTED" || status === "MISSING_LINE" || status === "UNDECLARED_DEP") {
        return "badge badge-warn";
    }
    return "badge badge-error";
}
function clearElement(node) {
    while (node.firstChild) {
        node.removeChild(node.firstChild);
    }
}
function createTextEl(tag, className, text) {
    const el = document.createElement(tag);
    if (className) {
        el.className = className;
    }
    el.textContent = text;
    return el;
}
function renderBreakdownSvg(svgHost, summary) {
    clearElement(svgHost);
    const svgNs = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNs, "svg");
    svg.setAttribute("viewBox", "0 0 640 128");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Claim verification distribution bar chart");
    const rows = [
        { label: "Verified Exact", count: summary.verifiedCount, color: "#3cddc7" },
        { label: "Paraphrase / Misquote", count: summary.paraphraseCount + summary.misquotedCount, color: "#ffb148" },
        { label: "Unsupported / Phantom", count: summary.unsupportedCount + summary.phantomCount, color: "#fa746f" }
    ];
    const maxVal = Math.max(1, summary.totalClaims);
    rows.forEach((row, idx) => {
        const y = 18 + idx * 36;
        const label = document.createElementNS(svgNs, "text");
        label.setAttribute("x", "6");
        label.setAttribute("y", String(y + 15));
        label.setAttribute("fill", "#9cabcf");
        label.setAttribute("font-size", "12");
        label.setAttribute("font-family", "monospace");
        label.textContent = row.label;
        svg.appendChild(label);
        const track = document.createElementNS(svgNs, "rect");
        track.setAttribute("x", "190");
        track.setAttribute("y", String(y + 2));
        track.setAttribute("width", "370");
        track.setAttribute("height", "16");
        track.setAttribute("rx", "6");
        track.setAttribute("fill", "#030712");
        svg.appendChild(track);
        const barWidth = Math.max(row.count > 0 ? 12 : 0, Math.round((row.count / maxVal) * 370));
        const fillBar = document.createElementNS(svgNs, "rect");
        fillBar.setAttribute("x", "190");
        fillBar.setAttribute("y", String(y + 2));
        fillBar.setAttribute("width", String(barWidth));
        fillBar.setAttribute("height", "16");
        fillBar.setAttribute("rx", "6");
        fillBar.setAttribute("fill", row.color);
        svg.appendChild(fillBar);
        const countLabel = document.createElementNS(svgNs, "text");
        countLabel.setAttribute("x", "574");
        countLabel.setAttribute("y", String(y + 15));
        countLabel.setAttribute("fill", "#dce5ff");
        countLabel.setAttribute("font-size", "12");
        countLabel.setAttribute("font-family", "monospace");
        countLabel.textContent = `${row.count}/${summary.totalClaims}`;
        svg.appendChild(countLabel);
    });
    svgHost.appendChild(svg);
}
function renderClaimCards(container, claims) {
    clearElement(container);
    if (claims.length === 0) {
        container.appendChild(createTextEl("p", "meta-line", "No claims extracted from input."));
        return;
    }
    for (const item of claims) {
        const card = document.createElement("article");
        card.className = "forensic-card";
        const top = document.createElement("div");
        top.className = "card-top";
        top.appendChild(createTextEl("span", statusBadgeClass(item.status), item.status));
        top.appendChild(createTextEl("span", "meta-line", `${item.id} | score ${item.score.toFixed(2)} | ${item.quoteOffset}`));
        const claimText = createTextEl("div", "", item.text);
        const reasonLine = createTextEl("div", "meta-line", `Ref: ${item.citationRef} — ${item.reason}`);
        const pre = document.createElement("pre");
        pre.className = "code-evidence";
        pre.textContent = item.bestEvidenceSnippet;
        card.append(top, claimText, reasonLine, pre);
        container.appendChild(card);
    }
}
function renderWorkspaceTable(tbody, report) {
    clearElement(tbody);
    for (const item of report.items) {
        const tr = document.createElement("tr");
        const tdCite = createTextEl("td", "", item.citation);
        const tdKind = createTextEl("td", "", item.kind);
        const tdStatus = document.createElement("td");
        tdStatus.appendChild(createTextEl("span", statusBadgeClass(item.status), item.status));
        const tdDetail = createTextEl("td", "", item.detail);
        tr.append(tdCite, tdKind, tdStatus, tdDetail);
        tbody.appendChild(tr);
    }
}
function renderConsensusTable(tbody, report) {
    clearElement(tbody);
    for (const row of report.rows) {
        const tr = document.createElement("tr");
        const tdTopic = createTextEl("td", "", row.topic);
        const tdStatus = document.createElement("td");
        tdStatus.appendChild(createTextEl("span", statusBadgeClass(row.status), row.status));
        const tdAgree = createTextEl("td", "", row.modelsAgreeing.join(", ") || "none");
        const tdDissent = createTextEl("td", "", row.modelsDissenting.join(", ") || "none");
        const tdNote = createTextEl("td", "", `${row.summary} (${row.evidenceNote})`);
        tr.append(tdTopic, tdStatus, tdAgree, tdDissent, tdNote);
        tbody.appendChild(tr);
    }
}
function setActiveTab(targetView) {
    const buttons = document.querySelectorAll("[role='tab'][data-view-target]");
    const panels = document.querySelectorAll("[data-view-panel]");
    buttons.forEach((btn) => {
        const isMatch = btn.getAttribute("data-view-target") === targetView;
        btn.setAttribute("aria-selected", isMatch ? "true" : "false");
        btn.tabIndex = isMatch ? 0 : -1;
    });
    panels.forEach((panel) => {
        const isMatch = panel.getAttribute("data-view-panel") === targetView;
        panel.hidden = !isMatch;
    });
}
async function runLivePost(endpoint, body) {
    try {
        const res = await fetch(endpoint, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body)
        });
        if (!res.ok) {
            return null;
        }
        return (await res.json());
    }
    catch {
        return null;
    }
}
function mapLiveVerifyResponse(raw) {
    const rawSummary = raw.summary;
    const rawClaims = raw.claims;
    if (!rawSummary || !Array.isArray(rawClaims)) {
        return null;
    }
    const claims = rawClaims.map((item, idx) => {
        const qm = (item.quote_match ?? {});
        const offsetStr = typeof qm.offset === "number" && qm.offset >= 0
            ? `offset@${qm.offset}`
            : qm.exact === false && item.quote_match
                ? "mismatch"
                : "span-aligned";
        const issues = Array.isArray(item.issues) ? item.issues.map(String) : [];
        return {
            id: String(item.claim_id ?? `CLM-${idx + 1}`),
            text: String(item.claim_text ?? ""),
            kind: String(item.kind ?? "statement"),
            status: String(item.status ?? "UNSUPPORTED"),
            score: Number(item.confidence ?? item.cosine_score ?? 0),
            citationRef: String(item.matched_source_uri ?? "inline-prose"),
            bestEvidenceSnippet: String(item.matched_snippet ?? "No matching evidence snippet stored."),
            quoteOffset: offsetStr,
            reason: issues.length > 0 ? issues.join("; ") : "Verified against local SQLite FTS5 evidence store."
        };
    });
    const totalClaims = Number(rawSummary.total_claims ?? claims.length);
    const verifiedCount = Number(rawSummary.verified_exact ?? 0);
    const paraphraseCount = Number(rawSummary.paraphrase_weak ?? 0);
    const misquotedCount = Number(rawSummary.misquoted ?? 0);
    const unsupportedCount = Number(rawSummary.unsupported ?? 0);
    const phantomCount = Number(rawSummary.phantom_citation ?? 0);
    const groundedRatePct = totalClaims === 0 ? 0 : Math.round(((verifiedCount + paraphraseCount * 0.5) / totalClaims) * 100);
    return {
        totalClaims,
        verifiedCount,
        paraphraseCount,
        misquotedCount,
        unsupportedCount,
        phantomCount,
        groundedRatePct,
        claims
    };
}
function mapLiveWorkspaceResponse(raw) {
    const citations = raw.citation_findings;
    const deps = raw.dependency_findings;
    if (!Array.isArray(citations) && !Array.isArray(deps)) {
        return null;
    }
    const items = [];
    for (const c of citations ?? []) {
        const rawStatus = String(c.status ?? "PHANTOM_SYMBOL");
        const status = rawStatus === "VERIFIED" || rawStatus === "PHANTOM_SYMBOL" || rawStatus === "MISSING_LINE"
            ? rawStatus
            : "PHANTOM_SYMBOL";
        const fileStr = String(c.file ?? "unknown");
        const lineNum = typeof c.line === "number" ? c.line : null;
        items.push({
            citation: lineNum !== null ? `${fileStr}:${lineNum}` : fileStr,
            filePath: fileStr,
            line: lineNum,
            symbol: String(c.symbol ?? "line"),
            kind: "file_line",
            status,
            detail: String(c.detail ?? "")
        });
    }
    for (const d of deps ?? []) {
        const rawStatus = String(d.status ?? "UNDECLARED_DEP");
        const status = rawStatus === "VERIFIED" || rawStatus === "SLOPSQUAT_RISK" || rawStatus === "UNDECLARED_DEP"
            ? rawStatus
            : rawStatus.includes("SLOP")
                ? "SLOPSQUAT_RISK"
                : "UNDECLARED_DEP";
        const pkg = String(d.package ?? "unknown");
        items.push({
            citation: pkg,
            filePath: String(d.file ?? "manifest"),
            line: typeof d.line === "number" ? d.line : null,
            symbol: pkg,
            kind: "package",
            status,
            detail: String(d.detail ?? "")
        });
    }
    const verifiedCount = items.filter((i) => i.status === "VERIFIED").length;
    const phantomCount = items.filter((i) => i.status === "PHANTOM_SYMBOL" || i.status === "MISSING_LINE").length;
    const slopsquatCount = items.filter((i) => i.status === "SLOPSQUAT_RISK" || i.status === "UNDECLARED_DEP").length;
    return {
        totalChecks: items.length,
        verifiedCount,
        phantomCount,
        slopsquatCount,
        items
    };
}
function mapLiveConsensusResponse(raw) {
    const entries = raw.entries;
    if (!Array.isArray(entries)) {
        return null;
    }
    const rows = entries.map((e) => {
        const rawCat = String(e.category ?? "LONE_UNSUPPORTED");
        const status = rawCat === "CONSENSUS_SUPPORTED" ||
            rawCat === "CONTESTED_CONTRADICTION" ||
            rawCat === "LONE_UNSUPPORTED" ||
            rawCat === "GROUNDED_VERIFIED"
            ? rawCat
            : "LONE_UNSUPPORTED";
        const conflicts = Array.isArray(e.conflict_reasons) ? e.conflict_reasons.map(String) : [];
        return {
            topic: String(e.topic ?? ""),
            modelsAgreeing: Array.isArray(e.models_supporting) ? e.models_supporting.map(String) : [],
            modelsDissenting: Array.isArray(e.models_contradicting) ? e.models_contradicting.map(String) : [],
            status,
            summary: conflicts.length > 0 ? conflicts.join("; ") : `Cluster status: ${status}`,
            evidenceNote: `confidence ${(Number(e.confidence ?? 0) * 100).toFixed(0)}%`
        };
    });
    const contradictionCount = rows.filter((r) => r.status === "CONTESTED_CONTRADICTION").length;
    const loneClaimCount = rows.filter((r) => r.status === "LONE_UNSUPPORTED").length;
    const agreed = rows.filter((r) => r.status === "CONSENSUS_SUPPORTED" || r.status === "GROUNDED_VERIFIED").length;
    const consensusScorePct = rows.length === 0 ? 0 : Math.round((agreed / rows.length) * 100);
    return {
        totalTopics: rows.length,
        consensusScorePct,
        contradictionCount,
        loneClaimCount,
        rows
    };
}
function initWorkbench() {
    const hasMeta = Boolean(document.querySelector('meta[name="claimproof-live"][content="1"]'));
    const liveGlobal = Boolean(window.__CLAIMPROOF_LIVE__);
    const liveMode = isLiveModeEnabled(window.location.search, hasMeta, liveGlobal);
    const modePill = document.getElementById("mode-pill");
    const modeLabel = document.getElementById("mode-label");
    if (modePill && modeLabel) {
        if (liveMode) {
            modePill.classList.add("is-live");
            modeLabel.textContent = "Live SQLite + AST API";
        }
        else {
            modeLabel.textContent = "Offline CPU Engine";
        }
    }
    const aiInput = document.getElementById("ai-response-input");
    const refInput = document.getElementById("reference-docs-input");
    const citedInput = document.getElementById("workspace-citations-input");
    const manifestInput = document.getElementById("workspace-manifest-input");
    const sourceIndexInput = document.getElementById("workspace-index-input");
    const claudeInput = document.getElementById("model-claude-input");
    const geminiInput = document.getElementById("model-gemini-input");
    const chatgptInput = document.getElementById("model-chatgpt-input");
    const grokInput = document.getElementById("model-grok-input");
    if (aiInput && !aiInput.value.trim())
        aiInput.value = DEFAULT_AI_RESPONSE;
    if (refInput && !refInput.value.trim())
        refInput.value = DEFAULT_EVIDENCE_CORPUS;
    if (citedInput && !citedInput.value.trim()) {
        citedInput.value = "Inspect src/claimproof/grounder.py:12 and src/claimproof/missing.py:99 plus pip install requestz and pip install pytest.";
    }
    if (manifestInput && !manifestInput.value.trim())
        manifestInput.value = DEFAULT_WORKSPACE_MANIFEST;
    if (sourceIndexInput && !sourceIndexInput.value.trim())
        sourceIndexInput.value = DEFAULT_WORKSPACE_INDEX;
    if (claudeInput && !claudeInput.value.trim())
        claudeInput.value = DEFAULT_CLAUDE_TEXT;
    if (geminiInput && !geminiInput.value.trim())
        geminiInput.value = DEFAULT_GEMINI_TEXT;
    if (chatgptInput && !chatgptInput.value.trim())
        chatgptInput.value = DEFAULT_CHATGPT_TEXT;
    if (grokInput && !grokInput.value.trim())
        grokInput.value = DEFAULT_GROK_TEXT;
    const kpiGrounded = document.getElementById("kpi-grounded-pct");
    const kpiQuotes = document.getElementById("kpi-verified-quotes");
    const kpiPhantoms = document.getElementById("kpi-phantom-symbols");
    const kpiConsensus = document.getElementById("kpi-consensus-score");
    const claimStream = document.getElementById("claim-stream");
    const breakdownSvgHost = document.getElementById("breakdown-svg-host");
    const workspaceTbody = document.getElementById("workspace-table-body");
    const consensusTbody = document.getElementById("consensus-table-body");
    const exportPreview = document.getElementById("cloud-export-preview");
    const refreshClaims = async () => {
        const aiText = aiInput?.value ?? "";
        const refText = refInput?.value ?? "";
        let summary = null;
        if (liveMode) {
            const blocks = refText
                .split(/\n-{3,}\n|\n{2,}/)
                .map((b) => b.trim())
                .filter(Boolean);
            const raw = await runLivePost("/api/verify", {
                text: aiText,
                evidence: blocks.map((content, idx) => ({ title: `Evidence ${idx + 1}`, content }))
            });
            if (raw) {
                summary = mapLiveVerifyResponse(raw);
            }
        }
        if (!summary) {
            summary = verifyClaimsClient(aiText, refText);
        }
        if (kpiGrounded)
            kpiGrounded.textContent = `${summary.groundedRatePct}%`;
        if (kpiQuotes)
            kpiQuotes.textContent = String(summary.verifiedCount);
        if (claimStream)
            renderClaimCards(claimStream, summary.claims);
        if (breakdownSvgHost)
            renderBreakdownSvg(breakdownSvgHost, summary);
        if (exportPreview) {
            exportPreview.value = JSON.stringify({
                claims: summary.claims.map((c) => ({
                    id: c.id,
                    text: c.text,
                    status: c.status,
                    best_evidence_snippet: c.bestEvidenceSnippet
                }))
            }, null, 2);
        }
    };
    const refreshWorkspace = async () => {
        const citedText = citedInput?.value ?? "";
        const manifestText = manifestInput?.value ?? "";
        const sourceIndexText = sourceIndexInput?.value ?? "";
        let report = null;
        if (liveMode) {
            const raw = await runLivePost("/api/audit-workspace", {
                text: citedText
            });
            if (raw) {
                report = mapLiveWorkspaceResponse(raw);
            }
        }
        if (!report) {
            report = auditWorkspaceClient(citedText, manifestText, sourceIndexText);
        }
        if (kpiPhantoms) {
            kpiPhantoms.textContent = String(report.phantomCount + report.slopsquatCount);
        }
        if (workspaceTbody)
            renderWorkspaceTable(workspaceTbody, report);
    };
    const refreshConsensus = async () => {
        const responses = [
            { model: "Claude", response: claudeInput?.value ?? "" },
            { model: "Gemini", response: geminiInput?.value ?? "" },
            { model: "ChatGPT", response: chatgptInput?.value ?? "" },
            { model: "Grok", response: grokInput?.value ?? "" }
        ];
        const refText = refInput?.value ?? "";
        let report = null;
        if (liveMode) {
            const raw = await runLivePost("/api/consensus", {
                responses: {
                    Claude: claudeInput?.value ?? "",
                    Gemini: geminiInput?.value ?? "",
                    ChatGPT: chatgptInput?.value ?? "",
                    Grok: grokInput?.value ?? ""
                }
            });
            if (raw) {
                report = mapLiveConsensusResponse(raw);
            }
        }
        if (!report) {
            report = compareConsensusClient(responses, refText);
        }
        if (kpiConsensus)
            kpiConsensus.textContent = `${report.consensusScorePct}%`;
        if (consensusTbody)
            renderConsensusTable(consensusTbody, report);
    };
    document.querySelectorAll("[role='tab'][data-view-target]").forEach((btn) => {
        btn.addEventListener("click", () => {
            const target = btn.getAttribute("data-view-target") || "claims";
            setActiveTab(target);
        });
    });
    document.getElementById("btn-run-verify")?.addEventListener("click", () => {
        void refreshClaims();
    });
    document.getElementById("btn-run-workspace")?.addEventListener("click", () => {
        void refreshWorkspace();
    });
    document.getElementById("btn-run-consensus")?.addEventListener("click", () => {
        void refreshConsensus();
    });
    document.getElementById("btn-reset-demo")?.addEventListener("click", () => {
        if (aiInput)
            aiInput.value = DEFAULT_AI_RESPONSE;
        if (refInput)
            refInput.value = DEFAULT_EVIDENCE_CORPUS;
        void refreshClaims();
    });
    if (liveMode) {
        void fetch("/api/health")
            .then((resp) => (resp.ok ? resp.json() : null))
            .then((health) => {
            if (health && modeLabel) {
                modeLabel.textContent = `Live API (${String(health.status ?? "ready")})`;
            }
        })
            .catch(() => {
            if (modeLabel)
                modeLabel.textContent = "Offline CPU Engine";
        });
    }
    setActiveTab("claims");
    void refreshClaims();
    void refreshWorkspace();
    void refreshConsensus();
}
if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initWorkbench);
    }
    else {
        initWorkbench();
    }
}
