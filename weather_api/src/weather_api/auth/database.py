import os
import hashlib
import logging
from typing import Generator
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy import create_engine, Engine, select
from sqlalchemy_utils import database_exists, create_database

from weather_api.auth.password import hash_password
from weather_api.auth.models import Base, User, APIKey


logger = logging.getLogger(__name__)


def db_url() -> str:
    authdb_user = os.environ.get("POSTGRES_USER") 
    authdb_password = os.environ.get("POSTGRES_PASSWORD")
    authdb_name = os.environ.get("AUTHDB_NAME")
    return f"postgresql+psycopg://{authdb_user}:{authdb_password}@postgis:5432/{authdb_name}"


_engine: Engine | None = None


def authdb_engine() -> Engine:
    """Return the shared SQLAlchemy engine (singleton). Creates it on first call."""
    global _engine
    if _engine is None:
        _engine = create_engine(
            db_url(),
            pool_size=10,
            max_overflow=20,
            pool_pre_ping=True,
            pool_recycle=1800,
        )
    return _engine


def create_db_if_not_exists(engine: Engine) -> None:
    if not database_exists(engine.url):
        create_database(engine.url)
        logger.info(f"Database '{engine.url.database}' created.")
    else:
        logger.info(f"Database '{engine.url.database}' already exists.")


def authdb_session(engine: Engine | None = None) -> Session:
    """Create DB session from engine"""
    if not engine:
        engine = authdb_engine()
    return sessionmaker(bind=engine)


def get_auth_db() -> Generator[Session]:
    """return db from session"""
    session = authdb_session()
    db = session()
    try:
        yield db
    finally:
        db.close()


def init_auth_db(engine: Engine | None = None) -> None:
    """
    Connect to auth DB, create all tables, an seed with admin user for management UI, and API key
    """
    if not engine:
        engine = authdb_engine()

    create_db_if_not_exists(engine=engine)

    # Create tables if they don't exist
    Base.metadata.create_all(bind=engine)
    
    # Seed Admin
    session = authdb_session(engine=engine)
    with session() as sesh:
        admin_email = os.environ.get("API_ADMIN_USER_EMAIL")
        admin_pass = os.environ.get("API_ADMIN_UI_PASSWORD")
        if not admin_email or not admin_pass:
            raise ValueError("Must define API_ADMIN_USER_EMAIL and API_ADMIN_UI_PASSWORD in .env")
        if not sesh.query(User).filter_by(email=admin_email).first():
            admin_user = User(
                email=admin_email,
                hashed_password=hash_password(admin_pass),
                is_admin=True
            )
            sesh.add(admin_user)
            sesh.commit()

    admin_api_key = os.environ.get("API_ADMIN_KEY")
    if not admin_api_key:
        raise ValueError("Must define API_ADMIN_KEY .env")
    
    with session() as sesh:
        stmt = select(User).where(User.email == admin_email)
        admin_from_db = sesh.execute(stmt).scalar_one()

        if not sesh.query(APIKey).filter_by(user_id=admin_from_db.id).first():
            admin_key = APIKey(
                user_id=admin_from_db.id,
                key_hash=hashlib.sha256(admin_api_key.encode()).hexdigest(),
                prefix="sk_",
                tier="admin",
                key_type="all",
            )
            sesh.add(admin_key)
            sesh.commit()
