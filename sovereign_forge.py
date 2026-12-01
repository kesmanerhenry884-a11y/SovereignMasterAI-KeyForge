"""
Sovereign Key Forge: local API-key generation and verification.

Keys issued by this service are Sovereign platform keys, not OpenAI API keys.
Only keyed HMAC digests are persisted; the raw key is returned once at creation.
"""

import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from typing import Dict, Iterator, Optional, Tuple

from flask import Blueprint, jsonify, request

DB_FILE = "forge.db"
logger = logging.getLogger(__name__)


def init_db() -> None:
    """Initialize the legacy key table used by the original API."""
    with sqlite3.connect(DB_FILE) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS keys (
                key_hash TEXT PRIMARY KEY,
                client_name TEXT NOT NULL,
                category TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()


class SovereignKeyForge:
    """Compatibility interface for the original /api endpoints."""

    def __init__(self) -> None:
        init_db()

    def forge_key(self, client_name: str, category: str) -> Tuple[str, str]:
        category_upper = str(category).upper().strip()
        prefixes = {
            "LOGIC": "sk_logic_",
            "VISION": "sk_vision_",
            "AUDIO": "sk_audio_",
            "NETWORK": "sk_network_",
        }
        full_api_key = f"{prefixes.get(category_upper, 'sk_master_')}{secrets.token_hex(32)}"
        key_hash = hashlib.sha256(full_api_key.encode("utf-8")).hexdigest()

        # Store only the hash; never persist the raw API key.
        with sqlite3.connect(DB_FILE) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO keys (key_hash, client_name, category) VALUES (?, ?, ?)",
                (key_hash, client_name, category_upper),
            )
            conn.commit()
        return full_api_key, key_hash

    def verify_key(self, provided_key: str) -> Optional[Dict[str, str]]:
        if not isinstance(provided_key, str) or not provided_key:
            return None
        provided_hash = hashlib.sha256(provided_key.encode("utf-8")).hexdigest()
        with sqlite3.connect(DB_FILE) as conn:
            row = conn.execute(
                "SELECT client_name, category FROM keys WHERE key_hash = ?",
                (provided_hash,),
            ).fetchone()
        if row is None:
            return None
        return {"client": row[0], "category": row[1]}


