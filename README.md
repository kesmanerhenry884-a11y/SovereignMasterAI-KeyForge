# 🔐 Sovereign Key Forge

**A self-hosted API-key management service for SovereignMasterAI.** It issues and verifies keys belonging to this platform. These are **not OpenAI API keys**: only OpenAI can issue OpenAI credentials. If the application later calls OpenAI, its OpenAI credential must be configured separately as a server-side secret and must never be returned to clients.

## What is implemented

- Flask service with a versioned `/v1/keys` key-management API and compatibility `/api/forge-key` and `/api/verify-key` routes.
- Secure random Sovereign keys; only keyed HMAC-SHA-256 digests are stored for the versioned API. Raw keys are returned only once.
- Admin-protected key creation, listing, revocation, rotation, and usage reporting.
- Expiration dates, scopes, and request quotas for versioned keys.
- SQLite persistence, Docker, Railway, and Render deployment configuration.

Scopes are stored and returned as metadata. They are **not yet enforced against application actions**; callers must enforce the required scope before allowing an operation.

## Local run

```bash
python -m venv .venv
. .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
python app.py
```

The development server listens on `http://localhost:7860`. For production, use the included Gunicorn configuration and persistent storage for the SQLite database.

## Required server secrets

Set these in the hosting provider's secret/environment-variable settings, not in source control:

- `SOVEREIGN_MASTER_SECRET`: protects administrative `/v1/keys` endpoints.
- `SOVEREIGN_KEY_PEPPER`: secret HMAC pepper used to hash issued keys.
- `MASTER_ROOT_KEY`: required for the legacy `/api/forge-key` route.

Use independently generated, high-entropy values. Changing `SOVEREIGN_KEY_PEPPER` invalidates all versioned keys already stored in the database. `SOVEREIGN_DB_PATH` optionally selects the SQLite file path; ensure the hosting service preserves that path across restarts and deployments.

## Versioned API

Administrative routes require the header `X-Sovereign-Master-Key: <SOVEREIGN_MASTER_SECRET>`.

### Create a key — `POST /v1/keys`

```json
{
  "label": "My application",
  "type": "project",
  "scopes": ["chat:read", "chat:write"],
  "expires_at": "2030-01-01T00:00:00Z",
  "max_requests": 10000
}
```

Allowed types are `universal`, `project`, and `engine`. `expires_at` and `max_requests` are optional. The response includes the raw key **once only**; store it securely.

### List — `GET /v1/keys`

Returns key metadata, never raw keys or key hashes.

### Verify/use — `POST /v1/keys/verify`

```json
{"key": "sk_sov_live_..."}
```

A successful verification increments usage and returns the key ID, type, and scopes. Expired, revoked, or exhausted keys are rejected. Call this from trusted server-side code before performing a protected action.

### Revoke — `POST /v1/keys/<key_id>/revoke`

### Rotate — `POST /v1/keys/<key_id>/rotate`

Rotation issues a new key and revokes the old one in one database transaction. The new raw key is returned once.

### Usage — `GET /v1/keys/<key_id>/usage`

Shows request count, remaining quota, status, and last-use time.

## Legacy routes

`POST /api/forge-key` and `POST /api/verify-key` are retained for compatibility. Legacy key creation requires `userName`, `masterRootKey`, `client`, and `category`. Prefer `/v1/keys` for new integrations.

## Health and deployment

- `GET /health` is the health-check endpoint.
- `python app.py` runs locally.
- `gunicorn --bind 0.0.0.0:$PORT app:app` runs the production WSGI server.
- Docker, Railway, and Render configuration files are included.

The service currently manages platform API keys; it does not provide chat/conversation knowledge or an OpenAI integration by itself. That would be a separate application feature and would require an OpenAI API key configured only on the server.
