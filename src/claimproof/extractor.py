"""Atomic claim, quote, URL/DOI, numeric metric, and file:line citation extractor."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from claimproof.models import ExtractedClaim

_URL_RE = re.compile(r"https?://[^\s)\]>\"']+")
_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
_QUOTE_DOUBLE_RE = re.compile(r'"([^"\n]{6,500})"')
_QUOTE_CURLY_RE = re.compile(r"\u201c([^\u201d\n]{6,500})\u201d")
_BLOCKQUOTE_RE = re.compile(r"^\s*>\s*(.+)$")
_CODE_EXTS = (
    "py|pyi|ts|tsx|js|jsx|mjs|cjs|go|rs|java|kt|c|cpp|h|hpp|rb|php|sh|ps1|"
    "md|txt|json|toml|yaml|yml|sql|html|css"
)
_FILE_LINE_RE = re.compile(
    rf"(?<![A-Za-z0-9_/:])"
    rf"((?:\.\.?/)?(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:{_CODE_EXTS}))"
    rf"(?::|#L)(\d+)(?:-(?:#?L?)(\d+))?\b"
)
_BACKTICK_SYMBOL_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_.]*(?:\(\))?)`")
_QUALIFIED_SYMBOL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*)\b")
_FILE_EXT_SUFFIXES = frozenset(
    {
        ".py",
        ".pyi",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".go",
        ".rs",
        ".java",
        ".md",
        ".json",
        ".toml",
        ".yaml",
        ".yml",
        ".sql",
        ".html",
        ".css",
        ".org",
        ".com",
        ".io",
        ".dev",
        ".net",
    }
)
_NUMERIC_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(-?\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?:\s*(%|(?:percent|ms|s|sec|seconds?|gb|mb|kb|tb|bytes?|x|times|hz|mhz|ghz|fps|mbps)\b))?",
    re.IGNORECASE,
)

_UNIT_ALIASES: dict[str, str] = {
    "percent": "%",
    "sec": "s",
    "second": "s",
    "seconds": "s",
    "byte": "bytes",
    "times": "x",
}


def _normalize_unit(raw_unit: str | None) -> str:
    if not raw_unit:
        return ""
    lowered = raw_unit.strip().lower()
    return _UNIT_ALIASES.get(lowered, lowered)


def extract_numeric_mentions(
    text: str,
    *,
    mask_spans: list[tuple[int, int]] | None = None,
) -> list[dict[str, Any]]:
    """Extract numeric quantities and normalized units from text."""
    spans = mask_spans or []
    mentions: list[dict[str, Any]] = []
    for match in _NUMERIC_RE.finditer(text):
        start, end = match.span()
        if any(s <= start < e or s < end <= e for s, e in spans):
            continue
        num_str = match.group(1).replace(",", "")
        try:
            val = float(num_str)
        except ValueError:
            continue
        unit = _normalize_unit(match.group(2))
        mentions.append(
            {
                "raw": match.group(0).strip(),
                "value": val,
                "unit": unit,
            }
        )
    return mentions


def _extract_gemini_text(candidate: dict[str, Any]) -> str:
    content = candidate.get("content")
    if isinstance(content, dict):
        parts = content.get("parts")
        if isinstance(parts, list):
            texts = [str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("text")]
            return "\n".join(texts).strip()
    if isinstance(candidate.get("text"), str):
        return str(candidate["text"]).strip()
    return ""


def parse_chat_export(data: str | dict[str, Any] | list[Any]) -> list[tuple[str, str]]:
    """Normalize Claude, ChatGPT, Gemini, Grok, or generic JSON chat exports into (model, text)."""
    parsed: Any = data
    if isinstance(data, str):
        stripped = data.strip()
        if not stripped.startswith(("{", "[")):
            return []
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError:
            return []

    turns: list[tuple[str, str]] = []
    if isinstance(parsed, list):
        for item in parsed:
            if isinstance(item, dict):
                model = str(
                    item.get("model") or item.get("sender") or item.get("role") or "assistant"
                )
                text = str(item.get("text") or item.get("content") or "").strip()
                if text and model.lower() not in {"human", "user", "system"}:
                    turns.append((model.lower(), text))
        return turns

    if not isinstance(parsed, dict):
        return []

    # 1. Claude chat_messages export
    if isinstance(parsed.get("chat_messages"), list):
        for msg in parsed["chat_messages"]:
            if not isinstance(msg, dict):
                continue
            sender = str(msg.get("sender") or msg.get("role") or "").lower()
            if sender in {"human", "user", "system"}:
                continue
            model = str(msg.get("model") or "claude").lower()
            text = str(msg.get("text") or "").strip()
            if not text and isinstance(msg.get("content"), list):
                text = "\n".join(
                    str(blk.get("text", ""))
                    for blk in msg["content"]
                    if isinstance(blk, dict) and blk.get("type") == "text"
                ).strip()
            if text:
                turns.append((model, text))
        if turns:
            return turns

    # 2. ChatGPT mapping tree export
    if isinstance(parsed.get("mapping"), dict):
        for node in parsed["mapping"].values():
            if not isinstance(node, dict):
                continue
            msg = node.get("message")
            if not isinstance(msg, dict):
                continue
            author = msg.get("author") or {}
            role = str(author.get("role") or "").lower() if isinstance(author, dict) else ""
            if role not in {"assistant", "model", "chatgpt"}:
                continue
            content = msg.get("content")
            text = ""
            if isinstance(content, dict) and isinstance(content.get("parts"), list):
                text = "\n".join(str(p) for p in content["parts"] if isinstance(p, str)).strip()
            elif isinstance(content, str):
                text = content.strip()
            if text:
                model = str(msg.get("metadata", {}).get("model_slug") or "chatgpt").lower()
                if "gpt" in model:
                    model = "chatgpt"
                turns.append((model, text))
        if turns:
            return turns

    # 3. Gemini candidates / turns export
    if isinstance(parsed.get("candidates"), list):
        for cand in parsed["candidates"]:
            if isinstance(cand, dict):
                text = _extract_gemini_text(cand)
                if text:
                    turns.append(("gemini", text))
        if turns:
            return turns

    # 4. Grok / generic responses or messages export
    for key in ("responses", "messages", "conversations"):
        items = parsed.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or item.get("sender") or "").lower()
            if role in {"user", "human", "system"}:
                continue
            model = str(item.get("model") or parsed.get("model") or "assistant").lower()
            text = str(item.get("text") or item.get("content") or "").strip()
            if not text and isinstance(item.get("parts"), list):
                text = "\n".join(
                    str(p.get("text", p)) if isinstance(p, dict) else str(p) for p in item["parts"]
                ).strip()
            if text:
                turns.append((model, text))
        if turns:
            return turns

    # 5. Simple model->text map: {"claude": "...", "gemini": "..."}
    for key, val in parsed.items():
        if isinstance(val, str) and val.strip():
            turns.append((str(key).lower(), val.strip()))
    return turns


def _split_sentences(text: str) -> list[tuple[int, str]]:
    """Split prose/Markdown into (line_number, sentence_text) preserving quotes and URLs."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    is_diff = any(
        ln.startswith(("diff --git ", "+++ ", "--- ", "@@ ")) for ln in lines[:20]
    )

    units: list[tuple[int, str]] = []
    in_fence = False
    for idx, raw_line in enumerate(lines, start=1):
        line = raw_line
        if is_diff:
            if line.startswith(("diff --git ", "+++ ", "--- ", "@@ ", "-")):
                continue
            if line.startswith("+"):
                line = line[1:]
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not stripped:
            continue

        bq = _BLOCKQUOTE_RE.match(stripped)
        if bq:
            units.append((idx, f'"{bq.group(1).strip()}"'))
            continue

        # Strip markdown bullet / heading prefixes
        cleaned = re.sub(r"^(?:#{1,6}\s+|[-*+]\s+|\d+\.\s+)", "", stripped).strip()
        if not cleaned:
            continue

        # Scan for sentence boundaries outside quotes
        buf: list[str] = []
        in_quote = False
        n = len(cleaned)
        i = 0
        while i < n:
            ch = cleaned[i]
            buf.append(ch)
            if ch in ('"', "\u201c", "\u201d"):
                in_quote = not in_quote
            elif (
                ch in ".!?"
                and not in_quote
                and i + 1 < n
                and cleaned[i + 1].isspace()
            ):
                rest = cleaned[i + 1 :].lstrip()
                if rest and (rest[0].isupper() or rest[0] in ('"', "\u201c", "`")):
                    sent = "".join(buf).strip()
                    if sent:
                        units.append((idx, sent))
                    buf = []
                    i += 1
                    while i < n and cleaned[i].isspace():
                        i += 1
                    continue
            i += 1
        tail = "".join(buf).strip()
        if tail:
            units.append((idx, tail))

    return units


