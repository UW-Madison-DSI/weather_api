"""Route-level tests for the admin sub-app (key_admin_app).

Uses an in-memory SQLite auth DB (StaticPool → shared across the request and the
test) injected via `dependency_overrides`, with `get_current_user` overridden to a
seeded admin. The raw-psycopg catalog routes (catalog-stats/coverage) and the
Postgres-only `/batch-jobs/stats` and `/history` are not covered here or elsewhere yet.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.testclient import TestClient

from weather_api.auth.database import get_auth_db
from weather_api.auth.models import APIKey, BatchJob, Base, User
from weather_api.auth.password import hash_password
from weather_api.auth.routes_admin import key_admin_app
from weather_api.auth.security import get_current_user


@pytest.fixture
def ctx():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)
    db = session()

    admin = User(
        email="admin@x.io", hashed_password=hash_password("adminpw"), is_admin=True, key_count_limit=2
    )
    regular = User(
        email="user@x.io", hashed_password=hash_password("userpw"), is_admin=False, key_count_limit=2
    )
    db.add_all([admin, regular])
    db.commit()
    key = APIKey(
        user_id=regular.id,
        key_hash="regularkeyhash0001",
        prefix="wx_regular01",
        is_active=True,
        tier="standard",
        key_type="free",
    )
    db.add(key)
    db.commit()

    def _get_db():
        yield db

    key_admin_app.dependency_overrides[get_auth_db] = _get_db
    key_admin_app.dependency_overrides[get_current_user] = lambda: admin
    client = TestClient(key_admin_app)
    yield SimpleNamespace(client=client, db=db, admin=admin, regular=regular, key=key)
    key_admin_app.dependency_overrides.clear()
    db.close()


class TestAuthFlows:
    def test_login_success_sets_cookie(self, ctx):
        r = ctx.client.post("/login", data={"email": "admin@x.io", "password": "adminpw"})
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "success" and body["is_admin"] is True
        assert "session_token" in r.cookies

    def test_login_invalid_credentials(self, ctx):
        r = ctx.client.post("/login", data={"email": "admin@x.io", "password": "nope"})
        assert r.status_code == 401

    def test_dashboard(self, ctx):
        r = ctx.client.get("/dashboard")
        assert r.status_code == 200
        assert r.json()["role"] == "admin"
        assert r.json()["email"] == "admin@x.io"


class TestAdminCrud:
    def test_list_users(self, ctx):
        r = ctx.client.get("/users")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] >= 2
        assert {"admin@x.io", "user@x.io"} <= {u["email"] for u in body["users"]}

    def test_list_users_search_by_email(self, ctx):
        r = ctx.client.get("/users", params={"search": "user@x.io", "search_type": "email"})
        assert r.status_code == 200
        assert all("user@x.io" in u["email"] for u in r.json()["users"])

    def test_get_user_keys(self, ctx):
        r = ctx.client.get(f"/users/{ctx.regular.id}/keys")
        assert r.status_code == 200
        assert r.json()["keys"][0]["prefix"] == "wx_regular01"

    def test_promote_user_idempotent(self, ctx):
        r = ctx.client.post(f"/users/{ctx.regular.id}/promote")
        assert r.status_code == 200 and r.json()["status"] == "success"
        assert ctx.regular.is_admin is True
        assert ctx.client.post(f"/users/{ctx.regular.id}/promote").status_code == 200

    def test_deactivate_then_reactivate_key(self, ctx):
        assert ctx.client.post(f"/keys/{ctx.key.id}/deactivate").status_code == 200
        ctx.db.refresh(ctx.key)
        assert ctx.key.is_active is False
        assert ctx.client.post(f"/keys/{ctx.key.id}/reactivate").status_code == 200
        ctx.db.refresh(ctx.key)
        assert ctx.key.is_active is True

    def test_delete_key(self, ctx):
        assert ctx.client.post(f"/keys/{ctx.key.id}/delete").status_code == 200
        assert ctx.db.get(APIKey, ctx.key.id) is None

    def test_delete_key_not_found(self, ctx):
        assert ctx.client.post("/keys/999999/delete").status_code == 404

    def test_create_key(self, ctx):
        r = ctx.client.post("/keys/generate")
        assert r.status_code == 200
        body = r.json()
        assert body["value"].startswith("wx_")
        assert body["key_hash"]

    def test_create_key_over_limit(self, ctx):
        ctx.admin.key_count_limit = 0
        ctx.db.commit()
        assert ctx.client.post("/keys/generate").status_code == 400

    def test_delete_user(self, ctx):
        assert ctx.client.post(f"/users/{ctx.regular.id}/delete").status_code == 200
        assert ctx.db.get(User, ctx.regular.id) is None

    def test_delete_self_blocked(self, ctx):
        assert ctx.client.post(f"/users/{ctx.admin.id}/delete").status_code == 400

    def test_all_keys(self, ctx):
        r = ctx.client.get("/all-keys")
        assert r.status_code == 200 and "keys" in r.json()

    def test_usage_summary(self, ctx):
        assert ctx.client.get("/usage/summary").status_code == 200


class TestBatchJobRoutes:
    def test_active_empty(self, ctx):
        r = ctx.client.get("/batch-jobs/active")
        assert r.status_code == 200
        assert r.json() == {"jobs": [], "total": 0}

    def test_cancel_pending_job(self, ctx):
        ctx.db.add(
            BatchJob(
                id="job-1",
                api_key_id=ctx.key.id,
                status="pending",
                endpoint_type="point",
                output_format="json",
                request_params="{}",
                is_all_vars=False,
            )
        )
        ctx.db.commit()
        r = ctx.client.post("/batch-jobs/job-1/cancel")
        assert r.status_code == 200 and r.json()["status"] == "cancelled"
        ctx.db.refresh(ctx.db.get(BatchJob, "job-1"))
        assert ctx.db.get(BatchJob, "job-1").status == "cancelled"

    def test_cancel_not_found(self, ctx):
        assert ctx.client.post("/batch-jobs/nope/cancel").status_code == 404


class TestAuthorization:
    def test_non_admin_forbidden(self, ctx):
        key_admin_app.dependency_overrides[get_current_user] = lambda: ctx.regular
        assert ctx.client.get("/users").status_code == 403
