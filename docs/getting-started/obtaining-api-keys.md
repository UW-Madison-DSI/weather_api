# Obtaining and using API keys

Every request to a data endpoint must carry a valid key in the **`X-API-Key`**
HTTP header. Requests with no key or an invalid key are rejected with **HTTP
403** (`{"detail":"Unauthorized: Invalid API Key"}`) — verified.

There are two ways a key comes into existence.

## 1. The bootstrap admin key (for operators / first use)

On startup the service seeds one admin user and one admin API key from your
environment:

- `API_ADMIN_USER_EMAIL` → the admin user's email
- `API_ADMIN_UI_PASSWORD` → that user's password for the admin UI
- `API_ADMIN_KEY` → the raw admin **API key** (stored hashed; `tier="admin"`,
  `key_type="all"`)

Whatever you set `API_ADMIN_KEY` to **is** a working API key immediately — use it
in the `X-API-Key` header. This is the key to use for local testing and for
operator scripts. Keep it secret; it is stored only as a SHA-256 hash in the
database, so if you lose the plaintext you must set a new `API_ADMIN_KEY` (which
seeds a new admin key only if the admin user has none yet — otherwise issue a key
through the UI).

## 2. Self-service keys (for end users)

End users obtain keys through the **Key Manager UI** (`key_manager_ui`,
port 8080). The flow:

1. **Register** — a user submits their email + password. The API sends a
   confirmation email with a one-time link (valid 24 h). *(Email actually sends
   only if SMTP is configured; see the deployment guide.)*
2. **Confirm** — clicking the emailed link activates the account.
3. **Log in** — to the UI. A session cookie is set (default lifetime
   `SESSION_DURATION_MINUTES`, 60 min).
4. **Generate a key** — from the dashboard. The **raw key is shown exactly once**
   (format `wx_<random>`); copy it immediately. Only its hash is stored.
5. Users can hold up to **`key_count_limit`** keys (default **2**). Attempting to
   exceed the limit returns `400 user key count limit exceeded`.

Admins can additionally, from the UI: list/search users, promote users to admin,
delete users, and **deactivate / reactivate / delete** any key. See
[`../end-user/web-ui-guide.md`](../end-user/web-ui-guide.md).

> There is **no self-service "raise my key limit" control** in the UI. Increasing
> a user's `key_count_limit` currently requires a database update by an operator.
> `[UNVERIFIED — no admin endpoint or UI control to change key_count_limit was
> found; confirm whether one is intended.]`

## Using a key

Pass it in the `X-API-Key` header on every request:

```python
import requests
resp = requests.get(
    "http://localhost/api/v1/hrrr/point/json/",
    headers={"X-API-Key": "wx_your_key_here"},
    params={"var": "TMP", "timestamp": "2025-07-01T00:00:00",
            "lat": 43.07, "lon": -89.4, "epsg": 4326},
)
```

```bash
curl -H "X-API-Key: wx_your_key_here" \
  "http://localhost/api/v1/hrrr/point/json/?var=TMP&timestamp=2025-07-01T00:00:00&lat=43.07&lon=-89.4&epsg=4326"
```

Notes:
- The same key is used for **data endpoints** and for **polling/downloading your
  own batch jobs**. A job can only be polled/downloaded by the key that created
  it (others get `404`).
- Each successful data response (and job download) is recorded in the
  `api_key_usage_records` table (endpoint, format, bytes) for the usage
  dashboards. `last_used` on the key is updated on every authenticated call.
- There is **no rate limiting or quota enforcement** in the code — usage is
  *recorded*, not *capped*. Do not assume a rate limit exists.

## Key lifecycle & security facts (verified from code)

- Keys are generated as `wx_` + `secrets.token_urlsafe(32)` and stored as a
  SHA-256 hash (`api_keys.key_hash`). The plaintext is never persisted.
- A key has `is_active` (deactivate/reactivate toggles it), an optional `expiry`
  (nullable; **not enforced** in `verify_api_key`, which only checks
  `is_active` — see note), `tier`, and `key_type`.
- **Passwords** (UI login) are hashed with **bcrypt**. API keys are **not**
  bcrypt — they use SHA-256 (fast, appropriate for high-entropy random tokens).

> `[UNVERIFIED — the api_keys.expiry column exists but verify_api_key does not
> appear to check it; expired-but-active keys may still authenticate. Confirm
> intended behavior before relying on key expiry.]`
