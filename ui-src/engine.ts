export type ClaimStatus =
  | "VERIFIED_EXACT"
  | "PARAPHRASE_WEAK"
  | "MISQUOTED"
  | "UNSUPPORTED"
  | "PHANTOM_CITATION";

export type ConsensusStatus =
  | "CONSENSUS_SUPPORTED"
  | "CONTESTED_CONTRADICTION"
  | "LONE_UNSUPPORTED"
  | "GROUNDED_VERIFIED";

export interface ClaimEvaluation {
  id: string;
  text: string;
  kind: "quote" | "citation" | "metric" | "statement";
  status: ClaimStatus;
  score: number;
  citationRef: string;
  bestEvidenceSnippet: string;
  quoteOffset: string;
  reason: string;
}

export interface VerifySummary {
  totalClaims: number;
  verifiedCount: number;
  paraphraseCount: number;
  misquotedCount: number;
  unsupportedCount: number;
  phantomCount: number;
  groundedRatePct: number;
  claims: ClaimEvaluation[];
}

export interface WorkspaceAuditItem {
  citation: string;
  filePath: string;
  line: number | null;
  symbol: string;
  kind: "symbol" | "package" | "file_line";
  status: "VERIFIED" | "PHANTOM_SYMBOL" | "MISSING_LINE" | "SLOPSQUAT_RISK" | "UNDECLARED_DEP";
  detail: string;
}

export interface WorkspaceAuditReport {
  totalChecks: number;
  verifiedCount: number;
  phantomCount: number;
  slopsquatCount: number;
  items: WorkspaceAuditItem[];
}

export interface ModelResponseInput {
  model: string;
  response: string;
}

export interface ConsensusRow {
  topic: string;
  modelsAgreeing: string[];
  modelsDissenting: string[];
  status: ConsensusStatus;
  summary: string;
  evidenceNote: string;
}

export interface ConsensusReport {
  totalTopics: number;
  consensusScorePct: number;
  contradictionCount: number;
  loneClaimCount: number;
  rows: ConsensusRow[];
}

const KNOWN_SAFE_PACKAGES: ReadonlySet<string> = new Set([
  "pytest",
  "ruff",
  "mypy",
  "requests",
  "numpy",
  "pandas",
  "fastapi",
  "pydantic",
  "sqlite3",
  "typescript",
  "eslint",
  "playwright",
  "transformers",
  "gradio"
]);

const STOP_WORDS: ReadonlySet<string> = new Set([
  "the",
  "and",
  "for",
  "with",
  "that",
  "this",
  "from",
  "into",
  "are",
  "was",
  "were",
  "have",
  "has",
  "will",
  "can",
  "only",
  "without",
  "under",
  "over",
  "using",
  "used"
]);

