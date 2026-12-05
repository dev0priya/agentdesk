import logging
import os
import sys

from logging.handlers import RotatingFileHandler
from app.core.config import settings


def setup_logging(enable_file_logging: bool = True):

    # Stream logging (stdout for container/cloud log collectors such as Railway)
    console_handler = logging.StreamHandler(sys.stdout)

    # Log format
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
    console_handler.setFormatter(formatter)

    # Configure root logger
    root_logger = logging.getLogger()

    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)
    root_logger.setLevel(log_level)

    # Remove old handlers to prevent duplicate logs
    root_logger.handlers.clear()

    if enable_file_logging:
        os.makedirs("logs", exist_ok=True)
        log_file = os.path.join("logs", "app.log")
        file_handler = RotatingFileHandler(
            filename=log_file,
            maxBytes=1_000_000,  # 1 MB
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)

    root_logger.addHandler(console_handler)