import os
from datetime import UTC, datetime, timedelta
from typing import Literal

import psycopg
from fastapi import BackgroundTasks, Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from weather_api.auth.database import get_auth_db
from weather_api.auth.email import send_password_reset_email, send_registration_email
from weather_api.auth.models import (
    APIKey,
    APIKeyUsageRecord,
    BatchJob,
    PasswordResetToken,
    RegistrationToken,
    User,
    UserSession,
)
from weather_api.auth.password import hash_password, verify_password
from weather_api.auth.security import (
    admin_only,
    generate_api_key,
    generate_session_token,
    get_current_user,
)
from weather_api.jobs import _running_tasks

STREAMLIT_URL: str = os.environ.get("STREAMLIT_URL", "http://localhost:8080")
REGISTRATION_TOKEN_EXPIRY_HOURS: int = 24
PASSWORD_RESET_TOKEN_EXPIRY_HOURS: int = 1

POSTGRES_HOST: str = os.environ.get("POSTGRES_HOST", "postgis")
POSTGRES_PORT: str = os.environ.get("POSTGRES_PORT", "5432")


def _postgis_conn() -> psycopg.Connection:
    user = os.environ.get("POSTGRES_USER", "postgres")
    password = os.environ.get("POSTGRES_PASSWORD", "")
    db = os.environ.get("POSTGRES_DB", "weatherdb")
    timeout_ms = int(os.environ.get("CATALOG_QUERY_TIMEOUT_MS", "60000"))
    return psycopg.connect(
        f"postgresql://{user}:{password}@{POSTGRES_HOST}:{POSTGRES_PORT}/{db}",
        options=f"-c statement_timeout={timeout_ms}",
    )


class StatusMessage(BaseModel):
    status: str
    message: str | None = None
    email: str | None = None
    is_admin: bool | None = None
    value: str | None = None
    key_hash: str | None = None


class DashboardMessage(BaseModel):
    role: str
    email: str
    user_keys: list[dict[str, str | bool | int] | None] | None = None
    users: list[dict[str, str | bool | int]] | None = None


class BulkUserIdsRequest(BaseModel):
    user_ids: list[int]


key_admin_app = FastAPI(title="Key Admin", docs_url=None, redoc_url=None)

# --- AUTH ROUTES ---
SESSION_DURATION_MINUTES: int = int(os.environ.get("SESSION_DURATION_MINUTES", 60))
MINIMUM_PASSWORD_LENGTH: int = int(os.environ.get("MINIMUM_PASSWORD_LENGTH", 8))


@key_admin_app.post("/register", response_model=StatusMessage)
def register(
    background_tasks: BackgroundTasks,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_auth_db),
) -> StatusMessage:
    """Request registration — sends a confirmation email with an activation link."""
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    if len(password) < MINIMUM_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Password must be at least {MINIMUM_PASSWORD_LENGTH} characters.",
        )

    # Prevent duplicate pending requests
    existing_token = (
        db.query(RegistrationToken)
        .filter(
            RegistrationToken.email == email,
            RegistrationToken.used == False,  # noqa: E712
            RegistrationToken.expires > datetime.now(UTC),
        )
        .first()
    )
    if existing_token:
        raise HTTPException(
            status_code=400,
            detail="A confirmation email has already been sent. Please check your inbox.",
        )

    token = generate_session_token()
    expires = datetime.now(UTC) + timedelta(hours=REGISTRATION_TOKEN_EXPIRY_HOURS)
    reg_token = RegistrationToken(
        email=email,
        hashed_password=hash_password(password),
        token=token,
        expires=expires,
    )
    db.add(reg_token)
    db.commit()

    background_tasks.add_task(send_registration_email, email, token)
    return StatusMessage(status="success", message="Check your email for a confirmation link.")


@key_admin_app.get("/confirm-registration")
def confirm_registration(token: str, db: Session = Depends(get_auth_db)) -> RedirectResponse:
    """Activate a new user account via the emailed confirmation link."""
    reg_token = db.query(RegistrationToken).filter(RegistrationToken.token == token).first()

    if not reg_token:
        raise HTTPException(status_code=400, detail="Invalid or expired confirmation link.")
    if reg_token.used:
        raise HTTPException(status_code=400, detail="This confirmation link has already been used.")
    if reg_token.expires < datetime.now(UTC):
        raise HTTPException(
            status_code=400, detail="This confirmation link has expired. Please register again."
        )

    # Create the user (guard against edge case where admin pre-created the account)
    if not db.query(User).filter(User.email == reg_token.email).first():
        new_user = User(email=reg_token.email, hashed_password=reg_token.hashed_password)
        db.add(new_user)

    reg_token.used = True
    db.commit()

    return RedirectResponse(url=f"{STREAMLIT_URL}?registered=true", status_code=302)


