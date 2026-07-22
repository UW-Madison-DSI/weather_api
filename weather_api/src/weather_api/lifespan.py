import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from logging.handlers import QueueListener

from fastapi import FastAPI

from weather_api.auth.database import init_auth_db
from weather_api.cache import cache_range
from weather_api.dask import shutdown_dask_client

logger = logging.getLogger(__name__)


def compute_refresh_window(
    now: datetime, fetch_delay_minutes: int, lookback_hours: int
) -> tuple[datetime, datetime, datetime]:
    """Compute ``(wake_at, lookback_start, target)`` for the hourly cache refresh.

    - ``wake_at``: ``fetch_delay_minutes`` past the top of the next hour.
    - ``target``: the just-completed hour (top of the current hour).
    - ``lookback_start``: start of a ``lookback_hours``-wide window ending at
      ``target`` (inclusive).
    """
    next_hour = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    wake_at = next_hour + timedelta(minutes=fetch_delay_minutes)
    target = next_hour - timedelta(hours=1)
    lookback_start = target - timedelta(hours=lookback_hours - 1)
    return wake_at, lookback_start, target


def make_lifespan(postgis, dask_client, s3, queue_listener: QueueListener):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        queue_listener.start()
        init_auth_db()

        retention_months = int(os.environ.get("INDB_RETENTION_MONTHS", "0"))

        async def daily_rollover():
            while True:
                await asyncio.sleep(86400)
                if retention_months > 0:
                    await asyncio.to_thread(postgis.rollover_to_outdb, retention_months)

        fetch_delay_minutes = int(os.environ.get("HRRR_FETCH_DELAY_MINUTES", "10"))
        lookback_hours = int(os.environ.get("HRRR_LOOKBACK_HOURS", "3"))

        async def hourly_cache_refresh():
            while True:
                now = datetime.now(UTC)
                wake_at, lookback_start, target = compute_refresh_window(
                    now, fetch_delay_minutes, lookback_hours
                )
                await asyncio.sleep((wake_at - now).total_seconds())
                logger.info(
                    f"hourly_cache_refresh: fetching {lookback_start.isoformat()} → {target.isoformat()} ({lookback_hours}h window)"
                )
                try:
                    await asyncio.to_thread(
                        cache_range,
                        start=lookback_start,
                        end=target,
                        postgis=postgis,
                        dask_client=dask_client,
                        retention_months=retention_months,
                    )
                except Exception as e:
                    logger.error(f"hourly_cache_refresh: {target.isoformat()} failed: {e}")

        rollover_task = asyncio.create_task(daily_rollover())
        hourly_task = asyncio.create_task(hourly_cache_refresh())
        yield
        rollover_task.cancel()
        hourly_task.cancel()
        queue_listener.stop()
        shutdown_dask_client(dask_client)

    return lifespan
