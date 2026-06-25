import json

from pydantic import TypeAdapter

from ai_webgis_agent.schemas import RuntimeEvent

runtime_event_adapter = TypeAdapter(RuntimeEvent)


def event_to_dict(event: RuntimeEvent) -> dict:
    payload = runtime_event_adapter.dump_python(event, mode="json", by_alias=True)
    if payload.get("type") == "clarify" and "clarificationId" in payload:
        payload["clarifyId"] = payload["clarificationId"]
    return payload


def event_to_sse(event: RuntimeEvent) -> str:
    payload = event_to_dict(event)
    return f"event: {payload['type']}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