@key_admin_app.post("/login", response_model=StatusMessage)
def login(
    response: Response,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_auth_db),
) -> StatusMessage:
    """Log user in"""
    user = db.query(User).filter(User.email == email).first()
    if not user or not verify_password(password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    new_token = generate_session_token()
    expiry = datetime.now(UTC) + timedelta(minutes=SESSION_DURATION_MINUTES)
    db_session = UserSession(user_id=user.id, token=new_token, expires=expiry)
    db.add(db_session)
    db.commit()

    response.set_cookie(key="session_token", value=new_token, httponly=True, samesite="lax")
    return StatusMessage(status="success", email=user.email, is_admin=user.is_admin)


@key_admin_app.get("/logout", response_model=StatusMessage)
def logout(
    request: Request, response: Response, db: Session = Depends(get_auth_db)
) -> StatusMessage:
    """Log user out (delete session token from db, remove session_token from browser cookie)"""
    token = request.cookies.get("session_token")
    if token:
        # Delete only this specific session from the DB
        db.query(UserSession).filter(UserSession.token == token).delete()
        db.commit()

    response.delete_cookie("session_token")
    return StatusMessage(status="success", message="logged out")


@key_admin_app.post("/reset-password", response_model=StatusMessage)
def reset_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_auth_db),
) -> StatusMessage:
    """
    Reset user password
    """
    # check old and new passwords
    if not verify_password(current_password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password incorrect")
    if len(new_password) < MINIMUM_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Password must be at least {MINIMUM_PASSWORD_LENGTH} characters.",
        )

    user.hashed_password = hash_password(new_password)

    # Invalidate all other sessions
    current_token = request.cookies.get("session_token")
    db.query(UserSession).filter(
        UserSession.user_id == user.id,
        UserSession.token != current_token,  # Keep the current session active
    ).delete()

    db.commit()

    return StatusMessage(
        status="success", message="Password updated successfully. All other devices logged out."
    )


@key_admin_app.post("/request-password-reset", response_model=StatusMessage)
def request_password_reset(
    background_tasks: BackgroundTasks, email: str = Form(...), db: Session = Depends(get_auth_db)
) -> StatusMessage:
    """Request a password reset link via email."""
    user = db.query(User).filter(User.email == email).first()
    # Always return the same message to avoid leaking whether an email is registered
    generic_response = StatusMessage(
        status="success",
        message="If that email is registered, you'll receive a reset link shortly.",
    )
    if not user:
        return generic_response

    # Prevent duplicate pending requests
    existing_token = (
        db.query(PasswordResetToken)
        .filter(
            PasswordResetToken.email == email,
            PasswordResetToken.used == False,  # noqa: E712
            PasswordResetToken.expires > datetime.now(UTC),
        )
        .first()
    )
    if existing_token:
        return generic_response

    token = generate_session_token()
    expires = datetime.now(UTC) + timedelta(hours=PASSWORD_RESET_TOKEN_EXPIRY_HOURS)
    reset_token = PasswordResetToken(email=email, token=token, expires=expires)
    db.add(reset_token)
    db.commit()

    background_tasks.add_task(send_password_reset_email, email, token)
    return generic_response


@key_admin_app.get("/confirm-password-reset")
def confirm_password_reset(token: str, db: Session = Depends(get_auth_db)) -> RedirectResponse:
    """Validate the reset token from the email link and redirect to the UI."""
    reset_token = db.query(PasswordResetToken).filter(PasswordResetToken.token == token).first()

    if not reset_token:
        raise HTTPException(status_code=400, detail="Invalid or expired reset link.")
    if reset_token.used:
        raise HTTPException(status_code=400, detail="This reset link has already been used.")
    if reset_token.expires < datetime.now(UTC):
        raise HTTPException(
            status_code=400, detail="This reset link has expired. Please request a new one."
        )

    return RedirectResponse(url=f"{STREAMLIT_URL}?reset_token={token}", status_code=302)


