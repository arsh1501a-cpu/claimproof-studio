"""Optional Hugging Face ZeroGPU / Gradio NLI entailment scorer for ClaimProof bundles."""

from __future__ import annotations

import json
import os
from typing import Any

DEFAULT_NLI_MODEL = "MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli"


def _lexical_fallback_entailment(premise: str, hypothesis: str) -> dict[str, Any]:
    """Deterministic CPU fallback when transformers/torch are not installed."""
    p_tokens = {tok.strip(".,;:!?\"'()[]{}").lower() for tok in premise.split() if len(tok) > 2}
    h_tokens = {tok.strip(".,;:!?\"'()[]{}").lower() for tok in hypothesis.split() if len(tok) > 2}
    if not h_tokens:
        return {"label": "NEUTRAL", "score": 0.0, "engine": "lexical_fallback"}
    overlap = len(p_tokens & h_tokens) / max(len(h_tokens), 1)
    if overlap >= 0.55:
        label = "ENTAILMENT"
    elif overlap >= 0.25:
        label = "NEUTRAL"
    else:
        label = "CONTRADICTION"
    return {
        "label": label,
        "score": round(min(max(overlap, 0.0), 1.0), 4),
        "engine": "lexical_fallback",
    }


class CloudNLIScorer:
    """Lazy-loading NLI entailment wrapper for optional cloud GPU runtimes."""

    def __init__(self, model_name: str = DEFAULT_NLI_MODEL) -> None:
        self.model_name = model_name
        self._pipeline: Any = None

    def _ensure_pipeline(self) -> Any:
        if self._pipeline is not None:
            return self._pipeline
        try:
            from transformers import pipeline  # type: ignore[import-not-found]
        except ImportError:
            return None
        self._pipeline = pipeline("text-classification", model=self.model_name, top_k=None)
        return self._pipeline

    def score_pair(self, premise: str, hypothesis: str) -> dict[str, Any]:
        """Score whether a retrieved evidence passage entails an AI-generated claim."""
        pipe = self._ensure_pipeline()
        if pipe is None:
            return _lexical_fallback_entailment(premise, hypothesis)
        result = pipe({"text": premise, "text_pair": hypothesis})
        rows = result[0] if isinstance(result, list) and result and isinstance(result[0], list) else result
        best = max(rows, key=lambda item: float(item.get("score", 0.0)))
        return {
            "label": str(best.get("label", "NEUTRAL")).upper(),
            "score": round(float(best.get("score", 0.0)), 4),
            "engine": self.model_name,
        }

    def score_bundle(self, bundle_json: str) -> dict[str, Any]:
        """Score all claim-evidence pairs in an exported ClaimProof JSON verification report."""
        payload = json.loads(bundle_json) if bundle_json.strip() else {}
        claims = payload.get("claims", []) if isinstance(payload, dict) else []
        scored: list[dict[str, Any]] = []
        for item in claims:
            if not isinstance(item, dict):
                continue
            claim_text = str(item.get("text", "")).strip()
            evidence_text = str(item.get("best_evidence_snippet", "")).strip()
            if not claim_text:
                continue
            nli = self.score_pair(evidence_text, claim_text)
            scored.append(
                {
                    "claim_id": item.get("id", ""),
                    "claim": claim_text,
                    "local_status": item.get("status", "UNKNOWN"),
                    "nli_label": nli["label"],
                    "nli_score": nli["score"],
                    "engine": nli["engine"],
                }
            )
        return {"count": len(scored), "results": scored}


def build_gradio_app() -> Any:
    """Create a Gradio Blocks UI when gradio is installed in a cloud Space."""
    import gradio as gr  # type: ignore[import-not-found]

    scorer = CloudNLIScorer()

    def _run_score(bundle_text: str) -> str:
        try:
            report = scorer.score_bundle(bundle_text)
            return json.dumps(report, indent=2)
        except Exception as exc:
            return json.dumps({"error": str(exc)}, indent=2)

    with gr.Blocks(title="ClaimProof Studio Cloud NLI Companion") as demo:
        gr.Markdown("# ClaimProof Studio — Optional NLI Entailment Companion")
        gr.Markdown(
            "Paste an exported JSON verification bundle from ClaimProof Studio to run optional "
            "DeBERTa-v3 semantic entailment scoring."
        )
        bundle_in = gr.Code(label="ClaimProof JSON Bundle", language="json")
        run_btn = gr.Button("Score Entailment", variant="primary")
        out_json = gr.Code(label="NLI Entailment Report", language="json")
        run_btn.click(fn=_run_score, inputs=[bundle_in], outputs=[out_json])
    return demo


if __name__ == "__main__":
    app = build_gradio_app()
    port = int(os.environ.get("PORT", "7860"))
    app.launch(server_name="127.0.0.1", server_port=port)
