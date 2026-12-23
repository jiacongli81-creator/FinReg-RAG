"""Persistent administrator sessions and model selections (stored under data/)."""
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from .config import settings
from .auth_store import create_user, login, session_user, logout, password_hash

PATH = Path(os.getenv('MODEL_CONTROL_PATH', str(settings.database_path.parent / 'model_control.db')))
MODEL_LOCK = threading.RLock()


@contextmanager
def connection():
    conn = sqlite3.connect(PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_control():
    PATH.parent.mkdir(parents=True, exist_ok=True)
    with connection() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS models (id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL CHECK(kind IN ('embedding','reranker','llm')),
            provider TEXT NOT NULL, name TEXT NOT NULL, base_url TEXT NOT NULL DEFAULT '',
            credential_env TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 0,
            UNIQUE(kind,provider,name,base_url));
        CREATE TABLE IF NOT EXISTS model_events (id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL, old_model INTEGER, new_model INTEGER NOT NULL,
            username TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        """)
        defaults = [
            ('embedding', settings.embedding_provider, settings.embedding_model, settings.embedding_base_url, ''),
            ('reranker', 'fastembed', settings.rerank_model, '', ''),
            ('llm', settings.llm_provider, settings.llm_model or 'mock', settings.llm_base_url, 'LLM_API_KEY'),
        ]
        for kind, provider, name, url, secret_env in defaults:
            if not db.execute('SELECT 1 FROM models WHERE kind=?', (kind,)).fetchone():
                db.execute('INSERT INTO models(kind,provider,name,base_url,credential_env,active) VALUES(?,?,?,?,?,1)',
                           (kind, provider, name, url, secret_env))


def models(kind: str | None = None) -> list[dict]:
    with connection() as db:
        rows = db.execute('SELECT id,kind,provider,name,base_url,credential_env,active FROM models'
                          + (' WHERE kind=?' if kind else '') + ' ORDER BY kind,active DESC,id',
                          (kind,) if kind else ()).fetchall()
    return [dict(row) for row in rows]


def active(kind: str) -> dict:
    if not PATH.exists():
        init_control()
    with connection() as db:
        row = db.execute('SELECT * FROM models WHERE kind=? AND active=1', (kind,)).fetchone()
    if row is None:
        raise RuntimeError(f'没有启用的 {kind} 模型')
    return dict(row)


def register(kind: str, provider: str, name: str, base_url: str = '', credential_env: str = '') -> dict:
    if not PATH.exists():
        init_control()
    if kind not in ('embedding', 'reranker', 'llm') or not name.strip():
        raise ValueError('模型类型或名称无效')
    if (kind == 'embedding' and provider not in ('ollama', 'hash') or
        kind == 'reranker' and provider != 'fastembed' or
        kind == 'llm' and provider not in ('mock', 'openai_compatible')):
        raise ValueError('尚不支持此模型适配器')
    if base_url and not (base_url.startswith('http://') or base_url.startswith('https://')):
        raise ValueError('服务地址必须以 http:// 或 https:// 开头')
    if credential_env and (not credential_env.replace('_', '').isalnum() or credential_env[0].isdigit()):
        raise ValueError('凭据环境变量名无效')
    with connection() as db:
        cursor = db.execute('INSERT INTO models(kind,provider,name,base_url,credential_env) VALUES(?,?,?,?,?)',
                            (kind, provider, name.strip(), base_url.strip(), credential_env.strip()))
        row_id = cursor.lastrowid
    return next(item for item in models() if item['id'] == row_id)


def activate(model_id: int, username: str) -> dict:
    with connection() as db:
        target = db.execute('SELECT * FROM models WHERE id=?', (model_id,)).fetchone()
        if target is None:
            raise ValueError('模型不存在')
        old = db.execute('SELECT id FROM models WHERE kind=? AND active=1', (target['kind'],)).fetchone()
        if old and old['id'] == model_id:
            return dict(target)
        db.execute('UPDATE models SET active=0 WHERE kind=?', (target['kind'],))
        db.execute('UPDATE models SET active=1 WHERE id=?', (model_id,))
        db.execute('INSERT INTO model_events(kind,old_model,new_model,username) VALUES(?,?,?,?)',
                   (target['kind'], old['id'] if old else None, model_id, username))
    return active(target['kind'])


def events() -> list[dict]:
    with connection() as db:
        rows = db.execute('SELECT * FROM model_events ORDER BY id DESC LIMIT 100').fetchall()
    return [dict(row) for row in rows]


def switch_embedding(model_id: int, username: str) -> dict:
    """Rebuild all ready vectors before making a new embedding model active."""
    from .db import get_chunks, update_chunk_embeddings
    from .services.embeddings import embed_with
    from .services.vector_store import upsert_vectors, _client
    target = next((item for item in models('embedding') if item['id'] == model_id), None)
    if target is None:
        raise ValueError('Embedding 模型不存在')
    with MODEL_LOCK:
        if target['active']:
            return target
        rows = get_chunks(False)
        vectors = {}
        old_vectors = {}
        dimension = None
        for row in rows:
            vector = embed_with(row['content'], target)
            if dimension is None:
                dimension = len(vector)
            if len(vector) != dimension:
                raise RuntimeError('新模型返回的向量维度不一致')
            vectors[row['id']] = vector
            old_vectors[row['id']] = json.loads(row['embedding'])
        if settings.vector_backend == 'milvus' and rows:
            name = f"{settings.milvus_collection}_{model_id}"
            # A failed previous attempt can leave a partial collection. Replace only
            # this model's staging collection, never the live collection.
            if _client().has_collection(name):
                _client().drop_collection(name)
            for start in range(0, len(rows), 128):
                batch = [{"id": r['id'], "document_id": r['document_id'],
                          "embedding": vectors[r['id']], "validity": r['validity']}
                         for r in rows[start:start + 128]]
                upsert_vectors(batch, name=name)
            if not _client().has_collection(name):
                raise RuntimeError('新 Milvus 索引创建失败，未切换')
        try:
            update_chunk_embeddings(vectors)
            return activate(model_id, username)
        except Exception:
            update_chunk_embeddings(old_vectors)
            raise
