# Web UI guide — Key Manager (admin)

`key_manager_ui` is a **Streamlit** app for administering users, API keys, usage,
the raster catalog, and batch jobs. It is a thin front end: every action is an
HTTP call to the API's admin sub-app (mounted at `/admin`), authenticated with a
**session cookie** obtained at login. It does **not** talk to the database
directly.

- **Local URL:** <http://localhost:8080>
- **Production URL:** `https://manage-weatherapi.services.dsi.wisc.edu` (Traefik)
- **Backend it calls:** `API_URL` (default `http://weatherapi:80/admin`)

> Authorization is enforced by the **backend** on every `/admin/...` call (session
> cookie → user → `is_admin`). The UI additionally hides admin pages from
> non-admins, but that's convenience, not security.

---

## Accounts and sessions

Two roles:

- **User** — can log in, see their own keys, generate keys (up to their limit),
  and change their password.
- **Admin** — everything a user can do, plus the four **Admin** pages below.

The first admin is seeded from `API_ADMIN_USER_EMAIL` / `API_ADMIN_UI_PASSWORD`
on startup. Additional admins are made by promoting a user (User Management page).

### Sign-in / register / reset (unauthenticated view)

On the landing page (`Home`) a radio selects the action:

| Action | What happens | Backend call |
|---|---|---|
| **Sign in** | Email + password → sets a session cookie | `POST /admin/login` |
| **Register** | Email + password → sends a confirmation email (link valid 24 h) | `POST /admin/register` → email → `GET /admin/confirm-registration` |
| **Reset password** | Request a reset email (link valid 1 h), then set a new password | `POST /admin/request-password-reset` → `GET /admin/confirm-password-reset` → `POST /admin/complete-password-reset` |

Sessions last `SESSION_DURATION_MINUTES` (default 60). Logging out
(`GET /admin/logout`) deletes that session. Changing your password
(`POST /admin/reset-password`, from the sidebar "Security Settings") invalidates
all *other* sessions.

> Registration/reset emails only actually send if SMTP is configured (see the
> deployment guide). Without SMTP, self-service registration can't complete —
> an admin must create/manage accounts.

---

## Pages

### Dashboard (`Home`) — all authenticated users
- See your own API keys and their active/inactive state — `GET /admin/dashboard`.
- **Generate a new key** — `POST /admin/keys/generate`. The raw key
  (`wx_...`) is shown **once**; copy it immediately (it's stored only as a hash).
  Fails with `400` if you're at your `key_count_limit` (default 2).
- Sidebar: change password, log out.

> Known rough edge: after generating a key, the "I've saved my key" button
> triggers a Streamlit rerun that clears the displayed key. Copy it before
> clicking anything. (A failed generation is also mislabeled "Login failed" —
> cosmetic.)

### Admin → User Management
- **Search users** by email fragment or key-hash prefix; paginated (50/page) —
  `GET /admin/users`.
- Select users and **Promote to Admin** (`POST /admin/users/{id}/promote`) or
  **Delete** them (`POST /admin/users/bulk-delete`, requires typing `DELETE` to
  confirm; you cannot delete your own account).
- Select one user to manage their keys (`GET /admin/users/{id}/keys`):
  **Deactivate** / **Reactivate** / **Delete** each key
  (`POST /admin/keys/{id}/deactivate|reactivate|delete`).

> The table shows each user's `key_count_limit` but there is **no control to
> change it** here — raising a user's key limit currently requires a direct DB
> update.

### Admin → Key Usage
- **Top 10 keys** by usage over the last 7 days, with optional lifetime totals —
  `GET /admin/usage/summary?include_lifetime=true|false`. Bytes shown in MB.
- **Search usage records** by email or key-hash prefix, filtered by key status
  (active/inactive/all) and a date range; paginated —
  `GET /admin/usage/search`.
- Deactivate / reactivate / delete a key directly from any row.

### Admin → Raster Catalog
- **Catalog stats**: total tiles, oldest/newest timepoint, and a per-variable ×
  storage-type (`in_db`/`out_db`) breakdown with a bar chart —
  `GET /admin/catalog-stats`.
- **Coverage report**: for a date range, a Gantt-style view of contiguous data
  segments per variable (gaps > 1 h 30 m start a new segment), colored by storage
  type — `GET /admin/catalog-coverage`.
- Read-only. If the raster DB is unreachable the page shows a `503` warning.
- This is the page to answer "what data do we actually have cached?"

### Admin → Batch Jobs
- **Active jobs**: current `pending`/`processing` jobs with wait times —
  `GET /admin/batch-jobs/active`.
- **Cancel** selected pending/processing jobs —
  `POST /admin/batch-jobs/{job_id}/cancel`. Cancellation of a *processing* job is
  best-effort: the DB record flips to `cancelled` immediately and the async task
  is signalled, but the underlying worker may finish its current step before
  stopping (its result is discarded).
- **History**: date-ranged, filterable by status and single-var/`ALL`, with
  summary metrics (counts, failure rate, avg wait/processing, hours fetched) and
  charts — `GET /admin/batch-jobs/history` (capped at 5,000 rows, with a warning
  banner when truncated).

---

## Operational notes for admins

- **The UI hard-depends on the API being up.** Every page's first action is an
  HTTP call; a transient backend error on `/dashboard` is treated as an expired
  session and silently logs you out. If the UI misbehaves, check the API
  container first.
- **`API_URL` is duplicated across all six UI files** with the same default. If
  you change where the API lives, set `API_URL` in the environment rather than
  editing code.
- The UI depends on `altair`/`numpy` transitively (not declared) — see
  [`../HANDOFF.md`](../HANDOFF.md#44-operational-fragility).
- Full admin-endpoint list and behavior:
  [`../developer/codebase-map.md`](../developer/codebase-map.md#authroutes_adminpy-1146-lines-the-admin-api)
  and `weather_api/src/weather_api/auth/routes_admin.py`.
