from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field

from .action import MapAction


class MessageEvent(BaseModel):
    type: Literal["message"]
    content: str


class TextChunkEvent(BaseModel):
    """Incremental text chunk for streaming output."""
    type: Literal["text_chunk"]
    content: str
    messageId: str


class ToolStartEvent(BaseModel):
    type: Literal["tool_start"]
    toolCallId: str
    toolType: Literal[
        "load_geojson_layer",
        "fit_bounds",
        "set_layer_visibility",
        "show_analysis_summary",
        "system",
        "poi_search",
        "route_planning",
    ]
    detail: str


class ToolResultEvent(BaseModel):
    type: Literal["tool_result"]
    toolCallId: str
    status: Literal["success", "error"]
    detail: str


class MapActionEvent(BaseModel):
    type: Literal["map_action"]
    toolCallId: str
    action: MapAction


class DoneEvent(BaseModel):
    type: Literal["done"]


class ErrorEvent(BaseModel):
    type: Literal["error"]
    message: str
    toolCallId: str | None = None


class ClarificationOption(BaseModel):
    id: str
    label: str
    description: str | None = None


class ClarifyEvent(BaseModel):
    type: Literal["clarify"]
    clarificationId: str
    question: str
    options: list[ClarificationOption]


RuntimeEvent = Annotated[
    Union[
        MessageEvent,
        TextChunkEvent,
        ToolStartEvent,
        ToolResultEvent,
        MapActionEvent,
        DoneEvent,
        ErrorEvent,
        ClarifyEvent,
    ],
    Field(discriminator="type"),
]