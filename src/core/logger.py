import json
import logging
from datetime import UTC, datetime

from src.core.middleware import get_request_id


class JsonFormatter(logging.Formatter):
    """Renders one JSON object per log line, with the request's correlation
    id attached so logs from a single request (and any Celery task it
    enqueued) can be grepped together by request_id, and the trace id when
    tracing is on."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=UTC
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": get_request_id(),
        }
        from src.core.tracing import current_trace_id
        if trace_id := current_trace_id():
            payload["trace_id"] = trace_id  # jump from logs to the trace in Jaeger

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload)


_stream_handler = logging.StreamHandler()
_stream_handler.setFormatter(JsonFormatter())

_file_handler = logging.FileHandler("app.log")
_file_handler.setFormatter(JsonFormatter())

logging.basicConfig(
    level=logging.INFO,
    handlers=[_file_handler, _stream_handler],
)

logger = logging.getLogger(__name__)
