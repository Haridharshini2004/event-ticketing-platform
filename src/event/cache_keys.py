EVENT_LIST = "events"


def event_namespace(event_id) -> str:
    return f"event:{event_id}"
