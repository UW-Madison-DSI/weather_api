import logging

from weather_api.auth.database import authdb_session
from weather_api.auth.models import APIKeyUsageRecord

logger = logging.getLogger(__name__)


def record_usage(
    api_key_id: int, endpoint_type: str, output_format: str, bytes_returned: int
) -> None:
    """Write a usage record to the auth DB. Intended to run as a BackgroundTask."""
    SessionLocal = authdb_session()
    try:
        with SessionLocal() as db:
            record = APIKeyUsageRecord(
                api_key_id=api_key_id,
                endpoint_type=endpoint_type,
                output_format=output_format,
                bytes_returned=bytes_returned,
            )
            db.add(record)
            db.commit()
    except Exception:
        logger.exception("Failed to record API key usage for key_id=%s", api_key_id)
