from celery import shared_task

from src.core.logger import logger


@shared_task(name="core.ping")
def ping() -> str:
    """Infra smoke test: confirms the worker is up and that a task's logs
    carry the request_id of whatever enqueued it."""
    logger.info("pong")
    return "pong"