@key_admin_app.post("/complete-password-reset", response_model=StatusMessage)
def complete_password_reset(
    token: str = Form(...), new_password: str = Form(...), db: Session = Depends(get_auth_db)
) -> StatusMessage:
    """Set a new password using a valid reset token."""
    reset_token = db.query(PasswordResetToken).filter(PasswordResetToken.token == token).first()

    if not reset_token:
        raise HTTPException(status_code=400, detail="Invalid or expired reset link.")
    if reset_token.used:
        raise HTTPException(status_code=400, detail="This reset link has already been used.")
    if reset_token.expires < datetime.now(UTC):
        raise HTTPException(
            status_code=400, detail="This reset link has expired. Please request a new one."
        )
    if len(new_password) < MINIMUM_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Password must be at least {MINIMUM_PASSWORD_LENGTH} characters.",
        )

    user = db.query(User).filter(User.email == reset_token.email).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    user.hashed_password = hash_password(new_password)
    reset_token.used = True

    # Invalidate all existing sessions
    db.query(UserSession).filter(UserSession.user_id == user.id).delete()

    db.commit()

    return StatusMessage(status="success", message="Password updated successfully. Please log in.")


# --- DASHBOARDS ---


@key_admin_app.get("/dashboard", response_model=DashboardMessage)
def dashboard(
    user: User = Depends(get_current_user), db: Session = Depends(get_auth_db)
) -> DashboardMessage:
    user_keys = db.query(APIKey).filter(APIKey.user_id == user.id).all()
    user_keys = [{"key_hash": k.key_hash, "is_active": k.is_active} for k in user_keys]
    if user.is_admin:
        return DashboardMessage(
            role="admin",
            email=user.email,
            user_keys=user_keys,
            users=None,
        )

    return DashboardMessage(
        role="user",
        email=user.email,
        user_keys=user_keys,
    )


# --- ACTIONS ---


@key_admin_app.get("/users")
def list_users(
    search: str | None = None,
    search_type: Literal["email", "key_prefix"] = "email",
    page: int = 1,
    page_size: int = 50,
    admin: User = Depends(admin_only),
    db: Session = Depends(get_auth_db),
) -> dict:
    """Paginated, filtered user list. Admin only."""
    key_count_subq = (
        db.query(APIKey.user_id, func.count(APIKey.id).label("key_count"))
        .group_by(APIKey.user_id)
        .subquery()
    )
    base_query = db.query(
        User,
        func.coalesce(key_count_subq.c.key_count, 0).label("key_count"),
    ).outerjoin(key_count_subq, key_count_subq.c.user_id == User.id)

    if search:
        if search_type == "key_prefix":
            base_query = (
                base_query.join(APIKey, APIKey.user_id == User.id)
                .filter(APIKey.key_hash.like(f"{search}%"))
                .distinct()
            )
        else:
            base_query = base_query.filter(User.email.ilike(f"%{search}%"))

    total = base_query.count()
    rows = (
        base_query.order_by(User.created.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    import math

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, math.ceil(total / page_size)),
        "users": [
            {
                "id": u.id,
                "email": u.email,
                "is_admin": u.is_admin,
                "key_count_limit": u.key_count_limit,
                "key_count": key_count,
                "created": u.created.isoformat() if u.created else None,
            }
            for u, key_count in rows
        ],
    }


@key_admin_app.get("/users/{user_id}/keys")
def get_user_keys(
    user_id: int,
    admin: User = Depends(admin_only),
    db: Session = Depends(get_auth_db),
) -> dict:
    """Return all API keys for a specific user. Admin only."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    keys = db.query(APIKey).filter(APIKey.user_id == user_id).all()
    return {
        "user_id": user_id,
        "email": user.email,
        "keys": [
            {
                "id": k.id,
                "key_hash_preview": k.key_hash[:12] + "...",
                "prefix": k.prefix,
                "is_active": k.is_active,
                "tier": k.tier,
                "key_type": k.key_type,
                "created": k.created.isoformat() if k.created else None,
                "expiry": k.expiry.isoformat() if k.expiry else None,
                "last_used": k.last_used.isoformat() if k.last_used else None,
            }
            for k in keys
        ],
    }


@key_admin_app.post("/users/bulk-delete", response_model=StatusMessage)
def bulk_delete_users(
    body: BulkUserIdsRequest,
    admin: User = Depends(admin_only),
    db: Session = Depends(get_auth_db),
) -> StatusMessage:
    """Delete multiple users by ID. Silently skips the acting admin's own ID. Admin only."""
    safe_ids = [uid for uid in body.user_ids if uid != admin.id]
    users = db.query(User).filter(User.id.in_(safe_ids)).all()
    count = len(users)
    try:
        for u in users:
            db.delete(u)
        db.commit()
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Bulk deletion failed: {str(e)}") from e
    return StatusMessage(status="success", message=f"{count} user(s) deleted.")


