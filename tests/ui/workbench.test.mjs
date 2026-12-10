import assert from "node:assert/strict";
import test from "node:test";
import {
  auditWorkspaceClient,
  compareConsensusClient,
  isLiveModeEnabled,
  levenshtein,
  verifyClaimsClient
} from "../../web/engine.js";

test("verifyClaimsClient flags exact quote, misquote, and phantom URL accurately", () => {
  const aiText = [
    'SQLite WAL supports "concurrent readers alongside a single writer" reliably.',
    'An altered quote says "only one reader and zero writers" inside WAL.',
    "Details are listed at https://example.org/hallucinated-link-999."
  ].join("\n");
  const ref = "SQLite WAL provides concurrent readers alongside a single writer in local storage.";

  const summary = verifyClaimsClient(aiText, ref);
  assert.equal(summary.totalClaims, 3);
  assert.equal(summary.verifiedCount, 1);
  assert.equal(summary.misquotedCount, 1);
  assert.equal(summary.phantomCount, 1);
  assert.equal(summary.claims[0].status, "VERIFIED_EXACT");
  assert.equal(summary.claims[1].status, "MISQUOTED");
  assert.equal(summary.claims[2].status, "PHANTOM_CITATION");
});

test("auditWorkspaceClient detects valid lines, phantom files, and slopsquatted packages", () => {
  const cited = "Inspect src/a.py:2, src/missing.py:10, pip install reqeusts, and pip install pytest.";
  const manifest = 'dependencies = ["pytest"]';
  const index = "### src/a.py\nline1\ndef verify(): pass\n";

  const report = auditWorkspaceClient(cited, manifest, index);
  assert.equal(report.verifiedCount, 2);
  assert.equal(report.phantomCount, 1);
  assert.equal(report.slopsquatCount, 1);
  const statuses = report.items.map((item) => item.status);
  assert.ok(statuses.includes("VERIFIED"));
  assert.ok(statuses.includes("PHANTOM_SYMBOL"));
  assert.ok(statuses.includes("SLOPSQUAT_RISK"));
});

test("compareConsensusClient catches numeric and polarity contradictions across models", () => {
  const responses = [
    { model: "Claude", response: "ClaimProof runs locally on CPU under 640 MB RAM." },
    { model: "Gemini", response: "ClaimProof runs locally on CPU under 640 MB RAM." },
    { model: "ChatGPT", response: "ClaimProof cannot run locally on CPU without 20480 MB GPU VRAM." }
  ];
  const ref = "ClaimProof runs locally on CPU under 640 MB RAM.";
  const report = compareConsensusClient(responses, ref);
  assert.ok(report.totalTopics >= 1);
  assert.equal(report.contradictionCount, 1);
  assert.equal(report.rows[0].status, "CONTESTED_CONTRADICTION");
});

test("isLiveModeEnabled respects static default vs ?live=1 or injected meta", () => {
  assert.equal(isLiveModeEnabled("", false, false), false);
  assert.equal(isLiveModeEnabled("?live=1", false, false), true);
  assert.equal(isLiveModeEnabled("", true, false), true);
  assert.equal(isLiveModeEnabled("", false, true), true);
  assert.equal(levenshtein("requests", "reqeusts"), 2);
});
