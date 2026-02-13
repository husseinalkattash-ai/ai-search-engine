import json
import logging

from fastapi import Request

from app.config import LOG_LEVEL

logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO), format="%(message)s")
logger = logging.getLogger("ai_search_api")


def log_event(level: str, event: str, **kwargs) -> None:
    payload = {"event": event, **kwargs}
    message = json.dumps(payload, default=str)
    if level == "error":
        logger.error(message)
        return
    if level == "warning":
        logger.warning(message)
        return
    logger.info(message)


def get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "unknown")