@key_admin_app.post("/users/{user_id}/promote", response_model=StatusMessage)
def promote_user(
    user_id: int,
    admin: User = Depends(admin_only),
    db: Session = Depends(get_auth_db),
) -> StatusMessage:
    """Promote a user to admin. Idempotent. Admin only."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    if user.is_admin:
        return StatusMessage(status="success", message=f"{user.email} is already an admin.")
    user.is_admin = True
    db.commit()
    return StatusMessage(status="success", message=f"{user.email} promoted to admin.")


@key_admin_app.post("/keys/{key_id}/deactivate", response_model=StatusMessage)
def deactivate_key(
    key_id: int,
    admin: User = Depends(admin_only),
    db: Session = Depends(get_auth_db),
) -> StatusMessage:
    """Set a key inactive. Idempotent. Admin only."""
    key = db.query(APIKey).filter(APIKey.id == key_id).first()
    if not key:
        raise HTTPException(status_code=404, detail="Key not found.")
    key.is_active = False
    db.commit()
    return StatusMessage(status="success", message="Key deactivated.")


@key_admin_app.post("/keys/{key_id}/reactivate", response_model=StatusMessage)
def reactivate_key(
    key_id: int,
    admin: User = Depends(admin_only),
    db: Session = Depends(get_auth_db),
) -> StatusMessage:
    """Set a key active. Idempotent. Admin only."""
    key = db.query(APIKey).filter(APIKey.id == key_id).first()
    if not key:
        raise HTTPException(status_code=404, detail="Key not found.")
    key.is_active = True
    db.commit()
    return StatusMessage(status="success", message="Key reactivated.")


@key_admin_app.post("/keys/{key_id}/delete", response_model=StatusMessage)
def delete_key(
    key_id: int,
    admin: User = Depends(admin_only),
    db: Session = Depends(get_auth_db),
) -> StatusMessage:
    """Permanently delete an API key. Admin only."""
    key = db.query(APIKey).filter(APIKey.id == key_id).first()
    if not key:
        raise HTTPException(status_code=404, detail="Key not found.")
    preview = key.key_hash[:12] + "..."
    db.delete(key)
    db.commit()
    return StatusMessage(status="success", message=f"Key {preview} permanently deleted.")


@key_admin_app.post("/keys/generate", response_model=StatusMessage)
def create_key(
    user: User = Depends(get_current_user), db: Session = Depends(get_auth_db)
) -> StatusMessage:
    """Create new API key for current user if key count wouldn't exceed user key_count_limit"""
    stmt = select(func.count()).select_from(APIKey).where(APIKey.user_id == user.id)
    user_api_key_count = db.execute(stmt).scalar()
    if not user_api_key_count:
        user_api_key_count = 0

    if user.key_count_limit > user_api_key_count:
        plain, hashed, prefix = generate_api_key()
        new_key = APIKey(
            user_id=user.id,
            key_hash=hashed,
            prefix=prefix,
            is_active=True,
            tier="standard",
            key_type="free",
        )
        db.add(new_key)
        db.commit()
        return StatusMessage(
            status="success",
            message="Copy this key, it won't be shown again",
            value=plain,
            key_hash=hashed,
        )

    else:
        raise HTTPException(status_code=400, detail="user key count limit exceeded")


@key_admin_app.post("/users/{user_id}/delete", response_model=StatusMessage)
def delete_user(
    user_id: int, admin: User = Depends(admin_only), db: Session = Depends(get_auth_db)
) -> StatusMessage:
    """
    delete a user, admin only
    """
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="Admins cannot delete themselves")

    # 2. Capture the data we need for the return message BEFORE deleting
    target_email = user.email
    target_id = user.id

    # 3. Explicitly delete sessions first if you want to be extra safe
    # (though cascade="all, delete-orphan" handles this if the relationship is loaded)
    db.delete(user)

    try:
        db.commit()
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Deletion failed: {str(e)}") from e

    return StatusMessage(
        status="success",
        message=f"User id:{target_id} with email:{target_email} and all associated sessions deleted.",
    )


@key_admin_app.get("/all-keys")
def all_keys(admin: User = Depends(admin_only), db: Session = Depends(get_auth_db)) -> dict:
    """Return all API keys across all users with owner details. Admin only."""
    keys = db.query(APIKey).options(joinedload(APIKey.owner)).all()
    return {
        "keys": [
            {
                "id": k.id,
                "user_email": k.owner.email if k.owner else None,
                "key_id": k.key_hash[:12] + "...",
                "prefix": k.prefix,
                "tier": k.tier,
                "key_type": k.key_type,
                "is_active": k.is_active,
                "created": k.created.isoformat() if k.created else None,
                "expiry": k.expiry.isoformat() if k.expiry else None,
                "last_used": k.last_used.isoformat() if k.last_used else None,
            }
            for k in keys
        ]
    }


