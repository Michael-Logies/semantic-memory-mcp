"""Tests für die Notizlängen-Sicherung (v1.0.9).

Referenz: Forschungs-Praxis (logies.de/memory-server-research.html) — übergroße
Notizen zu Kurzversion + Datei-Verweis reduzieren; Hard-Limit weist ab,
Soft-Limit warnt.
"""
import importlib.util
import os
import sqlite3
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "memory_server.py"
MAX_CHARS = 200
SOFT_CHARS = 100

SCHEMA = """
CREATE TABLE notes (
    id INTEGER PRIMARY KEY,
    content TEXT,
    tags TEXT,
    source TEXT,
    created_at TEXT,
    "key" TEXT
);
CREATE VIRTUAL TABLE notes_fts USING fts5(content, key);
"""


def load_module(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_NOTE_MAX_CHARS", str(MAX_CHARS))
    monkeypatch.setenv("MEMORY_NOTE_SOFT_CHARS", str(SOFT_CHARS))
    spec = importlib.util.spec_from_file_location("ms_under_test", MODULE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    dbfile = tmp_path / "test-memory.db"
    conn = sqlite3.connect(dbfile)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()

    def _open_db():
        # Frische Verbindung je Aufruf — die Handler schliessen sie via closing() selbst.
        conn = sqlite3.connect(dbfile)
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(mod, "_get_db", _open_db)
    monkeypatch.setattr(mod, "_reembed_note_chunks", lambda *a, **k: None)
    monkeypatch.setattr(mod, "_zsync_lazy_check", lambda: None)
    return mod


def test_store_rejects_over_hard_limit(tmp_path, monkeypatch):
    mod = load_module(tmp_path, monkeypatch)
    result = mod.memory_store("X" * (MAX_CHARS + 50), tags="t", source="s")
    assert "error" in result
    assert result["length"] == MAX_CHARS + 50
    assert "memory-server-research" in result["error"]
    with sqlite3.connect(tmp_path / "test-memory.db") as db:
        assert db.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0


def test_store_soft_warning_between_limits(tmp_path, monkeypatch):
    mod = load_module(tmp_path, monkeypatch)
    result = mod.memory_store("M" * (SOFT_CHARS + 20))
    assert "id" in result
    assert "error" not in result
    assert "warning" in result and str(SOFT_CHARS) in result["warning"]


def test_store_small_note_clean(tmp_path, monkeypatch):
    mod = load_module(tmp_path, monkeypatch)
    result = mod.memory_store("kurze Notiz")
    assert "id" in result and "warning" not in result and "error" not in result


def test_update_rejects_oversized_content(tmp_path, monkeypatch):
    mod = load_module(tmp_path, monkeypatch)
    ok = mod.memory_store("kleine Basis-Notiz")
    result = mod.memory_update(note_id=ok["id"], content="Y" * (MAX_CHARS + 1))
    assert "error" in result
    with sqlite3.connect(tmp_path / "test-memory.db") as db:
        assert db.execute("SELECT content FROM notes WHERE id=?", (ok["id"],)).fetchone()[0] == "kleine Basis-Notiz"


def test_update_tags_only_passes_without_length_check(tmp_path, monkeypatch):
    mod = load_module(tmp_path, monkeypatch)
    ok = mod.memory_store("kleine Basis-Notiz")
    result = mod.memory_update(note_id=ok["id"], tags="neu")
    assert result["tags"] == "neu" and "error" not in result


def test_boundaries_exact(tmp_path, monkeypatch):
    mod = load_module(tmp_path, monkeypatch)
    r_hard = mod._note_length_violation("a" * (MAX_CHARS + 1))
    assert r_hard is not None
    assert mod._note_length_violation("a" * MAX_CHARS) is None  # genau am Limit = ok
    assert mod._note_soft_warning(SOFT_CHARS + 1)
