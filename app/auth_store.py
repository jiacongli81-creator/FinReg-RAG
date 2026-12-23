"""User identities and sessions, stored separately from the RAG knowledge base."""
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

import mysql.connector

from .config import settings

PATH = settings.database_path.parent / 'auth.db'
AUTH_BACKEND = os.getenv('AUTH_DATABASE_BACKEND', 'mysql' if settings.database_backend == 'mysql' else 'sqlite')
AUTH_DATABASE = os.getenv('AUTH_MYSQL_DATABASE', 'finreg_auth')


@contextmanager
def connection():
    if AUTH_BACKEND == 'mysql':
        # Read the same application credentials, but connect to the separate auth schema.
        import json
        credentials = ({'app_user': settings.mysql_user, 'app_password': settings.mysql_password}
                       if settings.mysql_user else
                       json.loads(settings.mysql_credentials.read_text(encoding='utf-8')))
        db = mysql.connector.connect(host=settings.mysql_host, port=settings.mysql_port,
            database=AUTH_DATABASE, user=credentials['app_user'],
            password=credentials['app_password'], charset='utf8mb4', connection_timeout=10)
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
    else:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(PATH, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()


def _query(db, sql, params=(), *, one=False):
    cursor = db.cursor(dictionary=True) if AUTH_BACKEND == 'mysql' else db.cursor()
    try:
        cursor.execute(sql.replace('?', '%s') if AUTH_BACKEND == 'mysql' else sql, params)
        if not one:
            return None
        row = cursor.fetchone()
        return dict(row) if row else None
    finally:
        cursor.close()


def init_auth():
    with connection() as db:
        if AUTH_BACKEND == 'mysql':
            statements = [
                "CREATE TABLE IF NOT EXISTS users (username VARCHAR(100) PRIMARY KEY, password_hash VARCHAR(200) NOT NULL, role VARCHAR(16) NOT NULL) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
                "CREATE TABLE IF NOT EXISTS sessions (token_hash CHAR(64) PRIMARY KEY, username VARCHAR(100) NOT NULL, expires BIGINT NOT NULL, INDEX idx_expires(expires), FOREIGN KEY(username) REFERENCES users(username)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
            ]
        else:
            statements = [
                "CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY, password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('user','admin')))",
                "CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, expires INTEGER NOT NULL)",
            ]
        for sql in statements:
            _query(db, sql)


def password_hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 310000)
    return salt.hex() + ':' + digest.hex()


def create_user(username: str, password: str, role: str):
    if role not in ('user', 'admin') or not username.strip() or len(password) < 12:
        raise ValueError('用户名不能为空，密码至少 12 位，角色须为 user 或 admin')
    init_auth()
    with connection() as db:
        _query(db, 'INSERT INTO users(username,password_hash,role) VALUES(?,?,?)',
               (username.strip(), password_hash(password), role))


def login(username: str, password: str):
    with connection() as db:
        row = _query(db, 'SELECT username,password_hash,role FROM users WHERE username=?',
                     (username,), one=True)
        if row:
            salt, digest = row['password_hash'].split(':')
            actual = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 310000)
            if hmac.compare_digest(actual, bytes.fromhex(digest)):
                token = secrets.token_urlsafe(32)
                _query(db, 'INSERT INTO sessions(token_hash,username,expires) VALUES(?,?,?)',
                       (hashlib.sha256(token.encode()).hexdigest(), username, int(time.time()) + 8 * 3600))
                return token, {'username': username, 'role': row['role']}
    return None


def session_user(token: str | None):
    if not token:
        return None
    with connection() as db:
        return _query(db, 'SELECT u.username,u.role FROM sessions s JOIN users u ON u.username=s.username '
                      'WHERE s.token_hash=? AND s.expires>?',
                      (hashlib.sha256(token.encode()).hexdigest(), int(time.time())), one=True)


def logout(token: str | None):
    if token:
        with connection() as db:
            _query(db, 'DELETE FROM sessions WHERE token_hash=?',
                   (hashlib.sha256(token.encode()).hexdigest(),))