export function normalizeWhitespace(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

export function tokenize(text: string): string[] {
  const raw = text.toLowerCase().match(/[a-z0-9_.:/-]{2,}/g) ?? [];
  return raw
    .filter((tok) => !STOP_WORDS.has(tok))
    .map((tok) => (tok.length > 4 && tok.endsWith("s") && !tok.endsWith("ss") ? tok.slice(0, -1) : tok));
}

export function levenshtein(a: string, b: string): number {
  const left = a.toLowerCase();
  const right = b.toLowerCase();
  const m = left.length;
  const n = right.length;
  const dp: number[][] = Array.from({ length: m + 1 }, () => Array<number>(n + 1).fill(0));
  for (let i = 0; i <= m; i += 1) {
    dp[i][0] = i;
  }
  for (let j = 0; j <= n; j += 1) {
    dp[0][j] = j;
  }
  for (let i = 1; i <= m; i += 1) {
    for (let j = 1; j <= n; j += 1) {
      const cost = left[i - 1] === right[j - 1] ? 0 : 1;
      dp[i][j] = Math.min(
        dp[i - 1][j] + 1,
        dp[i][j - 1] + 1,
        dp[i - 1][j - 1] + cost
      );
    }
  }
  return dp[m][n];
}

export function isLiveModeEnabled(search: string, hasLiveMeta: boolean, liveFlag: boolean): boolean {
  if (liveFlag || hasLiveMeta) {
    return true;
  }
  const params = new URLSearchParams(search);
  return params.get("live") === "1";
}

function extractSentences(markdownText: string): string[] {
  const cleaned = markdownText.replace(/\r\n/g, "\n").trim();
  if (!cleaned) {
    return [];
  }
  const lines = cleaned.split(/\n+/).map((line) => line.replace(/^[-*#>\s]+/, "").trim());
  const chunks: string[] = [];
  for (const line of lines) {
    if (!line) {
      continue;
    }
    const parts = line.split(/(?<=[.!?])\s+(?=[A-Z0-9"`])/).map((p) => p.trim());
    for (const part of parts) {
      if (part.length >= 12) {
        chunks.push(part);
      }
    }
  }
  return chunks.slice(0, 32);
}

function extractQuotedSpan(sentence: string): string | null {
  const match = sentence.match(/"([^"]{8,240})"/);
  return match ? match[1] : null;
}

function extractCitationMarker(sentence: string): string {
  const urlMatch = sentence.match(/https?:\/\/[^\s)>]+/i);
  if (urlMatch) {
    return urlMatch[0];
  }
  const fileMatch = sentence.match(/[A-Za-z0-9_./-]+\.[A-Za-z]{1,6}:\d+/);
  if (fileMatch) {
    return fileMatch[0];
  }
  return "inline-prose";
}

function scoreOverlap(claimTokens: string[], docTokens: string[]): number {
  if (claimTokens.length === 0 || docTokens.length === 0) {
    return 0;
  }
  const docSet = new Set(docTokens);
  let hits = 0;
  for (const tok of claimTokens) {
    if (docSet.has(tok)) {
      hits += 1;
    }
  }
  return hits / claimTokens.length;
}

export function verifyClaimsClient(aiResponse: string, referenceDocsText: string): VerifySummary {
  const sentences = extractSentences(aiResponse);
  const docs = referenceDocsText
    .split(/\n-{3,}\n|\n{2,}/)
    .map((block) => block.trim())
    .filter((block) => block.length > 0);
  const normalizedDocs = docs.map((d) => normalizeWhitespace(d));
  const docTokensList = docs.map((d) => tokenize(d));
  const allUrls = new Set((referenceDocsText.match(/https?:\/\/[^\s)>]+/gi) ?? []).map((u) => u.toLowerCase()));

  const claims: ClaimEvaluation[] = sentences.map((sentence, idx) => {
    const id = `CLM-${String(idx + 1).padStart(3, "0")}`;
    const quote = extractQuotedSpan(sentence);
    const citationRef = extractCitationMarker(sentence);

    if (citationRef.startsWith("http") && !allUrls.has(citationRef.toLowerCase())) {
      return {
        id,
        text: sentence,
        kind: "citation",
        status: "PHANTOM_CITATION",
        score: 0.08,
        citationRef,
        bestEvidenceSnippet: "Cited URL does not appear in local reference corpus.",
        quoteOffset: "none",
        reason: "Unresolved external URL citation."
      };
    }

    if (quote !== null) {
      const normQuote = normalizeWhitespace(quote);
      for (let dIdx = 0; dIdx < normalizedDocs.length; dIdx += 1) {
        const pos = normalizedDocs[dIdx].indexOf(normQuote);
        if (pos >= 0) {
          return {
            id,
            text: sentence,
            kind: "quote",
            status: "VERIFIED_EXACT",
            score: 1.0,
            citationRef,
            bestEvidenceSnippet: normalizedDocs[dIdx].slice(Math.max(0, pos - 24), pos + normQuote.length + 40),
            quoteOffset: `doc[${dIdx + 1}]@${pos}:${pos + normQuote.length}`,
            reason: "Exact verbatim quote offset verified in reference evidence."
          };
        }
      }
      const quoteToks = tokenize(quote);
      const sentenceToks = tokenize(sentence);
      let bestRatio = 0;
      let bestDoc = "No matching passage found in evidence corpus.";
      for (let dIdx = 0; dIdx < docs.length; dIdx += 1) {
        const qRatio = scoreOverlap(quoteToks, docTokensList[dIdx]);
        const sRatio = scoreOverlap(sentenceToks, docTokensList[dIdx]);
        const combined = Math.max(qRatio, sRatio);
        if (combined > bestRatio) {
          bestRatio = combined;
          bestDoc = normalizedDocs[dIdx].slice(0, 180);
        }
      }
      return {
        id,
        text: sentence,
        kind: "quote",
        status: bestRatio >= 0.3 ? "MISQUOTED" : "UNSUPPORTED",
        score: Number(bestRatio.toFixed(2)),
        citationRef,
        bestEvidenceSnippet: bestDoc,
        quoteOffset: "mismatch",
        reason:
          bestRatio >= 0.3
            ? "Quoted text diverges from verbatim wording in nearest source."
            : "Quoted passage absent from local reference corpus."
      };
    }

    const claimTokens = tokenize(sentence);
    let bestScore = 0;
    let bestSnippet = "No supporting reference passage indexed.";
    for (let dIdx = 0; dIdx < docs.length; dIdx += 1) {
      const ratio = scoreOverlap(claimTokens, docTokensList[dIdx]);
      if (ratio > bestScore) {
        bestScore = ratio;
        bestSnippet = normalizedDocs[dIdx].slice(0, 190);
      }
    }

    let status: ClaimStatus = "UNSUPPORTED";
    let reason = "Low lexical overlap with provided reference evidence.";
    if (bestScore >= 0.65) {
      status = "VERIFIED_EXACT";
      reason = "Strong lexical & key-term grounding in local evidence.";
    } else if (bestScore >= 0.35) {
      status = "PARAPHRASE_WEAK";
      reason = "Partial topical overlap; review phrasing and numbers manually.";
    }

    return {
      id,
      text: sentence,
      kind: /\d/.test(sentence) ? "metric" : "statement",
      status,
      score: Number(bestScore.toFixed(2)),
      citationRef,
      bestEvidenceSnippet: bestSnippet,
      quoteOffset: "span-aligned",
      reason
    };
  });

  const verifiedCount = claims.filter((c) => c.status === "VERIFIED_EXACT").length;
  const paraphraseCount = claims.filter((c) => c.status === "PARAPHRASE_WEAK").length;
  const misquotedCount = claims.filter((c) => c.status === "MISQUOTED").length;
  const unsupportedCount = claims.filter((c) => c.status === "UNSUPPORTED").length;
  const phantomCount = claims.filter((c) => c.status === "PHANTOM_CITATION").length;
  const totalClaims = claims.length;
  const groundedRatePct =
    totalClaims === 0 ? 0 : Math.round(((verifiedCount + paraphraseCount * 0.5) / totalClaims) * 100);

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

export function auditWorkspaceClient(
  citedSummary: string,
  manifestText: string,
  sourceIndexText: string
): WorkspaceAuditReport {
  const items: WorkspaceAuditItem[] = [];
  const fileLineMatches = citedSummary.matchAll(/([A-Za-z0-9_./-]+\.(?:py|ts|js|go)):(\d+)/g);
  const indexedLines = new Map<string, string[]>();
  let currentFile = "src/claimproof/grounder.py";
  for (const rawLine of sourceIndexText.split(/\r?\n/)) {
    const header = rawLine.match(/^###\s+(.+)$/);
    if (header) {
      currentFile = header[1].trim();
      if (!indexedLines.has(currentFile)) {
        indexedLines.set(currentFile, []);
      }
      continue;
    }
    const list = indexedLines.get(currentFile) ?? [];
    list.push(rawLine);
    indexedLines.set(currentFile, list);
  }

  for (const match of fileLineMatches) {
    const filePath = match[1];
    const lineNum = Number.parseInt(match[2], 10);
    const lines = indexedLines.get(filePath);
    if (!lines) {
      items.push({
        citation: match[0],
        filePath,
        line: lineNum,
        symbol: "unknown",
        kind: "file_line",
        status: "PHANTOM_SYMBOL",
        detail: `File ${filePath} not found in workspace index.`
      });
    } else if (lineNum < 1 || lineNum > lines.length) {
      items.push({
        citation: match[0],
        filePath,
        line: lineNum,
        symbol: "out-of-range",
        kind: "file_line",
        status: "MISSING_LINE",
        detail: `Line ${lineNum} exceeds indexed file length (${lines.length} lines).`
      });
    } else {
      items.push({
        citation: match[0],
        filePath,
        line: lineNum,
        symbol: lines[lineNum - 1].trim().slice(0, 48) || "line",
        kind: "file_line",
        status: "VERIFIED",
        detail: `Verified line ${lineNum} inside ${filePath}.`
      });
    }
  }

  const declared = new Set(
    manifestText
      .toLowerCase()
      .split(/[\s,;"'[\]()]+/)
      .map((item) => item.trim())
      .filter((item) => item.length >= 2)
  );
  const pkgMatches = citedSummary.matchAll(/(?:pip install|npm install|import)\s+([a-zA-Z0-9_-]+)/g);
  for (const match of pkgMatches) {
    const pkg = match[1].toLowerCase();
    if (declared.has(pkg)) {
      items.push({
        citation: match[0],
        filePath: "manifest",
        line: null,
        symbol: pkg,
        kind: "package",
        status: "VERIFIED",
        detail: `Package '${pkg}' declared in local manifest.`
      });
      continue;
    }
    let nearestKnown: string | null = null;
    for (const safePkg of KNOWN_SAFE_PACKAGES) {
      const dist = levenshtein(pkg, safePkg);
      if (dist > 0 && dist <= 2) {
        nearestKnown = safePkg;
        break;
      }
    }
    items.push({
      citation: match[0],
      filePath: "manifest",
      line: null,
      symbol: pkg,
      kind: "package",
      status: nearestKnown ? "SLOPSQUAT_RISK" : "UNDECLARED_DEP",
      detail: nearestKnown
        ? `Possible slopsquatting typo '${pkg}' (edit distance <= 2 from '${nearestKnown}').`
        : `Package '${pkg}' is not declared in pyproject.toml or package.json.`
    });
  }

  const verifiedCount = items.filter((item) => item.status === "VERIFIED").length;
  const phantomCount = items.filter(
    (item) => item.status === "PHANTOM_SYMBOL" || item.status === "MISSING_LINE"
  ).length;
  const slopsquatCount = items.filter(
    (item) => item.status === "SLOPSQUAT_RISK" || item.status === "UNDECLARED_DEP"
  ).length;

  return {
    totalChecks: items.length,
    verifiedCount,
    phantomCount,
    slopsquatCount,
    items
  };
}

function hasNegation(text: string): boolean {
  return /\b(no|not|never|cannot|without|zero|false|disabled)\b/i.test(text);
}

function extractNumbers(text: string): string[] {
  return text.match(/\b\d+(?:\.\d+)?\b/g) ?? [];
}

export function compareConsensusClient(
  responses: ModelResponseInput[],
  referenceDocsText: string
): ConsensusReport {
  interface TopicBucket {
    anchor: string;
    tokens: string[];
    entries: Array<{ model: string; sentence: string; numbers: string[]; negated: boolean }>;
  }

  const buckets: TopicBucket[] = [];
  for (const entry of responses) {
    const sentences = extractSentences(entry.response);
    for (const sentence of sentences) {
      const toks = tokenize(sentence);
      if (toks.length === 0) {
        continue;
      }
      let matched: TopicBucket | null = null;
      for (const bucket of buckets) {
        if (scoreOverlap(toks, bucket.tokens) >= 0.35) {
          matched = bucket;
          break;
        }
      }
      const item = {
        model: entry.model,
        sentence,
        numbers: extractNumbers(sentence),
        negated: hasNegation(sentence)
      };
      if (matched) {
        matched.entries.push(item);
      } else {
        buckets.push({
          anchor: sentence,
          tokens: toks,
          entries: [item]
        });
      }
    }
  }

  const refTokens = tokenize(referenceDocsText);
  const rows: ConsensusRow[] = buckets.map((bucket) => {
    const models = Array.from(new Set(bucket.entries.map((e) => e.model)));
    const negFlags = new Set(bucket.entries.map((e) => e.negated));
    const numSets = new Set(bucket.entries.map((e) => e.numbers.join(",")).filter((s) => s.length > 0));
    const groundedScore = scoreOverlap(bucket.tokens, refTokens);

    let status: ConsensusStatus = "CONSENSUS_SUPPORTED";
    let summary = "Models agree on this claim.";
    let modelsAgreeing = models;
    let modelsDissenting: string[] = [];

    if (negFlags.size > 1 || numSets.size > 1) {
      status = "CONTESTED_CONTRADICTION";
      summary =
        negFlags.size > 1
          ? "Polarity contradiction detected across model outputs."
          : "Numeric metric mismatch across model responses.";
      const primary = bucket.entries[0];
      modelsAgreeing = bucket.entries
        .filter((e) => e.negated === primary.negated && e.numbers.join(",") === primary.numbers.join(","))
        .map((e) => e.model);
      modelsDissenting = models.filter((m) => !modelsAgreeing.includes(m));
    } else if (models.length === 1 && groundedScore < 0.45) {
      status = "LONE_UNSUPPORTED";
      summary = `Only ${models[0]} reported this claim without corroboration or source overlap.`;
    } else if (groundedScore >= 0.55) {
      status = "GROUNDED_VERIFIED";
      summary = `Corroborated across ${models.length} model(s) and local reference evidence.`;
    }

    return {
      topic: bucket.anchor.slice(0, 120),
      modelsAgreeing: Array.from(new Set(modelsAgreeing)),
      modelsDissenting: Array.from(new Set(modelsDissenting)),
      status,
      summary,
      evidenceNote: `Evidence overlap ${(groundedScore * 100).toFixed(0)}%`
    };
  });

  const contradictionCount = rows.filter((r) => r.status === "CONTESTED_CONTRADICTION").length;
  const loneClaimCount = rows.filter((r) => r.status === "LONE_UNSUPPORTED").length;
  const agreedCount = rows.filter(
    (r) => r.status === "CONSENSUS_SUPPORTED" || r.status === "GROUNDED_VERIFIED"
  ).length;
  const consensusScorePct = rows.length === 0 ? 0 : Math.round((agreedCount / rows.length) * 100);

  return {
    totalTopics: rows.length,
    consensusScorePct,
    contradictionCount,
    loneClaimCount,
    rows
  };
}