@key_admin_app.get("/usage/summary")
def usage_summary(
    include_lifetime: bool = False,
    admin: User = Depends(admin_only),
    db: Session = Depends(get_auth_db),
) -> dict:
    """Top-10 API keys by usage. Last-7-day data always returned; lifetime data opt-in. Admin only."""
    week_ago = datetime.now(UTC) - timedelta(days=7)

    week_sq = (
        db.query(
            APIKeyUsageRecord.api_key_id,
            func.count(APIKeyUsageRecord.id).label("week_requests"),
            func.sum(APIKeyUsageRecord.bytes_returned).label("week_bytes"),
        )
        .filter(APIKeyUsageRecord.timestamp >= week_ago)
        .group_by(APIKeyUsageRecord.api_key_id)
        .subquery()
    )

    if include_lifetime:
        lifetime_sq = (
            db.query(
                APIKeyUsageRecord.api_key_id,
                func.count(APIKeyUsageRecord.id).label("total_requests"),
                func.sum(APIKeyUsageRecord.bytes_returned).label("total_bytes"),
            )
            .group_by(APIKeyUsageRecord.api_key_id)
            .subquery()
        )
        rows = (
            db.query(
                APIKey,
                User.email.label("user_email"),
                func.coalesce(week_sq.c.week_requests, 0).label("week_requests"),
                func.coalesce(week_sq.c.week_bytes, 0).label("week_bytes"),
                func.coalesce(lifetime_sq.c.total_requests, 0).label("total_requests"),
                func.coalesce(lifetime_sq.c.total_bytes, 0).label("total_bytes"),
            )
            .join(User, APIKey.user_id == User.id)
            .outerjoin(week_sq, week_sq.c.api_key_id == APIKey.id)
            .outerjoin(lifetime_sq, lifetime_sq.c.api_key_id == APIKey.id)
            .order_by(func.coalesce(lifetime_sq.c.total_bytes, 0).desc())
            .limit(10)
            .all()
        )
        return {
            "include_lifetime": True,
            "keys": [
                {
                    "key_id": k.id,
                    "is_active": k.is_active,
                    "key_hash_preview": k.key_hash[:12] + "...",
                    "user_email": email,
                    "week_requests": week_req,
                    "week_bytes": week_b,
                    "total_requests": total_req,
                    "total_bytes": total_b,
                    "last_used": k.last_used.isoformat() if k.last_used else None,
                }
                for k, email, week_req, week_b, total_req, total_b in rows
            ],
        }
    else:
        rows = (
            db.query(
                APIKey,
                User.email.label("user_email"),
                func.coalesce(week_sq.c.week_requests, 0).label("week_requests"),
                func.coalesce(week_sq.c.week_bytes, 0).label("week_bytes"),
            )
            .join(User, APIKey.user_id == User.id)
            .outerjoin(week_sq, week_sq.c.api_key_id == APIKey.id)
            .order_by(func.coalesce(week_sq.c.week_bytes, 0).desc())
            .limit(10)
            .all()
        )
        return {
            "include_lifetime": False,
            "keys": [
                {
                    "key_id": k.id,
                    "is_active": k.is_active,
                    "key_hash_preview": k.key_hash[:12] + "...",
                    "user_email": email,
                    "week_requests": week_req,
                    "week_bytes": week_b,
                    "total_requests": None,
                    "total_bytes": None,
                    "last_used": k.last_used.isoformat() if k.last_used else None,
                }
                for k, email, week_req, week_b in rows
            ],
        }


