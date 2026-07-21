# Auth

API-key verification, session auth, the ORM models, DB bootstrap, and the admin
API. Functional walkthrough: [web UI guide](../../end-user/web-ui-guide.md).

## `weather_api.auth.security`

`verify_api_key` (data-endpoint dependency), session auth, key/token generation.

::: weather_api.auth.security

## `weather_api.auth.models`

SQLAlchemy models for the auth database.

::: weather_api.auth.models

## `weather_api.auth.database`

Engine/session factory and `init_auth_db` (creates tables, seeds admin).

::: weather_api.auth.database

## `weather_api.auth.password`

bcrypt password hashing.

::: weather_api.auth.password

## `weather_api.auth.usage`

Usage-record writer (background task).

::: weather_api.auth.usage

## `weather_api.auth.email`

SMTP registration/reset emails.

::: weather_api.auth.email

## `weather_api.auth.routes_admin`

The admin API mounted at `/admin` (used by the Streamlit UI). Not in
`/openapi.json`.

::: weather_api.auth.routes_admin