@contextmanager
def get_db(db_path: str) -> Iterator[sqlite3.Connection]:
    """Yield a configured SQLite connection and always close it."""
    conn = sqlite3.connect(db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_api_key(raw_key: str, pepper: str) -> str:
    """Return a keyed digest so a database-only leak does not expose keys."""
    return hmac.new(
        pepper.encode("utf-8"), raw_key.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def create_keyforge_blueprint(db_path: Optional[str] = None) -> Blueprint:
    """Create the versioned key-management API blueprint.

    Configure SOVEREIGN_KEY_PEPPER and SOVEREIGN_MASTER_SECRET in the server
    environment. They must be long, random secrets and must never be committed.
    """
    bp = Blueprint("keyforge", __name__)
    database = db_path or os.getenv("SOVEREIGN_DB_PATH", "sovereign.db")
    pepper = os.getenv("SOVEREIGN_KEY_PEPPER", "")
    master_secret = os.getenv("SOVEREIGN_MASTER_SECRET", "")

    def initialize_database() -> None:
        with get_db(database) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sovereign_keys (
                    id TEXT PRIMARY KEY,
                    key_hash TEXT UNIQUE NOT NULL,
                    label TEXT NOT NULL,
                    key_type TEXT NOT NULL,
                    scopes TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    expires_at TEXT,
                    max_requests INTEGER,
                    request_count INTEGER NOT NULL DEFAULT 0,
                    last_used_at TEXT
                )
                """
            )

    initialize_database()

    def admin_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not master_secret:
                return jsonify({"error": "Admin configuration unavailable"}), 503
            supplied = request.headers.get("X-Sovereign-Master-Key", "")
            if not hmac.compare_digest(supplied, master_secret):
                return jsonify({"error": "Unauthorized"}), 401
            return fn(*args, **kwargs)

        return wrapper

    def create_record(conn, label, key_type, scopes, expires_at=None, max_requests=None):
        raw_key = "sk_sov_live_" + secrets.token_urlsafe(32)
        key_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO sovereign_keys (
                id, key_hash, label, key_type, scopes,
                status, created_at, expires_at, max_requests
            ) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)
            """,
            (
                key_id,
                hash_api_key(raw_key, pepper),
                label,
                key_type,
                json.dumps(scopes),
                utc_now(),
                expires_at,
                max_requests,
            ),
        )
        return raw_key, key_id

    def validate_key_input(data):
        if not pepper:
            return None, ("Key security configuration unavailable", 503)
        if not isinstance(data, dict):
            return None, ("A JSON object is required", 400)

        label = data.get("label")
        key_type = data.get("type", "universal")
        scopes = data.get("scopes", [])
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > 120:
            return None, ("A key label of 1-120 characters is required", 400)
        if key_type not in ("universal", "project", "engine"):
            return None, ("Invalid key type", 400)
        if not isinstance(scopes, list) or len(scopes) > 100 or not all(
            isinstance(scope, str) and 0 < len(scope.strip()) <= 100
            for scope in scopes
        ):
            return None, ("Scopes must be a list of non-empty strings (max 100)", 400)

        expires_at = data.get("expires_at")
        if expires_at is not None:
            if not isinstance(expires_at, str):
                return None, ("Invalid expiration date", 400)
            try:
                parsed = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    return None, ("Expiration must include a timezone", 400)
                parsed = parsed.astimezone(timezone.utc)
                if parsed <= datetime.now(timezone.utc):
                    return None, ("Expiration must be in the future", 400)
                expires_at = parsed.isoformat()
            except ValueError:
                return None, ("Invalid expiration date", 400)

        max_requests = data.get("max_requests")
        if max_requests is not None and (
            not isinstance(max_requests, int)
            or isinstance(max_requests, bool)
            or max_requests < 1
        ):
            return None, ("max_requests must be a positive integer", 400)

        return {
            "label": label.strip(),
            "type": key_type,
            "scopes": sorted({scope.strip() for scope in scopes}),
            "expires_at": expires_at,
            "max_requests": max_requests,
        }, None

    @bp.post("/v1/keys")
    @admin_required
    def create_key():
        clean, error = validate_key_input(request.get_json(silent=True))
        if error:
            return jsonify({"error": error[0]}), error[1]
        with get_db(database) as conn:
            raw_key, key_id = create_record(
                conn, clean["label"], clean["type"], clean["scopes"],
                clean["expires_at"], clean["max_requests"]
            )
        return jsonify({
            "id": key_id,
            "key": raw_key,
            "label": clean["label"],
            "type": clean["type"],
            "scopes": clean["scopes"],
            "status": "active",
            "warning": "Store this key securely. It will not be shown again.",
        }), 201

    @bp.get("/v1/keys")
    @admin_required
    def list_keys():
        with get_db(database) as conn:
            rows = conn.execute(
                """SELECT id, label, key_type, scopes, status, created_at,
                          expires_at, max_requests, request_count, last_used_at
                   FROM sovereign_keys ORDER BY created_at DESC"""
            ).fetchall()
        return jsonify({"keys": [{
            "id": row["id"],
            "label": row["label"],
            "type": row["key_type"],
            "scopes": json.loads(row["scopes"]),
            "status": row["status"],
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "max_requests": row["max_requests"],
            "request_count": row["request_count"],
            "last_used_at": row["last_used_at"],
        } for row in rows]}), 200

    @bp.post("/v1/keys/verify")
    def verify_key():
        if not pepper:
            return jsonify({"error": "Key security configuration unavailable"}), 503
        data = request.get_json(silent=True)
        raw_key = data.get("key") if isinstance(data, dict) else None
        if not isinstance(raw_key, str) or not raw_key or len(raw_key) > 512:
            return jsonify({"valid": False}), 400

        now = datetime.now(timezone.utc)
        key_hash = hash_api_key(raw_key, pepper)
        with get_db(database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM sovereign_keys WHERE key_hash = ?", (key_hash,)
            ).fetchone()
            if row is None or row["status"] != "active":
                conn.rollback()
                return jsonify({"valid": False}), 401

            expires_at = row["expires_at"]
            if expires_at and datetime.fromisoformat(
                expires_at.replace("Z", "+00:00")
            ) <= now:
                conn.rollback()
                return jsonify({"valid": False, "reason": "expired"}), 401

            limit = row["max_requests"]
            if limit is not None and row["request_count"] >= limit:
                conn.rollback()
                return jsonify({"valid": False, "reason": "quota_exceeded"}), 429

            conn.execute(
                """UPDATE sovereign_keys
                   SET request_count = request_count + 1, last_used_at = ?
                   WHERE id = ?""",
                (utc_now(), row["id"]),
            )
        return jsonify({
            "valid": True,
            "key_id": row["id"],
            "type": row["key_type"],
            "scopes": json.loads(row["scopes"]),
        }), 200

    @bp.post("/v1/keys/<key_id>/revoke")
    @admin_required
    def revoke_key(key_id):
        with get_db(database) as conn:
            result = conn.execute(
                "UPDATE sovereign_keys SET status = 'revoked' "
                "WHERE id = ? AND status = 'active'", (key_id,)
            )
            changed = result.rowcount
        if changed == 0:
            return jsonify({"error": "Active key not found"}), 404
        return jsonify({"id": key_id, "status": "revoked"}), 200

    @bp.post("/v1/keys/<key_id>/rotate")
    @admin_required
    def rotate_key(key_id):
        with get_db(database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            old = conn.execute(
                "SELECT * FROM sovereign_keys WHERE id = ? AND status = 'active'",
                (key_id,),
            ).fetchone()
            if old is None:
                conn.rollback()
                return jsonify({"error": "Active key not found"}), 404
            raw_key, new_id = create_record(
                conn, old["label"], old["key_type"], json.loads(old["scopes"]),
                old["expires_at"], old["max_requests"]
            )
            conn.execute(
                "UPDATE sovereign_keys SET status = 'revoked' WHERE id = ?",
                (key_id,),
            )
        return jsonify({
            "id": new_id,
            "key": raw_key,
            "status": "active",
            "rotated_from": key_id,
            "warning": "Store this new key securely. It will not be shown again.",
        }), 201

    @bp.get("/v1/keys/<key_id>/usage")
    @admin_required
    def key_usage(key_id):
        with get_db(database) as conn:
            row = conn.execute(
                """SELECT id, label, request_count, max_requests,
                          last_used_at, status FROM sovereign_keys WHERE id = ?""",
                (key_id,),
            ).fetchone()
        if row is None:
            return jsonify({"error": "Key not found"}), 404
        remaining = None if row["max_requests"] is None else max(
            0, row["max_requests"] - row["request_count"]
        )
        return jsonify({
            "id": row["id"],
            "label": row["label"],
            "request_count": row["request_count"],
            "max_requests": row["max_requests"],
            "remaining_requests": remaining,
            "last_used_at": row["last_used_at"],
            "status": row["status"],
        }), 200

    return bp