class ClaimExtractor:
    """Extracts atomic claims, quotes, URLs/DOIs, numbers, file:line refs, and symbols."""

    def extract(
        self,
        text_or_data: str | dict[str, Any] | list[Any],
        source_model: str | None = None,
    ) -> list[ExtractedClaim]:
        if isinstance(text_or_data, (dict, list)):
            turns = parse_chat_export(text_or_data)
            claims: list[ExtractedClaim] = []
            for model, text in turns:
                claims.extend(self._extract_plain(text, source_model=source_model or model))
            return claims

        if isinstance(text_or_data, str) and text_or_data.lstrip().startswith(("{", "[")):
            turns = parse_chat_export(text_or_data)
            if turns:
                claims = []
                for model, text in turns:
                    claims.extend(self._extract_plain(text, source_model=source_model or model))
                return claims

        return self._extract_plain(str(text_or_data), source_model=source_model)

    def _extract_plain(self, text: str, source_model: str | None = None) -> list[ExtractedClaim]:
        claims: list[ExtractedClaim] = []
        seen_ids: set[str] = set()
        for line_no, sent in _split_sentences(text):
            if len(sent) < 4:
                continue

            quotes: list[str] = []
            for pat in (_QUOTE_DOUBLE_RE, _QUOTE_CURLY_RE):
                for m in pat.finditer(sent):
                    q = m.group(1).strip()
                    if q and q not in quotes:
                        quotes.append(q)

            mask_spans: list[tuple[int, int]] = []
            urls: list[str] = []
            for m in _URL_RE.finditer(sent):
                raw_url = m.group(0).rstrip(".,;:!?")
                if raw_url and raw_url not in urls:
                    urls.append(raw_url)
                mask_spans.append(m.span())

            dois: list[str] = []
            for m in _DOI_RE.finditer(sent):
                raw_doi = m.group(1).rstrip(".,;:!?)")
                if raw_doi and raw_doi not in dois:
                    dois.append(raw_doi)
                mask_spans.append(m.span())

            file_refs: list[dict[str, Any]] = []
            for m in _FILE_LINE_RE.finditer(sent):
                s, e = m.span()
                if any(us <= s < ue for us, ue in mask_spans):
                    continue
                path_val = m.group(1)
                start_line = int(m.group(2))
                end_line = int(m.group(3)) if m.group(3) else None
                file_refs.append({"path": path_val, "line": start_line, "end_line": end_line})
                mask_spans.append((s, e))

            symbol_refs: list[str] = []
            for m in _BACKTICK_SYMBOL_RE.finditer(sent):
                sym = m.group(1).rstrip("()")
                if (
                    sym
                    and not any(sym.endswith(ext) for ext in _FILE_EXT_SUFFIXES)
                    and sym not in symbol_refs
                ):
                    symbol_refs.append(sym)
            for m in _QUALIFIED_SYMBOL_RE.finditer(sent):
                s, _ = m.span()
                if any(us <= s < ue for us, ue in mask_spans):
                    continue
                sym = m.group(1)
                if any(sym.lower().endswith(ext) for ext in _FILE_EXT_SUFFIXES):
                    continue
                if sym not in symbol_refs:
                    symbol_refs.append(sym)

            numeric_mentions = extract_numeric_mentions(sent, mask_spans=mask_spans)

            if quotes:
                kind = "quote"
            elif file_refs or symbol_refs:
                kind = "file_line" if file_refs else "symbol"
            elif urls or dois:
                kind = "url_doi"
            elif numeric_mentions:
                kind = "numeric"
            else:
                kind = "assertion"

            digest = hashlib.sha256(
                f"{source_model or ''}:{line_no}:{sent}".encode()
            ).hexdigest()[:10]
            claim_id = f"clm_{digest}"
            if claim_id in seen_ids:
                claim_id = f"{claim_id}_{len(claims)}"
            seen_ids.add(claim_id)

            claims.append(
                ExtractedClaim(
                    claim_id=claim_id,
                    text=sent,
                    kind=kind,
                    quotes=quotes,
                    urls=urls,
                    dois=dois,
                    numeric_mentions=numeric_mentions,
                    file_refs=file_refs,
                    symbol_refs=symbol_refs,
                    source_model=source_model,
                    line_number=line_no,
                )
            )
        return claims


