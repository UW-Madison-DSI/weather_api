import hashlib
import secrets
from datetime import UTC, datetime

from fastapi import Depends, HTTPException, Request, Security
from fastapi.responses import RedirectResponse
from fastapi.security import APIKeyHeader
from sqlalchemy.orm import Session

from weather_api.auth.database import get_auth_db
from weather_api.auth.models import APIKey, User, UserSession

# Define the header scheme
API_KEY_NAME = "X-API-Key"
api_key_header = APIKeyHeader(name=API_KEY_NAME, auto_error=True)


def verify_api_key(x_api_key: str = Security(api_key_header), db: Session = Depends(get_auth_db)):
    # Hash the incoming header to compare with DB
    hashed_key = hashlib.sha256(x_api_key.encode()).hexdigest()

    key_record = db.query(APIKey).filter_by(key_hash=hashed_key, is_active=True).first()

    if not key_record:
        raise HTTPException(status_code=403, detail="Unauthorized: Invalid API Key")

    key_record.last_used = datetime.now(UTC)
    db.commit()

    return key_record


def generate_api_key() -> tuple[str, str, str]:
    """Returns (plain_key, hashed_key, prefix).

    prefix is the leading 12 chars of the real key (e.g. 'wx_...'), stored for
    display/identification in the admin UI.
    """
    plain_key = f"wx_{secrets.token_urlsafe(32)}"
    hashed_key = hashlib.sha256(plain_key.encode()).hexdigest()
    return plain_key, hashed_key, plain_key[:12]


def generate_session_token() -> str:
    """32 char key, plaintext"""
    return f"{secrets.token_urlsafe(32)}"


def get_current_user(request: Request, db: Session = Depends(get_auth_db)):
    token = request.cookies.get("session_token")
    if not token:
        raise HTTPException(status_code=401, detail="Please log in")

    # Look up the session in the session table
    session_record = (
        db.query(UserSession)
        .filter(UserSession.token == token, UserSession.expires > datetime.now(UTC))
        .first()
    )

    if not session_record:
        response = RedirectResponse(url="/login")
        response.delete_cookie("session_token")
        raise HTTPException(status_code=401, detail="Session invalid or expired")

    return session_record.user


def admin_only(user: User = Depends(get_current_user)):
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    return user
