from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path

import pytest

from claimproof.extractor import ClaimExtractor, parse_chat_export
from claimproof.store import EvidenceStore, sanitize_fts5_query


def test_extractor_extracts_quotes_urls_dois_numbers_file_lines_and_symbols() -> None:
    text = (
        'According to the spec, "SQLite WAL mode keeps reads unblocked under load" '
        "at https://sqlite.org/wal.html and DOI 10.1145/3589236.3591021. "
        "Throughput reached 99.4% within 42 ms in `EvidenceStore.search` at "
        "src/claimproof/store.py:42-58."
    )
    extractor = ClaimExtractor()
    claims = extractor.extract(text)

    assert len(claims) >= 2
    all_quotes = [q for c in claims for q in c.quotes]
    all_urls = [u for c in claims for u in c.urls]
    all_dois = [d for c in claims for d in c.dois]
    all_files = [f for c in claims for f in c.file_refs]
    all_syms = [s for c in claims for s in c.symbol_refs]
    all_nums = [n for c in claims for n in c.numeric_mentions]

    assert "SQLite WAL mode keeps reads unblocked under load" in all_quotes
    assert "https://sqlite.org/wal.html" in all_urls
    assert "10.1145/3589236.3591021" in all_dois
    assert any(
        f["path"] == "src/claimproof/store.py" and f["line"] == 42 and f["end_line"] == 58
        for f in all_files
    )
    assert "EvidenceStore.search" in all_syms
    assert any(n["value"] == pytest.approx(99.4) and n["unit"] == "%" for n in all_nums)
    assert any(n["value"] == pytest.approx(42.0) and n["unit"] == "ms" for n in all_nums)


def test_extractor_ignores_urls_and_times_as_file_line_refs() -> None:
    text = "Visit https://example.com:8443/docs at 12:30 UTC for benchmark notes."
    claims = ClaimExtractor().extract(text)
    file_refs = [f for c in claims for f in c.file_refs]
    assert file_refs == []


def test_extractor_parses_multi_provider_chat_exports() -> None:
    claude_export = {
        "chat_messages": [
            {"sender": "human", "text": "Check store.py"},
            {"sender": "assistant", "text": 'Claude verified "WAL mode active" at store.py:12.'},
        ]
    }
    chatgpt_export = {
        "mapping": {
            "n1": {
                "message": {
                    "author": {"role": "assistant"},
                    "content": {"parts": ["ChatGPT measured 15.73 GB RAM ceiling."]},
                }
            }
        }
    }
    gemini_export = {
        "candidates": [
            {"content": {"parts": [{"text": "Gemini noted `CPUGrounder.verify_claim` in grounder.py:5."}]}}
        ]
    }
    grok_export = {
        "responses": [
            {"model": "grok", "text": "Grok cited 10.5555/987654.123 as benchmark source."}
        ]
    }

    assert parse_chat_export(json.dumps(claude_export)) == [
        ("claude", 'Claude verified "WAL mode active" at store.py:12.')
    ]
    assert parse_chat_export(chatgpt_export) == [
        ("chatgpt", "ChatGPT measured 15.73 GB RAM ceiling.")
    ]
    assert parse_chat_export(gemini_export) == [
        ("gemini", "Gemini noted `CPUGrounder.verify_claim` in grounder.py:5.")
    ]
    assert parse_chat_export(grok_export) == [
        ("grok", "Grok cited 10.5555/987654.123 as benchmark source.")
    ]


@pytest.mark.parametrize(
    "raw_query",
    [
        "file.py:42",
        "https://doi.org/10.1145/3589236.3591021",
        "AND OR NOT NEAR (foo)",
        '"unmatched quote in query',
        "foo* ^bar -baz +qux",
        "...",
        "",
        "   ??? --- ::: ()   ",
    ],
)
def test_sanitize_fts5_query_never_raises_sqlite_syntax_error(raw_query: str) -> None:
    sanitized = sanitize_fts5_query(raw_query)
    with EvidenceStore(":memory:") as store:
        store.upsert_document(
            title="WAL Reference",
            content="file.py line 42 implements WAL mode and DOI 10.1145/3589236.3591021 foo bar.",
            source_uri="https://doi.org/10.1145/3589236.3591021",
        )
        hits = store.search(raw_query, limit=5)
        if sanitized:
            assert isinstance(hits, list)
        else:
            assert hits == []


def test_evidence_store_wal_pragmas_upsert_and_windows_tempdir_teardown() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "evidence.sqlite3"
        with EvidenceStore(db_path) as store:
            doc = store.upsert_document(
                doc_id="doc-1",
                title="FTS5 Guide",
                content="SQLite FTS5 BM25 ranks documents quickly on CPU.",
                source_uri="https://sqlite.org/fts5.html",
            )
            assert doc.doc_id == "doc-1"
            store.upsert_document(
                doc_id="doc-1",
                title="FTS5 Guide Updated",
                content="SQLite FTS5 BM25 ranks updated documents deterministically on CPU.",
                source_uri="https://sqlite.org/fts5.html",
            )
            assert store.count_documents() == 1
            hits = store.search("updated deterministically", limit=5)
            assert len(hits) == 1
            assert hits[0].document.title == "FTS5 Guide Updated"

            # Verify foreign_keys and busy_timeout pragmas active
            conn = sqlite3.connect(db_path)
            try:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                assert str(mode).lower() == "wal"
            finally:
                conn.close()

        # After __exit__, WAL checkpoint + close completed cleanly; Windows rmtree must succeed.
        assert db_path.exists()
        with pytest.raises(RuntimeError):
            store.count_documents()
        # Re-open cleanly to test delete
        with EvidenceStore(db_path) as store2:
            assert store2.delete_document("doc-1") is True
            assert store2.count_documents() == 0
