"""
ARCHITECTE — SOVEREIGN KEY FORGE API (app.py)
Flask API for persistent local and versioned Sovereign platform keys.
"""

import hmac
import logging
import os

from flask import Flask, jsonify, request
from flask_cors import CORS

from sovereign_forge import SovereignKeyForge, create_keyforge_blueprint

app = Flask(__name__)
CORS(app)
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)

# Preserve the compatibility API while exposing the versioned key-management API.
forge = SovereignKeyForge()
app.register_blueprint(create_keyforge_blueprint())

MASTER_NAME = os.getenv("SYSTEM_MASTER_NAME", "Prophete-Kesmaner Henry")
ADMIN_SECRET = os.getenv("MASTER_ROOT_KEY", "")
ASSISTANT_NAME = os.getenv("ASSISTANT_IDENTITY", "GrandArchitect")

if not ADMIN_SECRET and os.getenv("FLASK_ENV") == "production":
    logger.error("MASTER_ROOT_KEY not set in production environment!")


@app.post('/api/forge-key')
def web_forge_endpoint():
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    user_name = data.get("userName", "")
    secret_sent = data.get("masterRootKey", "")
    client_target = data.get("client", "Guest_User")
    category = data.get("category", "LOGIC")

    if (
        not ADMIN_SECRET
        or not isinstance(secret_sent, str)
        or not hmac.compare_digest(secret_sent, ADMIN_SECRET)
        or user_name != MASTER_NAME
    ):
        logger.warning("Unauthorized key creation request")
        return jsonify({"success": False, "error": "Unauthorized"}), 403

    if (
        not isinstance(client_target, str)
        or not client_target.strip()
        or not isinstance(category, str)
    ):
        return jsonify({"success": False, "error": "Invalid client or category"}), 400

    try:
        raw_key, key_hash = forge.forge_key(client_target.strip(), category)
        logger.info(
            "Key created for client: %s, category: %s",
            client_target,
            category.upper(),
        )
        return jsonify({
            "success": True,
            "mode": "KEY_CREATED",
            "orator": ASSISTANT_NAME,
            "data": {
                "key": raw_key,
                "key_hash": key_hash,
                "warning": "Store this key securely. It will not be shown again.",
            },
        }), 201
    except Exception:
        logger.exception("Error forging key")
        return jsonify({"success": False, "error": "Internal server error"}), 500


@app.post('/api/verify-key')
def verify_key_endpoint():
    data = request.get_json(silent=True)
    provided_key = data.get("apiKey") if isinstance(data, dict) else None
    if not isinstance(provided_key, str) or not provided_key:
        return jsonify({"success": False, "error": "A valid apiKey is required"}), 400

    try:
        key_info = forge.verify_key(provided_key)
        if not key_info:
            return jsonify({"success": False, "error": "Invalid key"}), 401
        return jsonify({
            "success": True,
            "mode": "KEY_VERIFIED",
            "client": key_info["client"],
            "category": key_info["category"],
            "orator": ASSISTANT_NAME,
        }), 200
    except Exception:
        logger.exception("Error verifying key")
        return jsonify({"success": False, "error": "Internal server error"}), 500


@app.get('/health')
@app.get('/api/health')
def health():
    return jsonify({
        "status": "operational",
        "service": "SovereignKeyForge",
        "database": "sqlite",
    }), 200


@app.get('/')
def home():
    return jsonify({
        "service": "SovereignKeyForge",
        "status": "active",
        "endpoints": {
            "/v1/keys": "GET/POST - manage Sovereign platform keys",
            "/v1/keys/verify": "POST - validate a Sovereign platform key",
            "/v1/keys/<id>/revoke": "POST - revoke a key",
            "/v1/keys/<id>/rotate": "POST - rotate a key",
            "/v1/keys/<id>/usage": "GET - inspect key usage",
            "/api/forge-key": "POST - legacy key creation",
            "/api/verify-key": "POST - legacy key verification",
            "/health": "GET - service health",
            "/api/health": "GET - compatibility service health",
        },
    }), 200


if __name__ == '__main__':
    port = int(os.getenv("PORT", 7860))
    debug = os.getenv("DEBUG", "False").lower() == "true"
    app.run(host='0.0.0.0', port=port, debug=debug)
