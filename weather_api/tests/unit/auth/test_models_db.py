"""SQLite-backed unit tests for the auth ORM models.

Auth tables are vanilla relational SQL (unlike the PostGIS catalog), so an
in-memory SQLite engine exercises real inserts/queries with no external services.
Guards the prefix-derivation (1g) and per-insert-timestamp (1h) fixes.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from weather_api.auth.models import APIKey, Base, User, UserSession
from weather_api.auth.security import generate_api_key, get_current_user


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)
    with session() as s:
        yield s


def _make_user(db, email="admin@example.com", is_admin=True):
    user = User(email=email, hashed_password="x", is_admin=is_admin)
    db.add(user)
    db.commit()
    return user


class TestTimestampDefaults:
    def test_defaults_are_callables_not_frozen_values(self):
        # Regression: defaults used to be `datetime.now(UTC)` evaluated once at
        # import (identical frozen value for every row). They must be callables.
        assert User.__table__.c.created.default.is_callable
        assert User.__table__.c.updated.default.is_callable
        assert User.__table__.c.updated.onupdate.is_callable

    def test_created_populated_on_insert(self, db):
        user = _make_user(db)
        assert isinstance(user.created, datetime)


class TestApiKeyPrefix:
    def test_stored_prefix_matches_real_key(self, db):
        user = _make_user(db)
        plain, hashed, prefix = generate_api_key()
        db.add(
            APIKey(
                user_id=user.id, key_hash=hashed, prefix=prefix, tier="standard", key_type="free"
            )
        )
        db.commit()

        stored = db.query(APIKey).filter_by(user_id=user.id).one()
        assert stored.prefix == plain[:12]
        assert stored.prefix.startswith("wx_")


class TestGetCurrentUser:
    def _add_session(self, db, token, expires):
        user = _make_user(db)
        db.add(UserSession(user_id=user.id, token=token, expires=expires))
        db.commit()
        return user

    def test_rejects_expired_session(self, db):
        self._add_session(db, "expired-token", datetime.now(UTC) - timedelta(minutes=1))
        request = SimpleNamespace(cookies={"session_token": "expired-token"})
        with pytest.raises(HTTPException) as exc:
            get_current_user(request, db)
        assert exc.value.status_code == 401

    def test_returns_user_for_valid_session(self, db):
        user = self._add_session(db, "live-token", datetime.now(UTC) + timedelta(minutes=30))
        request = SimpleNamespace(cookies={"session_token": "live-token"})
        assert get_current_user(request, db).id == user.id

    def test_missing_cookie_rejected(self, db):
        request = SimpleNamespace(cookies={})
        with pytest.raises(HTTPException) as exc:
            get_current_user(request, db)
        assert exc.value.status_code == 401
