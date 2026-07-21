"""Queue-based logging configuration: a rotating file handler plus stderr."""

import logging
import os
import queue
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
from pathlib import Path


def configure_logging(log_path: Path) -> QueueListener:
    log_level = int(os.environ.get("LOG_LEVEL", logging.ERROR))
    log_formatter = logging.Formatter(
        "%(asctime)s - %(name)s - [%(threadName)-12.12s] - %(levelname)s - %(message)s"
    )
    file_handler = RotatingFileHandler(
        filename=log_path / "weatherapi.log", maxBytes=1e8, backupCount=5
    )
    file_handler.setFormatter(log_formatter)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(log_formatter)

    log_queue = queue.SimpleQueue()
    listener = QueueListener(log_queue, file_handler, stream_handler, respect_handler_level=True)

    logging.root.setLevel(log_level)
    logging.root.addHandler(QueueHandler(log_queue))
    logging.basicConfig(
        level=log_level, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )

    return listener