def pair_file_refs_and_symbols(text: str) -> list[tuple[str, int, str | None]]:
    """Pair each file:line citation in text with its adjacent symbol if present."""
    file_matches: list[tuple[str, int, int, int]] = []
    url_spans = [m.span() for m in _URL_RE.finditer(text)]
    for m in _FILE_LINE_RE.finditer(text):
        s, e = m.span()
        if any(us <= s < ue for us, ue in url_spans):
            continue
        file_matches.append((m.group(1), int(m.group(2)), s, e))
    if not file_matches:
        return []

    sym_matches: list[tuple[str, int, int]] = []
    occupied_spans: list[tuple[int, int]] = [(s, e) for _, _, s, e in file_matches] + url_spans
    for m in _BACKTICK_SYMBOL_RE.finditer(text):
        sym = m.group(1).rstrip("()")
        if sym and not any(sym.endswith(ext) for ext in _FILE_EXT_SUFFIXES):
            sym_matches.append((sym, m.start(), m.end()))
            occupied_spans.append(m.span())
    for m in _QUALIFIED_SYMBOL_RE.finditer(text):
        s, e = m.span()
        if any(os_s <= s < os_e or os_s < e <= os_e for os_s, os_e in occupied_spans):
            continue
        sym = m.group(1)
        if not any(sym.lower().endswith(ext) for ext in _FILE_EXT_SUFFIXES):
            sym_matches.append((sym, s, e))

    paired: list[tuple[str, int, str | None]] = []
    for idx, (fpath, line_no, f_start, f_end) in enumerate(file_matches):
        prev_end = file_matches[idx - 1][3] if idx > 0 else 0
        next_start = file_matches[idx + 1][2] if idx + 1 < len(file_matches) else len(text)
        local_syms = [
            sym
            for sym, s_start, s_end in sym_matches
            if prev_end <= s_start
            and s_end <= next_start
            and (abs(f_start - s_end) <= 60 or abs(s_start - f_end) <= 60)
        ]
        if local_syms:
            for sym in local_syms:
                paired.append((fpath, line_no, sym))
        else:
            paired.append((fpath, line_no, None))
    return paired


def extract_claims(
    text_or_data: str | dict[str, Any] | list[Any],
    source_model: str | None = None,
) -> list[ExtractedClaim]:
    """Convenience function extracting claims with default ClaimExtractor."""
    return ClaimExtractor().extract(text_or_data, source_model=source_model)