@key_admin_app.get("/usage/search")
def usage_search(
    search: str | None = None,
    search_type: Literal["email", "key_hash"] = "email",
    key_status: Literal["active", "inactive", "all"] = "all",
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
    admin: User = Depends(admin_only),
    db: Session = Depends(get_auth_db),
) -> dict:
    """Paginated usage record search. Admin only."""
    import math

    query = (
        db.query(APIKeyUsageRecord, APIKey, User)
        .join(APIKey, APIKeyUsageRecord.api_key_id == APIKey.id)
        .join(User, APIKey.user_id == User.id)
    )
    if search:
        if search_type == "email":
            query = query.filter(User.email.ilike(f"%{search}%"))
        else:
            query = query.filter(APIKey.key_hash.like(f"{search}%"))
    if key_status == "active":
        query = query.filter(APIKey.is_active == True)  # noqa: E712
    elif key_status == "inactive":
        query = query.filter(APIKey.is_active == False)  # noqa: E712
    if start_date:
        query = query.filter(APIKeyUsageRecord.timestamp >= start_date)
    if end_date:
        query = query.filter(APIKeyUsageRecord.timestamp <= end_date)

    total = query.count()
    rows = (
        query.order_by(APIKeyUsageRecord.timestamp.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": max(1, math.ceil(total / page_size)),
        "records": [
            {
                "id": rec.id,
                "key_id": key.id,
                "is_active": key.is_active,
                "timestamp": rec.timestamp.isoformat() if rec.timestamp else None,
                "endpoint_type": rec.endpoint_type,
                "output_format": rec.output_format,
                "bytes_returned": rec.bytes_returned,
                "key_hash_preview": key.key_hash[:12] + "...",
                "user_email": user.email,
            }
            for rec, key, user in rows
        ],
    }


@key_admin_app.get("/catalog-coverage")
def catalog_coverage(
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    admin: User = Depends(admin_only),
) -> dict:
    """Contiguous data coverage segments per variable/storage_type. Admin only."""
    try:
        with _postgis_conn() as conn:
            with conn.cursor() as cur:
                params: dict = {}
                where = ""
                if start_date:
                    where += " AND timepoint >= %(start_date)s"
                    params["start_date"] = start_date
                if end_date:
                    where += " AND timepoint < %(end_date)s"
                    params["end_date"] = end_date

                cur.execute(
                    f"""
                    WITH ordered AS (
                        SELECT data_var, storage_type, timepoint,
                               LAG(timepoint) OVER (
                                   PARTITION BY data_var, storage_type
                                   ORDER BY timepoint
                               ) AS prev_tp
                        FROM conus_raster_catalog
                        WHERE 1=1 {where}
                    ),
                    gaps AS (
                        SELECT data_var, storage_type, timepoint,
                               CASE WHEN prev_tp IS NULL
                                         OR timepoint - prev_tp > interval '1 hour 30 minutes'
                                    THEN 1 ELSE 0 END AS is_new_segment
                        FROM ordered
                    ),
                    grps AS (
                        SELECT data_var, storage_type, timepoint,
                               SUM(is_new_segment) OVER (
                                   PARTITION BY data_var, storage_type
                                   ORDER BY timepoint
                               ) AS grp
                        FROM gaps
                    )
                    SELECT data_var, storage_type,
                           MIN(timepoint) AS seg_start,
                           MAX(timepoint) AS seg_end,
                           COUNT(*) AS timepoint_count
                    FROM grps
                    GROUP BY data_var, storage_type, grp
                    ORDER BY data_var, storage_type, seg_start
                """,
                    params,
                )
                rows = cur.fetchall()
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Could not query raster catalog: {e}") from e

    return {
        "segments": [
            {
                "data_var": r[0],
                "storage_type": r[1],
                "start": r[2].isoformat(),
                "end": r[3].isoformat(),
                "timepoint_count": r[4],
            }
            for r in rows
        ]
    }


@key_admin_app.get("/catalog-stats")
def catalog_stats(admin: User = Depends(admin_only)) -> dict:
    """Return summary statistics for the PostGIS raster catalog. Admin only."""
    try:
        with _postgis_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT COUNT(*) AS total_tiles,
                           MIN(timepoint) AS oldest_timepoint,
                           MAX(timepoint) AS newest_timepoint
                    FROM conus_raster_catalog
                """)
                row = cur.fetchone()
                summary = {
                    "total_tiles": row[0],
                    "oldest_timepoint": row[1].isoformat() if row[1] else None,
                    "newest_timepoint": row[2].isoformat() if row[2] else None,
                }

                cur.execute("""
                    SELECT data_var,
                           storage_type,
                           COUNT(*) AS tile_count,
                           MIN(timepoint) AS oldest,
                           MAX(timepoint) AS newest
                    FROM conus_raster_catalog
                    GROUP BY data_var, storage_type
                    ORDER BY data_var, storage_type
                """)
                cols = [d.name for d in cur.description]
                by_variable = [
                    {
                        **dict(zip(cols[:2], r[:2], strict=False)),
                        "tile_count": r[2],
                        "oldest": r[3].isoformat() if r[3] else None,
                        "newest": r[4].isoformat() if r[4] else None,
                    }
                    for r in cur.fetchall()
                ]
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Could not query raster catalog: {e}") from e

    return {"summary": summary, "by_variable": by_variable}


# ─── BATCH JOB ENDPOINTS ──────────────────────────────────────────────────────


@key_admin_app.get("/batch-jobs/active")
def batch_jobs_active(
    db: Session = Depends(get_auth_db),
    _: User = Depends(admin_only),
) -> dict:
    """Return currently pending and processing batch jobs with API key info."""
    rows = (
        db.query(BatchJob, APIKey.prefix, User.email)
        .join(APIKey, BatchJob.api_key_id == APIKey.id)
        .join(User, APIKey.user_id == User.id)
        .filter(BatchJob.status.in_(["pending", "processing"]))
        .order_by(BatchJob.created_at.asc())
        .all()
    )
    now = datetime.now(UTC)
    jobs = []
    for job, prefix, email in rows:
        if job.started_at:
            wait_s = round((job.started_at - job.created_at).total_seconds())
        else:
            wait_s = round((now - job.created_at).total_seconds())
        jobs.append(
            {
                "id": job.id,
                "status": job.status,
                "endpoint_type": job.endpoint_type,
                "output_format": job.output_format,
                "is_all_vars": job.is_all_vars,
                "n_missing": job.n_missing,
                "created_at": job.created_at.isoformat() if job.created_at else None,
                "started_at": job.started_at.isoformat() if job.started_at else None,
                "estimated_seconds": job.estimated_seconds,
                "wait_so_far_seconds": wait_s,
                "api_key_prefix": prefix,
                "user_email": email,
            }
        )
    return {"jobs": jobs, "total": len(jobs)}


@key_admin_app.get("/batch-jobs/stats")
def batch_jobs_stats(
    start_date: str,
    end_date: str,
    db: Session = Depends(get_auth_db),
    _: User = Depends(admin_only),
) -> dict:
    """Aggregate batch job stats for a date range, split by is_all_vars."""
    try:
        start_dt = datetime.fromisoformat(start_date).replace(tzinfo=UTC)
        end_dt = datetime.fromisoformat(end_date).replace(tzinfo=UTC)
    except ValueError:
        raise HTTPException(
            status_code=422, detail="Invalid date format. Use YYYY-MM-DD."
        ) from None

    base = [BatchJob.created_at >= start_dt, BatchJob.created_at < end_dt]

    status_counts = (
        db.query(BatchJob.status, BatchJob.is_all_vars, func.count(BatchJob.id).label("count"))
        .filter(*base)
        .group_by(BatchJob.status, BatchJob.is_all_vars)
        .all()
    )

    wait_times = (
        db.query(
            BatchJob.is_all_vars,
            func.avg(func.extract("epoch", BatchJob.started_at - BatchJob.created_at)).label("avg"),
            func.max(func.extract("epoch", BatchJob.started_at - BatchJob.created_at)).label("max"),
        )
        .filter(*base, BatchJob.started_at.isnot(None))
        .group_by(BatchJob.is_all_vars)
        .all()
    )

    proc_times = (
        db.query(
            BatchJob.is_all_vars,
            func.avg(func.extract("epoch", BatchJob.completed_at - BatchJob.started_at)).label(
                "avg"
            ),
            func.max(func.extract("epoch", BatchJob.completed_at - BatchJob.started_at)).label(
                "max"
            ),
        )
        .filter(
            *base,
            BatchJob.status == "complete",
            BatchJob.completed_at.isnot(None),
            BatchJob.started_at.isnot(None),
        )
        .group_by(BatchJob.is_all_vars)
        .all()
    )

    hours_fetched = (
        db.query(BatchJob.is_all_vars, func.sum(BatchJob.n_missing).label("total"))
        .filter(*base, BatchJob.n_missing.isnot(None))
        .group_by(BatchJob.is_all_vars)
        .all()
    )

    top_keys = (
        db.query(User.email, APIKey.prefix, func.count(BatchJob.id).label("job_count"))
        .join(APIKey, BatchJob.api_key_id == APIKey.id)
        .join(User, APIKey.user_id == User.id)
        .filter(*base)
        .group_by(User.email, APIKey.prefix)
        .order_by(func.count(BatchJob.id).desc())
        .limit(10)
        .all()
    )

    daily = (
        db.query(
            func.date_trunc("day", BatchJob.created_at).label("day"),
            BatchJob.is_all_vars,
            BatchJob.status,
            func.count(BatchJob.id).label("count"),
        )
        .filter(*base)
        .group_by("day", BatchJob.is_all_vars, BatchJob.status)
        .order_by("day")
        .all()
    )

    def _f(v):
        return float(v) if v is not None else None

    return {
        "status_counts": [
            {"status": r.status, "is_all_vars": r.is_all_vars, "count": r.count}
            for r in status_counts
        ],
        "wait_times": [
            {"is_all_vars": r.is_all_vars, "avg_seconds": _f(r.avg), "max_seconds": _f(r.max)}
            for r in wait_times
        ],
        "processing_times": [
            {"is_all_vars": r.is_all_vars, "avg_seconds": _f(r.avg), "max_seconds": _f(r.max)}
            for r in proc_times
        ],
        "hours_fetched": [
            {"is_all_vars": r.is_all_vars, "total_hours": _f(r.total)} for r in hours_fetched
        ],
        "top_keys": [
            {"email": r.email, "key_prefix": r.prefix, "job_count": r.job_count} for r in top_keys
        ],
        "daily_counts": [
            {
                "day": r.day.isoformat() if r.day else None,
                "is_all_vars": r.is_all_vars,
                "status": r.status,
                "count": r.count,
            }
            for r in daily
        ],
    }


@key_admin_app.get("/batch-jobs/history")
def batch_jobs_history(
    start_date: str,
    end_date: str,
    status: str | None = None,
    is_all_vars: bool | None = None,
    page: int = 1,
    page_size: int = 50,
    db: Session = Depends(get_auth_db),
    _: User = Depends(admin_only),
) -> dict:
    """Paginated batch job history with optional status and var-type filters."""
    try:
        start_dt = datetime.fromisoformat(start_date).replace(tzinfo=UTC)
        end_dt = datetime.fromisoformat(end_date).replace(tzinfo=UTC)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid date format.") from None

    filters = [BatchJob.created_at >= start_dt, BatchJob.created_at < end_dt]
    if status:
        filters.append(BatchJob.status == status)
    if is_all_vars is not None:
        filters.append(BatchJob.is_all_vars == is_all_vars)

    total = db.query(func.count(BatchJob.id)).filter(*filters).scalar()
    pages = max(1, (total + page_size - 1) // page_size)

    rows = (
        db.query(BatchJob, APIKey.prefix, User.email)
        .join(APIKey, BatchJob.api_key_id == APIKey.id)
        .join(User, APIKey.user_id == User.id)
        .filter(*filters)
        .order_by(BatchJob.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    jobs = []
    for job, prefix, email in rows:
        wait_s = (
            round((job.started_at - job.created_at).total_seconds())
            if job.started_at and job.created_at
            else None
        )
        proc_s = (
            round((job.completed_at - job.started_at).total_seconds())
            if job.completed_at and job.started_at
            else None
        )
        jobs.append(
            {
                "id": job.id,
                "status": job.status,
                "endpoint_type": job.endpoint_type,
                "output_format": job.output_format,
                "is_all_vars": job.is_all_vars,
                "n_missing": job.n_missing,
                "created_at": job.created_at.isoformat() if job.created_at else None,
                "started_at": job.started_at.isoformat() if job.started_at else None,
                "completed_at": job.completed_at.isoformat() if job.completed_at else None,
                "wait_seconds": wait_s,
                "processing_seconds": proc_s,
                "estimated_seconds": job.estimated_seconds,
                "error_message": job.error_message,
                "api_key_prefix": prefix,
                "user_email": email,
            }
        )

    return {"jobs": jobs, "total": total, "pages": pages, "page": page}


@key_admin_app.post("/batch-jobs/{job_id}/cancel")
def cancel_batch_job(
    job_id: str,
    db: Session = Depends(get_auth_db),
    _: User = Depends(admin_only),
) -> dict:
    """Cancel a pending or processing batch job.

    For processing jobs the DB record is updated immediately and the asyncio task is
    signalled to stop. The underlying worker thread may continue briefly until its current
    operation (e.g. an in-flight S3 upload) finishes; its result is then discarded.
    """
    job = db.get(BatchJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status not in ("pending", "processing"):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot cancel job with status '{job.status}'",
        )
    job.status = "cancelled"
    db.commit()

    # Signal the asyncio task if it is registered (i.e. processing or waiting for semaphore).
    # call_soon_threadsafe is required because this handler runs in a sync thread pool,
    # not in the asyncio event loop thread.
    if job_id in _running_tasks:
        task, loop = _running_tasks[job_id]
        loop.call_soon_threadsafe(task.cancel)

    return {"status": "cancelled", "job_id": job_id}
